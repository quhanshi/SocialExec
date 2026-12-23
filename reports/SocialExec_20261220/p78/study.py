"""Replicate P76 on unused repeats of the same development IDs. Never send a model request."""
from __future__ import annotations

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from pathlib import Path
from statistics import mean
from types import SimpleNamespace

from reports.SocialExec_20261220.p65.evaluate import Runner, opening
from reports.SocialExec_20261220.p65.verify import image_id, start, workspace
from reports.SocialExec_20261220.p66.core import save_table
from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p70 import design as d
from reports.SocialExec_20261220.p70.analyze import wtl
from reports.SocialExec_20261220.p72.evaluate import validate
from reports.SocialExec_20261220.p76 import study as previous
from socialrsi.agents.socialexec_feedback.votes import recommend
from socialrsi.experiments import rhs
from socialrsi.workspace.errors import DockerSandboxUnavailableError
from socialrsi.workspace.initial import InitialWorkspace

HERE = Path(__file__).resolve().parent
RUN = d.ROOT / "runs/socialexec_p78"
ARMS = ("base","vote","feedback","rotated")
OTHERS = ("base","vote","rotated")
REPEATS = (6,7,8,9)


def conditions():
    def key(t):
        return t["item_id"],t["evaluated_seat"],t["other_roles"]
    old = previous.more()
    allowed = {key(r["task"]) for r in old}
    assert len(allowed)==6
    plan = rhs.plan(SimpleNamespace(split="screen",opponents=sorted({k[2] for k in allowed}),
                                    roles=["seeker","hider"],repeats=list(REPEATS),arms=["SocialExec"]))
    rows = [e.manifest_entry() for e in plan]
    tasks = [r for r in rows if key(r) in allowed]
    assert len(tasks)==len({t["pair_key"] for t in tasks})==24
    assert all({key(t) for t in tasks if t["repeat"]==rep} == allowed for rep in REPEATS)
    assert not {t["pair_key"] for t in tasks} & {r["pair"] for r in old+previous.old.dev()+previous.old.repeat_cases()}
    return tasks


def templates():
    old = d.read(previous.HERE/"protocol.json")
    ws = previous.templates()
    assert {a:t.sha256 for a,t in ws.items()}==old["workspaces"]
    files = ws["feedback"].export()["files"]
    original = "    switch, weight = recommend(stats, votes, _use_history)"
    assert files["strategy.py"].count(original) == 1
    replacement = """    order = sorted(stats)
    inputs = {key: stats[order[(i+1) % len(order)]] for i,key in enumerate(order)}
    switch, weight = recommend(inputs, votes, _use_history)"""
    files["strategy.py"] = files["strategy.py"].replace(original,replacement)
    ws["rotated"] = InitialWorkspace.build("rhs",files)
    return ws


def rotate(stats):
    keys=sorted(stats)
    return {k:stats[v] for k,v in zip(keys,keys[1:]+keys[:1],strict=True)}


def rollout(task,arm,template,lock):
    stamp = d.canonical([lock,task,arm])
    file = RUN/arm/(d.canonical(task["pair_key"])[:16]+".json")
    if file.exists():
        result = d.read(file)
        assert result["stamp"]==stamp
        return result
    seat = task["evaluated_seat"]
    image = lock["image"]
    ws = workspace(task,template,image)
    stats = {k:[0,0] for k in previous.author.VARIANTS}
    steps = []
    with opening(task) as (engine,state),closing(Runner(ws,image)) as guest:
        for n in range(1,51):
            view = start(ws,engine,state,n)
            raw,_ = guest.step(ws)
            report,base,_ = validate(engine,state,seat,view,raw,arm=="base")
            action = report["move"]
            change = action!=base
            votes = {}
            if arm!="base":
                cmp=report["evidence"]["comparison"]
                votes=cmp["votes"]
                assert cmp["resolved_through"]==n-1 and stats==cmp["prior_wins_losses"]
                actual=rotate(stats) if arm=="rotated" else stats
                assert recommend(actual,votes,arm!="vote") == (change, cmp["weight"])
            payoff = world.advance(engine,state,seat,action)["payoff"]
            assert payoff in (-1,1)
            for k,backs in votes.items():
                if backs:
                    stats[k][int((payoff==1)!=change)] += 1
            steps.append(dict(action=action["action"],payoff=payoff,prior=base["action"],votes=votes))
        score,_ = world.outcome(engine,state)
    assert score==sum(t["payoff"] for t in steps)
    return d.frozen(file,dict(stamp=stamp,score=score,steps=steps))


