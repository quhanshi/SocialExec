"""AMD Qwen4 replication on the 19 preselected main pairs. No implicit model fallback."""
import argparse
import json
from contextlib import nullcontext
import threading
import time
import httpx

from socialrsi.experiments.rhs_qwen import completion_kwargs
from socialrsi.experiments.socialexec_study.qwen4 import MODEL, EFFORT, MAX_TOKENS, URL
from socialrsi.runtime.accounting import guard_paid_request, normalize_usage
from socialrsi.runtime.streaming import collect_sync, StreamInterruptedError
from socialrsi.runtime.transport import retry_after_seconds
from reports.SocialExec_20261227.template_v4.amd import client
from .pairs import ROOT,require,load,save,dump,sha
from .study import jobs,one,runner

SITE=ROOT/"amd_qwen4"


def route(pair,order):
    return SITE/"estimates"/order/(pair["uid"]+".json")


def payload(msg):
    body=completion_kwargs(dict(model=MODEL,messages=msg,reasoning_effort=EFFORT,max_tokens=MAX_TOKENS))
    require(MODEL=="Qwen4-35B-A3B" and body["max_tokens"]==32768 and
            body["reasoning_effort"]=="high" and "temperature" not in body,"unexpected AMD settings")
    return body


def inspect(conn):
    for trial in range(3):
        try:
            models=conn.get("models",timeout=30)
            require(models.status_code==200,f"models HTTP {models.status_code}")
            require(MODEL in {r["id"] for r in models.json()["data"]},"configured model unavailable")
            raw=conn.get("usage",timeout=30)
            require(raw.status_code==200,f"quota HTTP {raw.status_code}")
            detail=raw.json()
            limit=int(detail.get("rpm_limit") or 10)
            left=detail.get("daily_cost_remaining_usd")
            print("AMD",MODEL,"rpm",limit,"remaining daily points",left,flush=True)
            require(left is None or float(left)>0,"insufficient AMD points")
            return max(1,min(18,limit-2))
        except httpx.TransportError as err:
            print("connection check",trial,type(err).__name__,flush=True)
            if trial==2:
                raise RuntimeError("AMD connection unavailable") from None


def streaming_body(body):
    return dict(body,stream=True,stream_options={"include_usage":True})


def qwen_usage(usage):
    """The AMD usage endpoint counts reasoning as a subset of completion tokens."""
    result=normalize_usage(usage)
    completed=usage.get("completion_tokens")
    if type(completed) is int and completed>=result["reasoning_tokens"]:
        result["output_tokens"]=completed
    return result


def chunks(response):
    for line in response.iter_lines():
        if not line.startswith("data:"):
            continue
        data=line[5:].strip()
        if data=="[DONE]":
            return
        if data:
            yield json.loads(data)


def transmit(conn,body,allow):
    failures=[]
    wire=streaming_body(body)
    for i in range(6):
        allow()
        guard_paid_request()
        try:
            with conn.stream("POST",URL,json=wire,timeout=httpx.Timeout(1800,connect=50)) as r:
                if r.status_code==200:
                    response=collect_sync(chunks(r),None)
                    text=response["choices"][0]["message"]["content"]
                    require(isinstance(text,str) and "rc-" not in text,"invalid answer")
                    usage=response.get("usage") or {}
                    return dict(body_sha=sha(dump(body)),wire_sha=sha(dump(wire)),answer=text,
                                finish=response["choices"][0].get("finish_reason"),model=response.get("model"),
                                usage=qwen_usage(usage),failures=failures,
                                wire_counts={k:usage.get(k) for k in
                                             ("prompt_tokens","completion_tokens","total_tokens")})
                delay=retry_after_seconds(r.headers) or 0
                require(delay<=600 and r.status_code in (408,429,500,502,503,504,520,524),
                        f"AMD transport HTTP {r.status_code}")
                failures.append(f"HTTP {r.status_code}")
        except (httpx.TransportError,StreamInterruptedError,KeyError,IndexError,ValueError,TypeError) as err:
            delay=0
            failures.append(type(err).__name__)
        if i<5:
            delay=max(delay,(20,40,80,150,240)[i])
            print("AMD retry",failures[-1],"in",delay,flush=True)
            time.sleep(delay)
    raise RuntimeError("AMD transport failed "+str(failures))


def lane_tasks(tasks,lane,begin,end):
    require(0<=begin<end<=len(tasks) and lane in (0,1,2),"invalid AMD partition")
    return [job for i,job in enumerate(tasks) if begin<=i<end and (not lane or i//2%2==lane-1)]


def run(live,lane=0,begin=0,end=38,workers=3):
    tasks=jobs("fresh")
    require(len(tasks)==38,"unexpected AMD panel")
    if live:
        tasks=lane_tasks(tasks,lane,begin,end)
        print("AMD partition",lane,"positions",begin,end,"workers",workers,flush=True)
    else:
        require((lane,begin,end)==(0,0,38),"verify all 38")
    usage=[]
    lock=threading.Lock()
    last=0.
    with client() if live else nullcontext() as conn:
        rpm=inspect(conn) if live else None
        def allow():
            nonlocal last
            with lock:
                time.sleep(max(0,last+61/rpm-time.monotonic()))
                last=time.monotonic()
        def ask(label,turn,msg):
            path=SITE/"receipts"/(label+".json")
            body=payload(msg)
            if live and not path.exists():
                rec=transmit(conn,body,allow)
                rec["lane"]=lane or 1
                save(path,rec)
            rec=load(path)
            require(rec["body_sha"]==sha(dump(body)),"AMD payload changed")
            if "wire_sha" in rec:
                require(rec["wire_sha"]==sha(dump(streaming_body(body))),"AMD stream changed")
            require(isinstance(rec["model"],str) and MODEL.lower() in rec["model"].lower(),"check AMD model")
            usage.append(rec["usage"])
            return rec["answer"]
        def work(task):
            pair,order=task
            res=one(ask,pair,order)
            if live:
                save(route(pair,order),res)
            else:
                require(load(route(pair,order))==res,"estimate changed")
        runner.run(tasks,work,workers)
    print("AMD replies",len(usage),"inputs",sum(u["input_tokens"] or 0 for u in usage),
          "check output counts with amd_usage",flush=True)


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("action",choices=("run","verify"))
    cli.add_argument("--lane",type=int,choices=(0,1,2),default=0)
    cli.add_argument("--begin",type=int,default=0)
    cli.add_argument("--end",type=int,default=38)
    cli.add_argument("--workers",type=int,choices=range(1,9),default=3)
    opts=cli.parse_args()
    run(opts.action=="run",opts.lane,opts.begin,opts.end,opts.workers)
