"""Only development data can enter ranking. All actions come from the isolated complete workspace."""
from argparse import ArgumentParser
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from fractions import Fraction
from statistics import mean
from types import SimpleNamespace

from reports.SocialExec_20261220.p65.verify import execute, image_id, start, workspace
from reports.SocialExec_20261220.p66.core import cases, save_table
from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p79.panels import IMAGES
from reports.SocialExec_20261220.p79.trial import rollout
from socialrsi.runtime.storage import run_lock
from socialrsi.workspace.errors import DockerSandboxUnavailableError
from .author import HERE, RUN, ROOT, canonical, frozen, read, sha256_file
from .provenance import load_program, prepare


def development():
    tasks=[r["task"] for r in cases() if r["game"]=="rhs"]
    assert len(tasks)==len({t["pair_key"] for t in tasks})==12
    assert {t["item_id"] for t in tasks}=={"rhs_s03","rhs_s04","rhs_s05"}
    assert all(t["split"]=="screen" for t in tasks)
    assert len({(t["evaluated_seat"],t["other_roles"]) for t in tasks})==4
    return tasks


def verify_runtime():
    if not __debug__:
        raise RuntimeError("Requires assertions")
    assert image_id()==IMAGES["guest"]
    protocol=read(HERE.parent/"p79/protocol.json")
    assert all(sha256_file(ROOT/name)==value for name,value in protocol["code"].items())
    return frozen(HERE/"development.json",dict(plan=sha256_file(HERE/"PLAN.md"),
        code=sha256_file(HERE/"develop.py"),author=sha256_file(HERE/"author.py"),
        verifier=sha256_file(HERE/"provenance.py"),runner=canonical(protocol),
        cases=canonical(development()),image=IMAGES["guest"]))


def grade(rows):
    if len(rows)!=12 or any(r.get("error") or r.get("score") is None for r in rows):
        return None
    if {r["pair"] for r in rows}!={t["pair_key"] for t in development()}:
        raise ValueError("Not the declared development panel")
    buckets=defaultdict(list)
    for r in rows:
        buckets[r["seat"],r["other"]].append(int(r["score"]))
    assert len(buckets)==4
    means={k:Fraction(sum(v),len(v)) for k,v in buckets.items()}
    return sum(means.values())/4, min(means.values()), means


def ranking(groups):
    standings=[]
    for name,rows in groups.items():
        q=grade(rows)
        if q:
            standings.append((-q[0],-q[1],name))
    return [name for _,_,name in sorted(standings)]


def retry_infrastructure(fn,*args):
    try:
        return fn(*args)
    except DockerSandboxUnavailableError as exc:
        if "docker info timed out" not in str(exc):
            raise
        return fn(*args)


def check(name,program,t,seal):
    stamp=canonical([name,program.sha256,t,seal])
    out=HERE/"authors"/name/"check.json"
    if out.exists():
        item=read(out)
        assert item["stamp"]==stamp
        return item
    ws=workspace(t,program,seal["image"])
    with world.opening(t) as (game,state):
        start(ws,game,state,1)
        _,error=execute(ws,"python checks.py")
    return frozen(out,dict(name=name,stamp=stamp,passed=not error,error=error[-600:]))


def one(name,program,t,seal):
    key=t["pair_key"]
    file=RUN/"development"/name/(canonical(key)[:18]+".json")
    stamp=canonical([name,program.sha256,t,seal])
    if file.exists():
        result=read(file)
        assert result["stamp"]==stamp
        return result
    result=dict(name=name,pair=key,seat=t["evaluated_seat"],other=t["other_roles"],
                item=t["item_id"],repeat=t["repeat"],stamp=stamp,score=None,error="")
    try:
        episode=rollout((dict(task=t),SimpleNamespace(**t)),program,None)
    except ValueError as exc:
        result["error"]=str(exc)[-550:]
    else:
        assert len(episode["moves"])==50 and episode["score"]==sum(x["payoff"] for x in episode["info"])
        result.update(score=episode["score"],end=episode["end"],evidence=canonical(episode["reports"]),
                      actions="".join(str(m["action"]) for m in episode["moves"]))
    return frozen(file,result)


def develop(wave,workers):
    if (HERE/"qualified.json").exists():
        raise RuntimeError("Already qualified")
    tasks=development()
    seal=verify_runtime()
    folder=HERE/"waves"/wave
    spec=read(folder/"plan.json")
    entries=prepare(wave)
    assert set(spec["jobs"])==set(entries)
    permitted={}
    for name,v in sorted(entries.items()):
        if v["workspace"]:
            p=load_program(name)
            assert p.sha256==v["workspace"]
            permitted[name]=p
    tests={}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        calls={pool.submit(retry_infrastructure,check,n,p,tasks[0],seal):n for n,p in permitted.items()}
        for f in as_completed(calls):
            name=calls[f]
            tests[name]=f.result()["passed"]
            print("checks",name,tests[name],flush=True)
        jobs={pool.submit(retry_infrastructure,one,n,p,t,seal):(n,t["pair_key"])
              for t in tasks for n,p in permitted.items() if tests[n]}
        data={}
        for f in as_completed(jobs):
            data[jobs[f]]=f.result()
            if len(data)%8==0 or len(data)==len(jobs):
                print("completed",len(data),"/",len(jobs),flush=True)
    groups={n:[data[n,t["pair_key"]] for t in tasks] for n in permitted if tests[n]}
    order=ranking(groups)
    rows=[]
    for n,v in sorted(entries.items()):
        items=groups.get(n,[])
        g=grade(items)
        row=dict(name=n,base=spec["jobs"][n]["base"],program=v["workspace"],checks=tests.get(n),
                 eligible=g is not None,rank=order.index(n)+1 if n in order else None,
                 valid=sum(not x["error"] for x in items))
        if g:
            row.update(balanced=float(g[0]),worst=float(g[1]),mean=mean(x["score"] for x in items),
                       **{a+"_"+b:float(m) for (a,b),m in g[2].items()})
        rows.append(row)
        print(n,row.get("balanced"),row["rank"])
    frozen(folder/"ranking.json",dict(order=order,rows=rows,seal=canonical(seal),runs=canonical(groups)))
    frozen(folder/"development.json",groups)
    save_table(folder/"scores.csv",rows)
    if groups:
        save_table(folder/"games.csv",[r for rs in groups.values() for r in rs])


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("wave")
    p.add_argument("--workers",type=int,choices=range(1,5),default=3)
    args=p.parse_args()
    with run_lock(RUN/"development"):
        develop(args.wave,args.workers)
