"""Repeat all fixed CT pairs with P73's exact play function and independent receipts."""
from __future__ import annotations

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal
from pathlib import Path
from statistics import mean
from threading import BoundedSemaphore

from reports.SocialExec_20261220.p66.core import save_table, table
from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p67.meter import Meter
from reports.SocialExec_20261220.p69.analyze import ledger
from reports.SocialExec_20261220.p70 import design as d
from reports.SocialExec_20261220.p70.analyze import wtl
from reports.SocialExec_20261220.p72.author import profile
from reports.SocialExec_20261220.p73 import audit, play, resume
from socialrsi.runtime.accounting import ACTIVE_REQUEST
from socialrsi.runtime.storage import run_lock
from socialrsi.agents.socialexec_compare.agent import delivery
from socialrsi.agents.socialexec.revisions import encode
from socialrsi.workspace.paths import digest

HERE = Path(__file__).resolve().parent
ROOT = d.ROOT/"runs/socialexec_p75"
FIRST = play.RUN


def folder(rep):
    return FIRST if rep==1 else ROOT/f"r{rep}"


def location(rep,job):
    return folder(rep)/"finished"/(job+".json")


def authorized():
    jobs,templates,fix,seal = resume.current()
    assert fix == d.read(play.HERE/"correction.json")
    jobs = [(c,a) for c,a in jobs if c.game=="ct"]
    assert len(jobs)==20 and d.CAP == 3 and d.CONCURRENCY == 16
    prior = {play.key(c,a):d.sha256_file(location(1,play.key(c,a))) for c,a in jobs}
    protocol = dict(fix=d.canonical(fix),parent=prior,plan=d.sha256_file(HERE/"PLAN.md"),
                    runner=d.sha256_file(Path(__file__)),limit=str(d.CAP),model=d.MODEL)
    return jobs,templates["ct"],seal,protocol


def run():
    jobs,template,seal,protocol = authorized()
    settings = profile()
    sem = BoundedSemaphore(1)
    with run_lock(ROOT):
        d.frozen(HERE/"protocol.json",protocol)
        d.frozen(ROOT/"protocol.json",protocol)
        meter = Meter(ROOT)
        assert not meter.bad and not meter.pending

        def worker(c, arm):
            name = play.key(c,arm)
            path = location(rep,name)
            if path.exists():
                assert d.read(path)["pair"] == c.pair
                return
            if (ROOT/".pause.request").exists():
                raise RuntimeError("Operator pause")
            with meter.scope(record_key=f"r{rep}_{name}",attempt=1,evaluated_model=d.MODEL):
                try:
                    result = play.play(c,template,arm,sem,settings,seal["starts"][name])
                    d.frozen(path,result)
                finally:
                    meter.abandon(ACTIVE_REQUEST.get())

        for rep in (2,3):
            # One directory per whole round in this dedicated process. Restore it before analysis.
            play.RUN = folder(rep)
            try:
                with ThreadPoolExecutor(max_workers=4) as pool:
                    pending = [pool.submit(worker,*job) for job in (jobs[::-1] if rep==2 else jobs)]
                    for n,f in enumerate(as_completed(pending),1):
                        f.result()
                        print(rep,n,"/ 20",round(meter.spent,6),flush=True)
            finally:
                play.RUN = FIRST
            assert not (meter.bad or meter.pending or meter.write_failed)


def score(c, arm, rep, seal, calls):
    job = play.key(c,arm)
    result = d.read(location(rep,job))
    assert result["pair"] == c.pair and result["arm"] == arm and result["key"] == job
    assert result["opening"] == c.task.opening_sha256
    assert result["workspace"] == seal["protocol"]["workspaces"]["ct"] and not result["parse_failed"]
    assert result["calls"][0]["stamp"] == seal["starts"][job]["prompt"]
    if rep>1:
        assert sum(r["ok"] for r in calls) >= len(result["calls"])
    for i,call in enumerate(result["calls"],1):
        receipt = d.read(folder(rep)/"memo"/job/f"{i:04d}.json")
        assert (receipt["stamp"],receipt["turn"]) == (call["stamp"],call["turn"])
        assert call["max_tokens"] == d.MAX_TOKENS
    with world.opening(c.task.manifest_entry()) as (engine,state):
        seat = c.task.evaluated_seat
        for t in result["turns"]:
            view = engine.seat_view(state,seat)
            assert t["view"] == d.canonical(view.extra_visible)
            output = delivery("ct",view.extra_visible,t["report"],arm=="compare")
            assert t["receipt"] == digest(encode(output).encode())
            assert t["effects"] == world.advance(engine,state,seat,t["action"])
        assert world.outcome(engine,state) == (result["score"],result["end"])
    return result