def summarize(rows):
    out = []
    for label,group in ([("all",rows)]+[(str(rep),[r for r in rows if r["repeat"]==rep]) for rep in REPEATS]
                       +[(item,[r for r in rows if r["item"]==item]) for item in sorted({r["item"] for r in rows})]
                       +[(seat,[r for r in rows if r["seat"]==seat]) for seat in ("hider","seeker")]):
        result = dict(group=label,n=len(group))
        for a in ARMS:
            result[a] = mean(r[a] for r in group)
            result[a+"_changes"] = sum(r[a+"_changes"] for r in group)
        for a in OTHERS:
            delta = [r["feedback"]-r[a] for r in group]
            result["vs_"+a] = mean(delta)
            result["wtl_"+a] = wtl(delta)
        out.append(result)
    return out


def study(workers):
    tasks,ws = conditions(),templates()
    image=image_id()
    assert image==d.read(previous.HERE/"protocol.json")["image"]
    lock=d.frozen(HERE/"protocol.json",dict(tasks=d.canonical(tasks),plan=d.sha256_file(HERE/"PLAN.md"),
                   runner=d.sha256_file(Path(__file__)),image=image,versions={k:t.sha256 for k,t in ws.items()}))

    def job(task,arm):
        try:
            return rollout(task,arm,ws[arm],lock)
        except DockerSandboxUnavailableError as exc:
            if "docker info timed out" not in str(exc):
                raise
            return rollout(task,arm,ws[arm],lock)

    data = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(job,t,a):(t["pair_key"],a) for t in tasks for a in ARMS}
        for f in as_completed(futures):
            data[futures[f]] = f.result()
            if len(data)%8==0:
                print(len(data),"/",len(futures),flush=True)
    rows,archive = [],{}
    for t in tasks:
        k=t["pair_key"]
        row=dict(pair=k,repeat=t["repeat"],item=t["item_id"],seat=t["evaluated_seat"])
        archive[k]={}
        for a in ARMS:
            result=data[k,a]
            steps=result["steps"]
            row[a]=result["score"]
            row[a+"_changes"]=sum(s["action"]!=s["prior"] for s in steps)
            row[a+"_same_round"]=2*sum(s["payoff"] for s in steps if s["action"]!=s["prior"])
            archive[k][a]="".join(str(s["action"]) for s in steps)
        for a in OTHERS:
            left,right=data[k,a]["steps"],data[k,"feedback"]["steps"]
            split=None
            for i,(x,y) in enumerate(zip(left,right,strict=True),1):
                assert x["prior"]==y["prior"] and (a=="base" or x["votes"]==y["votes"])
                if x["action"]!=y["action"]:
                    split=i
                    break
                assert x["payoff"]==y["payoff"]
            if not split:
                assert row[a]==row["feedback"]
            row["first_"+a]=split
            row["vs_"+a]=row["feedback"]-row[a]
        rows.append(row)
    summary=summarize(rows)
    omitted={k:mean(r["vs_base"] for r in rows if r["item"]!=k) for k in sorted({r["item"] for r in rows})}
    consider=all(summary[0]["vs_"+a]>0 for a in OTHERS) and min(omitted.values())>0
    save_table(HERE/"pairs.csv",rows)
    save_table(HERE/"summary.csv",summary)
    d.frozen(HERE/"moves.json",archive)
    d.frozen(HERE/"decision.json",dict(leave_one_out=omitted,consider_text=consider,summary=summary[0]))
    print(summary[0],omitted,consider)


if __name__=="__main__":
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("--workers",choices=(1,2,3),type=int,default=2)
    study(parser.parse_args().workers)
