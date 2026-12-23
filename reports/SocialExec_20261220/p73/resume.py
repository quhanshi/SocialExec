"""Continue P73 with a single correction to the pre-request assertion. No policy or input changes."""
from __future__ import annotations

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor, wait
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from threading import BoundedSemaphore
import time

from reports.SocialExec_20261220.p67.meter import Meter
from reports.SocialExec_20261220.p69.analyze import ledger
from reports.SocialExec_20261220.p70 import design as d
from reports.SocialExec_20261220.p72 import author
from socialrsi.runtime.accounting import ACTIVE_REQUEST
from socialrsi.runtime.storage import run_lock
from .play import HERE, RUN, key, play
from .run import setup, target

SOURCE = "reports/SocialExec_20261220/p73/play.py"


def correction(seal):
    """Reconstruct the exact first version using one reverse edit and check its original digest."""
    before = seal["protocol"]["files"]
    path = d.ROOT / SOURCE
    original = b"event = actor.workspace.audit[0]"
    fixed = b"event = actor.workspace.audit[-1]"
    data = path.read_bytes()
    assert data.count(fixed) == 1 and original not in data
    assert sha256(data.replace(fixed,original)).hexdigest() == before[SOURCE]
    assert all(d.sha256_file(d.ROOT/p) == h for p,h in before.items() if p!=SOURCE)
    protocol = deepcopy(seal["protocol"])
    protocol["files"][SOURCE] = d.sha256_file(path)
    return dict(initial=d.canonical(seal), protocol=protocol, runner=d.sha256_file(Path(__file__)),
                old_check=original.decode(), new_check=fixed.decode())


def current():
    seal = d.read(HERE/"preflight.json")
    assert seal == d.read(RUN/"manifest.json")
    jobs,templates,protocol,_ = setup()
    fix = correction(seal)
    assert fix["protocol"] == protocol and set(seal["starts"]) == {key(*job) for job in jobs}
    return jobs,templates,fix,seal


def preflight():
    jobs,templates,fix,seal = current()
    with ThreadPoolExecutor(max_workers=1) as pool:
        def check(job):
            c,arm = job
            return play(c,templates[c.game],arm,None)
        for job, start in zip(jobs,pool.map(check,jobs),strict=True):
            assert start == seal["starts"][key(*job)]
            print(key(*job),"identical",flush=True)
    d.frozen(HERE/"correction.json",fix)


def resume():
    jobs,templates,fix,seal = current()
    assert d.read(HERE/"correction.json") == fix
    with run_lock(RUN):
        state = d.read(RUN/"progress.json")
        if state["state"] == "completed":
            return
        if state["state"] != "stopped":
            raise RuntimeError("Wait for the original run or check its last interruption")
        pending = [(c,a) for c,a in jobs if not target(c,a).exists()]
        if not pending:
            raise RuntimeError("No missing seats")
        usage, _ = ledger(RUN)
        assert not usage["unsettled"] and not usage["unpriced"]
        batch = RUN/"continuations"
        path = batch / f"{len(list(batch.glob('*.json')))+1:03d}.json"
        plan = dict(correction=d.canonical(fix), prior=usage, jobs=[key(*j) for j in pending],
                    finished={key(*j):d.sha256_file(target(*j)) for j in jobs if j not in pending},
                    calls={key(*j):len(list((RUN/"memo"/key(*j)).glob("*.json"))) for j in pending})
        d.frozen(path,plan)
        meter = Meter(RUN)
        assert not meter.bad and not meter.pending and str(meter.spent) == usage["booked"]
        profile = author.profile()
        sem = BoundedSemaphore(2)

        def worker(c,arm):
            name = key(c,arm)
            with meter.scope(record_key=name,attempt=int(path.stem)+1,evaluated_model=d.MODEL):
                try:
                    result = play(c,templates[c.game],arm,sem,profile,seal["starts"][name])
                    d.frozen(target(c,arm), result)
                finally:
                    meter.abandon(ACTIVE_REQUEST.get())

        def update(status,active):
            data = dict(state=status,updated_at=time.time(),usage=meter.snapshot(),
                        completed=sum(target(*j).is_file() for j in jobs),total=len(jobs),
                        limit=str(d.CAP),available=str(meter.free()),booked=str(meter.spent),
                        continuation=path.name,active={n:len(list((RUN/"turns"/n).glob("*.json"))) for n in active})
            d.save_snapshot(RUN/"progress.json",data)
            print(status,data["completed"],data["usage"]["requests"],round(meter.spent,6),data["active"],flush=True)

        with ThreadPoolExecutor(max_workers=d.CONCURRENCY) as pool:
            futures = {pool.submit(worker,*j):key(*j) for j in pending}
            working = set(futures)
            while working:
                update("running",sorted(futures[f] for f in working))
                _, working = wait(working,timeout=30)
            failures = [t.exception() for t in futures if t.exception()]
            if failures or meter.bad or meter.write_failed or meter.pending:
                update("stopped",[])
                if failures:
                    raise failures[0]
                raise RuntimeError("Unsettled charges")
        update("completed",[])


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("preflight","live"),default="preflight",nargs="?")
    args = parser.parse_args()
    (resume if args.action == "live" else preflight)()
