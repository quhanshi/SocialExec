"""Run a fixed task program in an isolated session. Never execute its Python on the host."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from statistics import fmean
from time import monotonic

from reports.SocialExec_20261220.p65.evaluate import Runner, opening, advance
from reports.SocialExec_20261220.p65.verify import image_id, execute, parse, start, workspace
from socialrsi.workspace.paths import digest
from .core import (HERE, RUN, P65, ROOT, GAMES, BATCHES, PRIOR, canonical, frozen, read, work, subset,
                   sha256_file, save_table, table)


def experiment():
    image=image_id()
    ref=read(P65/"sealed.json")
    if image!=ref["image"]:
        raise ValueError("Inconsistent image")
    files=[HERE/"PLAN.md",HERE/"conditions.json",HERE/"assess.py",HERE/"core.py",
           P65/"evaluate.py",P65/"verify.py",P65.parent/"p64/evaluate.py"]
    files.extend(ROOT/"src/socialrsi"/p for p in ("workspace/shell.py","workspace/initial.py",
        "workspace/shell_lib/starter/auto.py","adapters/benchmarks/rhs/adapter.py",
        "adapters/benchmarks/ct/adapter.py","adapters/benchmarks/hanabi/adapter.py"))
    data=dict(image=image,inputs={p.relative_to(ROOT).as_posix():sha256_file(p) for p in files})
    return frozen(HERE/"experiment.json",data)


def register(name,spec):
    template=work(name)
    manifest=dict(name=name,game=template.benchmark,sha256=template.sha256,experiment=canonical(spec),
                  image=spec["image"])
    return frozen(HERE/"locked"/(name+".json"),manifest)


def check(lock):
    name,game=lock["name"],lock["game"]
    path=HERE/"checks"/(name+".json")
    if path.exists():
        old=read(path)
        assert old["lock"]==lock
        return old
    t=subset(game,"added")[0]["task"]
    template=work(name)
    assert template.sha256==lock["sha256"]
    with opening(t) as (engine,state):
        ws=workspace(t,template,lock["image"])
        start(ws,engine,state,1)
        _,test=execute(ws,"python checks.py")
        ws=workspace(t,template,lock["image"])
        view=start(ws,engine,state,1)
        raw,err=execute(ws,"python auto.py")
        first=None
        if not err:
            try:
                _,first=parse(engine,state,ws.seat,view,raw)
            except ValueError as error:
                err=str(error)
        error=test or err
        print(name,"checks",error[-300:] or "ok",flush=True)
        return frozen(path,dict(lock=lock,error=error,test=test,opening_error=err,first=first,pair=t["pair_key"]))


def path_for(name,case):
    return RUN/"trials"/name/(canonical(case["pair"])[:16]+".json")


def trial(lock,case):
    t=case["task"]
    name=lock["name"]
    game=lock["game"]
    image=lock["image"]
    path=path_for(name,case)
    if path.exists():
        old=read(path)
        assert old["lock"]==lock and old["pair"]==case["pair"]
        return old
    assert t["benchmark"]==game
    template=work(name)
    assert template.sha256==lock["sha256"]
    ws=workspace(t,template,image)
    seat=ws.seat
    details=[]
    error=""
    started=monotonic()
    score=None
    status="error"
    with opening(t) as (engine,state),closing(Runner(ws,image)) as guest:
        while not engine.is_terminal(state):
            turn=len(details)+1
            view=start(ws,engine,state,turn)
            step=dict(turn=turn,visible=view,view_sha256=digest(ws._inputs["context.json"]))
            details.append(step)
            try:
                raw,elapsed=guest.step(ws)
                action,report=parse(engine,state,seat,view,raw)
            except ValueError as exc:
                error=str(exc)
                step["error"]=error
                break
            step.update(report=report,elapsed_s=elapsed)
            if turn==1:
                witness=read(HERE/"checks"/(name+".json"))
                if witness["pair"]==case["pair"]:
                    assert witness["first"]==report
            if game=="hanabi":
                before=state.misfires,state.critical_discards
                engine.execute_action(state,action)
                step["lost_life"]=int(state.misfires>before[0])
                step["critical_discard"]=int(state.critical_discards>before[1] and not step["lost_life"])
                if not engine.is_terminal(state):
                    engine.advance_non_evaluated(state,None)
            else:
                advance(engine,state,action)
                if game=="rhs":
                    item=state.history[-1]
                    step["outcome"]=dict(other=item["opp_choice"],payoff=item["eval_payoff"])
        if not error:
            outcome=engine.score(state)
            score=outcome["primary_score"]
            status=outcome["termination_reason"]
    row=dict(pair=case["pair"],game=game,lock=lock,batch=case["batch"],seat=seat,
             details=details,score=score,status=status,error=error,elapsed_s=round(monotonic()-started,4))
    frozen(path,row)
    print(name,case["batch"],t["item_id"],seat,score,case["text"],error[-120:],flush=True)
    return row


def compact(case,row):
    t=case["task"]
    moves=[e["report"] for e in row["details"] if e.get("report")]
    return dict(name=row["lock"]["name"],sha256=row["lock"]["sha256"],pair=case["pair"],batch=case["batch"],
                game=row["game"],item=t["item_id"],seat=t["evaluated_seat"],other=t["other_roles"],
                opening=t["opening_sha256"],score=row["score"],text=case["text"],
                delta=row["score"]-case["text"] if not row["error"] else None,
                end=row["status"],actions=len(moves),reports=canonical(moves),error=row["error"][-500:])


def group(rows):
    complete=all(r["score"] is not None for r in rows)
    return dict(n=len(rows),text=fmean(x["text"] for x in rows),
                score=fmean(x["score"] for x in rows) if complete else None,
                delta=fmean(x["delta"] for x in rows) if complete else None,
                passed=complete and sum(x["delta"] for x in rows)>0)


def evaluate(lock,pool,full=False):
    game,name=lock["game"],lock["name"]
    path=HERE/"candidates"/(name+".json")
    if path.exists():
        out=read(path)
        assert out["lock"]==lock
        print(name,"existing",out["passed"],flush=True)
        return out
    checks=check(lock)
    results={}
    complete=[]
    if not checks["error"]:
        for batch in ("added","original"):
            cases=subset(game,batch)
            jobs=[pool.submit(trial,lock,c) for c in cases]
            rows=[compact(c,j.result()) for c,j in zip(cases,jobs,strict=True)]
            result=group(rows)
            complete+=rows
            results[batch]=result
            print(name,batch,"mean delta",result["delta"],flush=True)
            if not result["passed"] and not full:
                break
    passed=len(results)==2 and all(r["passed"] for r in results.values())
    return frozen(path,dict(lock=lock,checks=not checks["error"],scores=results,rows=complete,passed=passed))


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("names",nargs="+")
    ap.add_argument("--workers",type=int,default=4)
    ap.add_argument("--check",action="store_true")
    ap.add_argument("--full",action="store_true")
    args=ap.parse_args()
    spec=experiment()
    locks=[register(n,spec) for n in args.names]
    if not 1<=args.workers<=6:
        raise ValueError("Use a small offline worker pool")
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        if args.check:
            list(pool.map(check,locks))
            return
        solved=set()
        for lock in locks:
            if lock["game"] in solved:
                continue
            record=evaluate(lock,pool,args.full)
            if record["passed"]:
                solved.add(lock["game"])
                print("PASSED",lock["name"],flush=True)


if __name__=="__main__":
    main()