def aggregate(pairs, group):
    ps = [p for p in pairs if p["rep"] in group]
    items = {p["item"] for p in ps}
    assert len(ps)==10*len(group) and len(items)==5
    by_item = [mean(r["delta"] for r in ps if r["item"] == item) for item in sorted(items)]
    omitted = [mean(r["delta"] for r in ps if r["item"]!=item) for item in sorted(items)]
    return dict(reps=",".join(map(str,group)),pairs=len(ps),boards=len(items),
                prior=mean(r["prior"] for r in ps),compare=mean(r["compare"] for r in ps),
                delta=mean(r["delta"] for r in ps),wtl=wtl([r["delta"] for r in ps]),
                board_wtl=wtl(by_item),min_omitted=min(omitted),max_omitted=max(omitted),
                text=mean(r["text"] for r in ps),direct=mean(r["direct"] for r in ps),
                memory=mean(r["memory"] for r in ps),
                **{a+"_"+k:sum(r[a+"_"+k] for r in ps) for a in play.ARMS
                   for k in ("override","match","other","manual","errors","steps")})


def analyze():
    seal = d.read(play.HERE/"preflight.json")
    protocol = d.read(HERE/"protocol.json")
    assert protocol==d.read(ROOT/"protocol.json") and d.sha256_file(Path(__file__))==protocol["runner"]
    assert protocol["fix"]==d.canonical(resume.correction(seal))
    assert all(d.sha256_file(location(1,k))==v for k,v in protocol["parent"].items())
    usage,calls = ledger(ROOT)
    assert not usage["unsettled"] and not usage["unpriced"] and Decimal(usage["booked"])<=d.CAP
    refs = {r["pair"]:r for r in table(d.HERE/"pairs.csv")}
    rows,archive = [],{}
    for rep in (1,2,3):
        for c in d.panel():
            if c.game!="ct":
                continue
            records = []
            metrics = {}
            for a in play.ARMS:
                label = f"r{rep}_"+play.key(c,a)
                row = score(c,a,rep,seal,calls[label])
                archive[label] = {k:v for k,v in row.items() if k!="calls"}
                records.append(row)
                decisions = [audit.classify(t) for t in row["turns"]]
                counts = audit.counts(decisions)
                metrics.update({a+"_"+k:v for k,v in counts.items()})
                metrics[a+"_steps"] = len(decisions)
                assert counts["calls"] == len(row["calls"])
            ref = refs[c.pair]
            rows.append(dict(rep=rep,**audit.pair_info(c,*records),text=float(ref["text"]),
                             direct=float(ref["direct"]),memory=float(ref["memory"]),**metrics))
    assert len(rows)==30 and sum(len(v) for v in calls.values())==usage["requests"]
    summary = [aggregate(rows,g) for g in ((1,),(2,),(3,),(2,3),(1,2,3))]
    save_table(HERE/"pairs.csv",rows)
    save_table(HERE/"summary.csv",summary)
    d.frozen(HERE/"usage.json",usage)
    d.frozen(HERE/"trajectories.json",archive)
    print(usage)
    for r in summary:
        print(r["reps"],r["prior"],r["compare"],r["delta"],r["wtl"],r["min_omitted"],r["max_omitted"])


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("audit","live","check"),default="check",nargs="?")
    mode = parser.parse_args().action
    if mode=="check":
        print(len(authorized()[0]),"CT arms ready")
    else:
        if mode=="live":
            run()
        analyze()
