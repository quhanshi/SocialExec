"""Paired vote vs feedback. One workspace per game, freshly initialized, no API use."""
from __future__ import annotations

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from itertools import groupby
from pathlib import Path
from statistics import mean
from types import SimpleNamespace

from reports.SocialExec_20261220.p65.evaluate import Runner, opening
from reports.SocialExec_20261220.p65.verify import image_id, start, workspace
from reports.SocialExec_20261220.p66.core import save_table
from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p70 import design as d
from reports.SocialExec_20261220.p72 import evaluate as prior
from reports.SocialExec_20261220.p74 import author, evaluate as old
from socialrsi.agents.socialexec_feedback import feedback_workspace
from socialrsi.agents.socialexec_feedback.votes import recommend
from socialrsi.experiments import rhs
from socialrsi.workspace.errors import DockerSandboxUnavailableError

HERE = Path(__file__).resolve().parent
RUN = d.ROOT/"runs/socialexec_p76"
ARMS = ("vote","feedback")


def templates():
    locked = d.read(author.HERE/"versions.json")["versions"]
    source = {}
    for n,v in locked.items():
        assert d.sha256_file(author.path(n)) == v["file"] and author.program(n).sha256 == v["workspace"]
        source[n] = author.path(n).read_bytes().decode()
    assert set(source) == set(author.VARIANTS) and len(source)==4
    base = author.program(old.BASE)
    return dict(base=base,**{a:feedback_workspace(base,source,use_history=(a=="feedback")) for a in ARMS})


def more():
    def condition(t):
        return t["item_id"],t["evaluated_seat"],t["other_roles"]
    allowed = {condition(r["task"]) for r in old.repeat_cases()}
    planned = rhs.plan(SimpleNamespace(split="screen",opponents=sorted({r[2] for r in allowed}),
                                       roles=["seeker","hider"],repeats=[4,5],arms=["SocialExec"]))
    tasks = [e.manifest_entry() for e in planned]
    rows = [dict(game="rhs",batch=f"repeat_{t['repeat']}",pair=t["pair_key"],task=t)
            for t in tasks if condition(t) in allowed]
    assert len(rows)==len({r["pair"] for r in rows})==12
    assert not {r["pair"] for r in rows}.intersection(r["pair"]for r in old.repeat_cases()+old.dev()+prior.pilot())
    return rows


def settle(stats, ev, n, payoff, changed, arm):
    """Independently verify the guest's pre-decision records and the subsequent update."""
    cmp = ev["comparison"]
    votes = cmp["votes"]
    assert cmp["resolved_through"]==n-1 and cmp["prior_wins_losses"]==stats
    assert cmp["use_history"]==(arm=="feedback")
    switch, weight = recommend(stats,votes,arm=="feedback")
    assert cmp["weight"]==weight and switch==changed
    assert payoff in (1,-1)
    other_won = (payoff>0)==changed
    for name, backs in votes.items():
        if backs:
            stats[name][int(not other_won)] += 1


def play(row, arm, template, seal):
    task, pair = row["task"], row["pair"]
    file = RUN/arm/(d.canonical(pair)[:16]+".json")
    stamp = d.canonical([seal,arm,row])
    if file.is_file():
        record = d.read(file)
        assert record["stamp"] == stamp
        return record
    image = seal["image"]
    ws = workspace(task,template,image)
    assert not ws.files.get("memory.json")
    steps,stats = [],{k:[0,0] for k in author.VARIANTS}
    init = world.opening if row["batch"]=="pilot" else opening
    with init(task) as (game,state),closing(Runner(ws,image)) as guest:
        for n in range(1,51):
            view = start(ws,game,state,n)
            raw,_ = guest.step(ws)
            report,base,_ = prior.validate(game,state,ws.seat,view,raw,arm=="base")
            move = report["move"]
            payoff = world.advance(game,state,ws.seat,move)["payoff"]
            changed = base != move
            if arm!="base":
                settle(stats,report["evidence"],n,payoff,changed,arm)
            steps.append(dict(t=n,base=base,move=move,payoff=payoff,changed=changed,evidence=report["evidence"]))
        score,end = world.outcome(game,state)
        assert score == sum(t["payoff"] for t in steps)
    result = dict(stamp=stamp,pair=pair,batch=row["batch"],item=task["item_id"],name=arm,seat=ws.seat,
                  repeat=task["repeat"],score=score,end=end,error="",turns=steps)
    return d.frozen(file,result)


