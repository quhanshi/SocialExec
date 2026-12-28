"""AMD replication. Identical prompts, token caps and controller, separate points journal."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
import json
import sys
import time

import httpx

from socialrsi.experiments.socialexec_study import calls
from socialrsi.experiments.socialexec_study.gateway import Reply
from socialrsi.experiments.socialexec_study.journal import Journal, unpacked
from socialrsi.experiments.socialexec_study.common import digest
from socialrsi.runtime.accounting import guard_paid_request, normalize_usage
from socialrsi.runtime.reasoning import response_reasoning
from socialrsi.runtime.transport import retry_after_seconds, classify_failure
from .study import AMD, gateway, ledger, plan, require, dump, sha
from .native import setup, play
from .online import tasks
from . import amd

RPM = 6
WORKERS = 1
RETURNED = "self-dploy/DeepSeek-V4.1-Flash"


@dataclass(frozen=True)
class Request:
    content: list
    trial: int
    kind: str = "history_1214"

    def messages(self):
        return self.content

    def body(self):
        obj = json.loads(gateway.wire(self.content, self.trial))
        obj["model"] = amd.MODEL
        return obj


def send(client, journal, prompt):
    guard_paid_request()
    try:
        response = client.post("chat/completions", json=prompt.body())
    except httpx.TransportError as error:
        return Reply(status=None, kind="transport", finish=type(error).__name__)
    status = response.status_code
    if not response.is_success:
        kind = classify_failure(status, response.text)
        try:
            obj = response.json()
            code = gateway.tinycode(obj.get("detail", obj).get("error",{}).get("code"))
        except (AttributeError, ValueError):
            code = None
        print("AMD HTTP",status,code,"retry after",retry_after_seconds(response.headers),flush=True)
        if status == 429 and float(response.headers.get("x-ratelimit-remaining-user-daily-usd") or 1)<=0:
            kind = "fatal"
        return Reply(status=status, kind="fatal" if kind=="terminal" else kind,
                     finish=code, retry_after=retry_after_seconds(response.headers) or 20)
    try:
        data = response.json()
        model, choice = data["model"], data["choices"][0]
        text = choice["message"]["content"] or ""
        usage = normalize_usage(data["usage"])
    except (ValueError, TypeError, IndexError, KeyError, AttributeError):
        return Reply(status=status, kind="transport", finish="invalid_envelope")
    if model not in (amd.MODEL, amd.CARD, RETURNED):
        print("unrecognized serving identifier",flush=True)
        return Reply(status=status, kind="fatal", finish="unexpected_model")
    token = client.headers["Authorization"][7:]
    if type(text) is not str or token in text or not usage.get("input_tokens"):
        return Reply(status=status, kind="fatal", finish="invalid_receipt")
    with journal.lock:
        seen = journal.get("returned_models", {})
        if not seen:
            print("returned",model,"account RPM",response.headers.get("x-ratelimit-limit-user-rpm"),
                  "remaining",response.headers.get("x-ratelimit-remaining-user-rpm"),flush=True)
        seen[model] = seen.get(model,0) + 1
        journal.set("returned_models",seen)
    return Reply(status=status, text=text, usage=usage, request_id=data.get("id"),
                 finish=choice.get("finish_reason"), reasoning_content=response_reasoning(data, api_key=token))


def answer(meter, transmit, key, turn, trial, messages):
    # A rejected admission never produced a model answer. Wait with a single worker.
    # Every HTTP attempt still gets its own durable row and occupies one RPM slot.
    require(0<=trial<=2, "H reply limit")
    step = f"turn/{turn}/{trial+1}"
    prompt = Request(messages,trial)
    stamp = digest(messages)
    db = meter.journal
    previous = db.lookup(key,step,stamp)
    ordinal = 1
    if previous:
        if previous["state"]=="ok":
            return unpacked(previous["parsed"])["text"]
        require(previous["state"]=="retry","reconcile incomplete AMD response")
        ordinal = previous["ordinal"]+1
    losses = db.db.execute("SELECT count(*) FROM attempts WHERE job=? AND step=? AND state='retry' "
                           "AND (http IS NULL OR http!=429)",(key,step)).fetchone()[0]
    while True:
        number=meter.admit(key,step,ordinal,turn,prompt,stamp)
        start=time.monotonic()
        try:
            reply=transmit(prompt)
        except BaseException:
            meter.settle(number,Reply(status=None,kind="unknown"),"unknown",time.monotonic()-start,None)
            raise
        if reply.kind=="ok":
            state="ok"
        elif reply.kind in calls.AMD_TRANSIENT:
            state="retry"
        else:
            state="fatal"
        parsed=dict(text=reply.text) if state=="ok" else None
        meter.settle(number,reply,state,time.monotonic()-start,parsed)
        if state=="ok":
            return reply.text
        meter.check()
        if reply.status!=429:
            losses+=1
            require(losses<3, "three missing transport replies")
        wait=max(reply.retry_after, min(120,20*max(1,meter.rate_streak)))
        if meter.limit is not None and meter.sent>=meter.limit:
            meter.stop("request_limit")
        meter.amd_backoff(wait)
        ordinal+=1


def execute(block, live, limit=None):
    plan.check_images(benchmarks=("hanabi",))
    jobs, bundles, info = setup()
    batch = tasks(jobs, block)
    identity = json.loads((AMD/"identity.json").read_text(encoding="utf8"))
    require(identity["card"]==amd.CARD and identity["requested"]==amd.MODEL
            and identity["results"][-1].get("model")==RETURNED, "check native 1214 identifier")
    # block4/study.sqlite3 retains the isolated admission checks and the rejected identifier.
    where = AMD / f"native{block}"
    manifest = dict(suite="policy_first_amd", protocol=dict(provider="amd", mode="live",
                    model=amd.MODEL, card=amd.CARD, serving=RETURNED, effort="low", base_url=amd.ENDPOINT,
                    token_caps=[8192,12288,16384], rpm=RPM, concurrency=WORKERS,
                    runner=sha(Path(__file__).read_bytes()), adapter=sha(Path(amd.__file__).read_bytes())),
                    jobs={m+"/"+k:info["conditions"][k] for k,m in batch}, study=info)
    with ledger.exclusive(where), Journal(where, create=live) as db:
        if live:
            db.bind(json.loads(dump(manifest)))
            db.set("pause",False)
        else:
            require(dump(db.get("manifest"))==dump(manifest), "changed AMD manifest")
        saved = db.results()
        todo = [(k,m) for k,m in batch if not live or m+"/"+k not in saved]
        if not todo:
            print("already complete",flush=True)
            return
        if not live:
            require(len(saved)==len(batch), "missing completed games")
        with (amd.client() if live else nullcontext()) as conn:
            if live:
                limits = amd.inspect(conn)
                require(limits["rpm"]>=RPM and limits["remaining"]>0, "no AMD capacity")
                if not db.get("before"):
                    db.set("before",limits)
                db.set("last_start",limits)
            meter = calls.Meter(db, live=live, limit=limit if live else 0)
            def transmit(prompt):
                require(live, "missing request on offline replay")
                return send(conn, db, prompt)
            def one(item):
                k, m = item
                key = m+"/"+k
                def ask(s,t,trial,msgs):
                    require(s==key, "case changed")
                    return answer(meter,transmit,key,t,trial,msgs)
                try:
                    meter.check()
                    result = play(jobs[k],m,bundles[m],ask,lambda *_:meter.check())
                    if live:
                        db.finish(key,result)
                        print(key, result["score"],len(db.finished()),"of",len(batch),"requests",db.count(),flush=True)
                    else:
                        require(dump(result)==dump(saved[key]),"AMD replay mismatch "+key)
                except calls.Pause:
                    if not live:
                        raise
                except BaseException:
                    meter.stop("inspect "+key)
                    raise
            try:
                with ThreadPoolExecutor(max_workers=(1 if limit else WORKERS) if live else 4) as pool:
                    list(pool.map(one,todo))
            finally:
                print("completed",len(db.finished()),"new attempts",meter.sent,"stop",meter.stopped,flush=True)
                if live:
                    db.set("after",amd.inspect(conn))
            if limit is None:
                require(not meter.stopped and len(db.finished())==len(batch),"unfinished AMD batch")


if __name__=="__main__":
    require(len(sys.argv)==3 and sys.argv[1] in ("live","replay","first"), "live/replay/first BLOCK")
    execute(int(sys.argv[2]),sys.argv[1]!="replay",1 if sys.argv[1]=="first" else None)
