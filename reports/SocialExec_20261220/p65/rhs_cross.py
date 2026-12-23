"""Post-hoc 2 x 2 development ablation. Exchange intact model-written files, no fitted parameters."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from statistics import fmean

from socialrsi.workspace.initial import InitialWorkspace
from socialrsi.workspace.paths import digest
from .design import HERE, ROOT, RUN, read, save_snapshot, seed, sha256_file
from .diagnose import load_case, replay
from .evaluate import Runner, advance, opening, signature
from .schedule import tasks
from .summarize import write_csv
from .verify import execute, image_id, parse, start, workspace


def exchange(signal, action):
    original=seed("rhs-"+action).export()["files"]
    original["signals.py"]=seed("rhs-"+signal).export()["files"]["signals.py"]
    return InitialWorkspace.build("rhs",original)


def trial(t,signal,action,manifest):
    """The same 50 simultaneous rounds, with fresh memory and exactly one source substitution."""
    base=load_case(t,action,manifest)
    template=exchange(signal,action)
    if signal==action:
        assert template.sha256==base["sha256"]
        return base
    name="predict_"+signal+"_act_"+action
    target=RUN/"cross"/name/(digest(t["pair_key"].encode())[:14]+".json")
    if target.is_file():
        existing=read(target)
        assert existing["sha256"]==template.sha256 and existing["pair"]==t["pair_key"]
        return existing
    image=manifest["image"]
    ws=workspace(t,template,image)
    details=[]
    with opening(t) as (engine,state),closing(Runner(ws,image)) as guest:
        while not engine.is_terminal(state):
            turn=len(details)+1
            view=start(ws,engine,state,turn)
            raw,elapsed=guest.step(ws)
            move,report=parse(engine,state,ws.seat,view,raw)
            if turn==1:
                real,error=execute(ws,"python auto.py")
                assert not error and json.loads(real)==report
                assert base["details"][0]["view_sha256"]==digest(ws._inputs["context.json"])
            advance(engine,state,move)
            row=state.history[-1]
            details.append(dict(visible=view,report=report,elapsed_s=elapsed,
                                outcome=dict(other=row["opp_choice"],payoff=row["eval_payoff"])))
        result=engine.score(state)
    assert len(details)==50
    record=dict(name=name,sha256=template.sha256,pair=t["pair_key"],details=details,
                score=result["primary_score"],status=result["termination_reason"])
    record=json.loads(json.dumps(record))
    replay(t,record)
    save_snapshot(target,record)
    return record


def run(t,frozen):
    cases={}
    entries=[]
    for signal,action in (("initial","initial"),("feedback","initial"),("initial","feedback"),("feedback","feedback")):
        record=trial(t,signal,action,frozen)
        key=("new_signal" if signal=="feedback" else "old_signal")+"_"+("new_action" if action=="feedback" else "old_action")
        cases[key]=record["score"]
        entries.append(dict(pair=t["pair_key"],signals=signal,strategy=action,sha256=record["sha256"],
                            score=record["score"],steps=[dict(move=z["report"]["move"]["action"],
                                prediction=z["report"]["evidence"]["p0"],other=z["outcome"]["other"],
                                payoff=z["outcome"]["payoff"]) for z in record["details"]],
                            guest_s=sum(z["elapsed_s"] for z in record["details"])))
    print(t["item_id"],t["evaluated_seat"],t["other_roles"],cases,flush=True)
    return dict(pair=t["pair_key"],other=t["other_roles"],seat=t["evaluated_seat"],**cases),entries


def main():
    frozen=read(HERE/"sealed.json")
    assert frozen["image"]==image_id() and frozen["runner"]==signature()
    assert all(sha256_file(ROOT/f)==v for f,v in frozen["inputs"].items())
    assert sum(r["split"]=="screen" for r in read(HERE/"replay.json")["rows"])==112
    bindings=dict(post_hoc=True,script=sha256_file(HERE/"rhs_cross.py"),seal=sha256_file(HERE/"sealed.json"),
                  scores=sha256_file(HERE/"scores.csv"),split="offline_dev",game="rhs",
                  comparison="all 8 original development conditions, swap signals.py only between initial and feedback")
    path=HERE/"rhs_cross_plan.json"
    if path.exists() and read(path)!=bindings:
        raise ValueError("Changed ablation inputs")
    save_snapshot(path,bindings)
    conditions=tasks()["offline_dev"]["rhs"]
    assert len(conditions)==8
    rows=[]
    entries=[]
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs=[pool.submit(run,t,frozen) for t in conditions]
        for job in jobs:
            row,block=job.result()
            rows.append(row)
            entries.extend(block)
    write_csv("rhs_cross.csv",rows)
    save_snapshot(HERE/"rhs_cross.json",dict(rows=entries))
    for other in ("WSLS","ToM2"):
        print(other,{k:fmean(x[k] for x in rows if x["other"]==other)
                     for k in rows[0] if "_signal_" in k})


if __name__=="__main__":
    main()