def collect(rows, versions, seal, workers):
    def launch(row, arm):
        try:
            return play(row,arm,versions[arm],seal)
        except DockerSandboxUnavailableError as exc:
            if "docker info timed out" not in str(exc):
                raise
            return play(row,arm,versions[arm],seal)
    out = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        tasks = {pool.submit(launch,row,arm):(row["pair"],arm) for row in rows
                 for arm in (ARMS if "prior" in row else ("base",*ARMS))}
        for f in as_completed(tasks):
            out[tasks[f]] = f.result()
            if len(out)%6==0 or len(out)==len(tasks):
                print(len(out),"/",len(tasks),flush=True)
    details, archive = [], {}
    for r in rows:
        p = r["pair"]
        ref = r
        if "prior" not in ref:
            base = out[p,"base"]
            ref = dict(base=base["score"],prior=[t["move"] for t in base["turns"]])
        left,right = [out[p,a] for a in ARMS]
        fork = None
        for x,y in zip(left["turns"],right["turns"],strict=True):
            assert x["base"]==y["base"]
            for k in ("votes","prior_wins_losses","weight","resolved_through"):
                assert x["evidence"]["comparison"][k] == y["evidence"]["comparison"][k]
            if x["move"]!=y["move"]:
                fork=x["t"]
                break
            assert x["payoff"]==y["payoff"]
        archive[p] = {a:[t["move"] for t in out[p,a]["turns"]] for a in ARMS}
        archive[p]["base"] = ref["prior"]
        for a in ARMS:
            episode = out[p,a]
            metric = old.pair(episode,ref)
            disagreed = [s for s in episode["turns"] if any(s["evidence"]["comparison"]["votes"].values())]
            details.append(dict(**metric,split=fork,proposed=len(disagreed),
                                vs_vote=episode["score"]-left["score"]))
    return details,archive


def decide(details):
    summary = []
    for group,rs in groupby(sorted(details,key=lambda r:r["batch"]),key=lambda r:r["batch"]):
        rows = list(rs)
        fb = [r for r in rows if r["name"]=="feedback"]
        vote = [r for r in rows if r["name"]=="vote"]
        assert len(fb)==len(vote)
        summary.append(dict(batch=group,n=len(fb),base=mean(r["base"] for r in fb),
                            vote=mean(r["score"] for r in vote),feedback=mean(r["score"] for r in fb),
                            vs_base=mean(r["delta"] for r in fb),vs_vote=mean(r["vs_vote"] for r in fb),
                            vote_changes=sum(r["changed"] for r in vote),
                            feedback_changes=sum(r["changed"] for r in fb),
                            distinct=sum(bool(r["split"]) for r in fb)))
    fresh = [s for s in summary if s["batch"].startswith("repeat_")]
    assert len(fresh)==2 and len(summary)==4 and all(s["n"]==6 for s in summary)
    passed = (min(s["vs_base"] for s in summary)>=0 and sum(s["vs_base"] for s in fresh)>0
              and sum(s["vs_vote"] for s in fresh)>0)
    return summary,passed


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--workers",type=int,default=1,choices=(1,2))
    args = parser.parse_args()
    rows = old.dev()+more()
    versions = templates()
    image = image_id()
    assert image == d.panel()[0].image
    seal = d.frozen(HERE/"protocol.json",dict(image=image,runner=d.sha256_file(Path(__file__)),
                    plan=d.sha256_file(HERE/"PLAN.md"),cases=d.canonical(rows),
                    workspaces={a:t.sha256 for a,t in versions.items()}))
    details,archive = collect(rows,versions,seal,args.workers)
    summary,passed = decide(details)
    save_table(HERE/"games.csv",details)
    save_table(HERE/"summary.csv",summary)
    d.frozen(HERE/"trajectories.json",archive)
    d.frozen(HERE/"decision.json",dict(protocol=d.canonical(seal),eligible=passed,summary=summary))
    print(summary, "eligible",passed,flush=True)
    if passed:
        pilot = [r for r in prior.pilot() if r["game"]=="rhs"]
        extra,traces = collect(pilot,versions,seal,args.workers)
        save_table(HERE/"pilot.csv",extra)
        d.frozen(HERE/"pilot_trajectories.json",traces)


if __name__ == "__main__":
    main()
