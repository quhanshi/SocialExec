"""P73 controlled replay of the pilot seats. Live calls require the explicit live subcommand."""
from __future__ import annotations

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor, wait
from threading import BoundedSemaphore
import time

from reports.SocialExec_20261220.p67.meter import Meter
from reports.SocialExec_20261220.p70 import design as d
from reports.SocialExec_20261220.p71 import online
from reports.SocialExec_20261220.p72 import author, evaluate
from socialrsi.runtime.accounting import ACTIVE_REQUEST
from socialrsi.runtime.storage import run_lock
from .play import ARMS, HERE, RUN, key, play


def coverage(game, rows):
    """This choice must not depend on the score, the opponent, or pilot results."""
    valid = []
    for n in {r["name"] for r in rows if r["name"].startswith(game+"-")}:
        group = [r for r in rows if r["name"] == n]
        if ({r["batch"] for r in group} != {"added","original"} or len(group) != 2
                or any(r["invalid"] for r in group)):
            continue
        valid.append((-sum(r["available"] for r in group)/sum(r["steps"] for r in group), n))
    return min(valid)[1] if valid else None


def setup():
    if not __debug__:
        raise RuntimeError("Assertions must be enabled")
    evaluate.selection()
    selected = d.read(author.HERE/"selection.json")
    names = {g:coverage(g,selected["summary"]) for g in author.BASE}
    templates = {g:author.package(n) for g,n in names.items() if n}
    cases = d.panel()
    parent = d.read(online.HERE / "preflight_joint.json")
    assert online.seal(cases) == parent["protocol"]
    files = [HERE/p for p in ("play.py","run.py","PLAN.md")]
    files += [author.HERE / n for n in ("author.py","selection.json","evaluate.py")]
    files += list((d.ROOT/"src/socialrsi/agents/socialexec_compare").glob("*.py"))
    protocol = dict(names=names, workspaces={g:t.sha256 for g,t in templates.items()},
                    parent=d.canonical(parent), files={str(p.relative_to(d.ROOT).as_posix()):d.sha256_file(p)
                                                       for p in sorted(files)},
                    cost_limit=str(d.CAP), reserve=str(d.MAX_CALL), concurrency=d.CONCURRENCY,
                    model=d.MODEL, effort="low", max_tokens=d.MAX_TOKENS)
    # Interleave display and control, balancing which arm is submitted first across pairs.
    jobs = [(c,arm) for c in cases if c.game in templates
            for arm in (ARMS if c.index%2 else reversed(ARMS))]
    assert jobs and len(jobs) == len({key(*j) for j in jobs})
    return jobs, templates, protocol, parent


def preflight(jobs, templates, protocol, parent):
    starts = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        def check(job):
            case, arm = job
            return play(case,templates[case.game],arm,None)

        for (case,arm),start in zip(jobs, pool.map(check,jobs), strict=True):
            expected = parent["starts"][online.key(case)]
            assert (start["view"],start["prior"]) == (expected["view"],expected["report"])
            starts[key(case,arm)] = start
            print(key(case,arm), "OK", flush=True)
    for case,arm in jobs:
        left,right = [starts[key(case,a)] for a in ARMS]
        assert all(left[k] == right[k] for k in ("view","report","prior"))
        assert left["prompt"] != right["prompt"]
    d.frozen(HERE/"preflight.json", dict(protocol=protocol,starts=starts))


def target(case, arm):
    return RUN / "finished" / (key(case,arm)+".json")


def live(jobs, templates, protocol):
    seal = d.read(HERE / "preflight.json")
    assert protocol == seal["protocol"] and set(seal["starts"]) == {key(*j) for j in jobs}
    assert d.CAP == 3 and d.CONCURRENCY == 16 and d.MAX_TOKENS == 32768
    profile = author.profile()
    sem = BoundedSemaphore(2)
    with run_lock(RUN):
        d.frozen(RUN / "manifest.json",seal)
        meter = Meter(RUN)
        if meter.bad or meter.pending:
            raise RuntimeError("Unconfirmed charge before P73 launch")

        def worker(c, arm):
            job = key(c,arm)
            template = templates[c.game]
            if target(c,arm).is_file():
                row = d.read(target(c,arm))
                assert row["key"] == job and row["pair"] == c.pair and row["workspace"] == template.sha256
                return
            with meter.scope(record_key=job,attempt=1,evaluated_model=d.MODEL):
                try:
                    result = play(c,template,arm,sem,profile,seal["starts"][job])
                    d.frozen(target(c,arm),result)
                finally:
                    meter.abandon(ACTIVE_REQUEST.get())

        def report(state, active):
            summary = dict(state=state,updated_at=time.time(),usage=meter.snapshot(),
                           completed=sum(target(*j).is_file() for j in jobs),total=len(jobs),
                           limit=str(d.CAP),available=str(meter.free()),booked=str(meter.spent),
                           active={k:len(list((RUN/"turns"/k).glob("*.json"))) for k in active})
            d.save_snapshot(RUN / "progress.json",summary)
            print(state,summary["completed"],summary["usage"]["requests"], round(meter.spent,6),
                  {k:v for k,v in summary["active"].items() if v},flush=True)

        with ThreadPoolExecutor(max_workers=d.CONCURRENCY) as pool:
            tasks = {pool.submit(worker,*j):key(*j) for j in jobs}
            pending = set(tasks)
            while pending:
                report("running",sorted(tasks[t] for t in pending))
                _,pending = wait(pending,timeout=30)
            errors = [t.exception() for t in tasks if t.exception()]
            if errors or meter.bad or meter.write_failed or meter.pending:
                report("stopped",[])
                if errors:
                    raise errors[0]
                raise RuntimeError("Verify charges")
        report("completed",[])


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("preflight","live"),default="preflight",nargs="?")
    args = parser.parse_args()
    jobs, templates, protocol, parent = setup()
    if args.action == "preflight":
        preflight(jobs,templates,protocol,parent)
    else:
        live(jobs,templates,protocol)
