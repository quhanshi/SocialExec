"""Preflight and metered live retest on the 15 P69 conditions."""
from __future__ import annotations

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor, as_completed, wait
import os
from threading import BoundedSemaphore
import time
from urllib.parse import urlparse

from reports.SocialExec_20261220.p67.meter import Meter
from socialrsi.runtime.accounting import ACTIVE_REQUEST
from socialrsi.runtime.billing import BudgetStop
from socialrsi.runtime.storage import run_lock

from .design import (ARMS, CAP, CONCURRENCY, DOCKER_SLOTS, HERE, MODEL, RUN, canonical, finished,
                     frozen, key, old, panel, protocol, read, references, save_snapshot, suite)
from .play import play


def preflight(cases, spec):
    previous = read(old.HERE / "preflight.json")["starts"]
    refs, starts = references(cases), {}
    with ThreadPoolExecutor(max_workers=DOCKER_SLOTS) as pool:
        jobs = {pool.submit(play, c, "adaptive"): c for c in cases}
        for job in as_completed(jobs):
            c, preview = jobs[job], job.result()
            parent = previous[c.key("read")]
            assert all(parent[k] == preview[k] for k in ("advice", "view", "report"))
            assert preview["advice"] == canonical(refs[c.pair, "p66"]["moves"][0])
            starts[key(c, "adaptive")] = preview
            print("preview", c.index, c.game, "OK", flush=True)
    frozen(HERE / "preflight.json", dict(protocol=spec, starts=starts))


def branch(row):
    return next((t["turn"] for t in row["turns"] if t["revision"]["shown"]), None)


def checked(case, arm):
    row = read(finished(case, arm))
    assert (row["key"], row["pair"], row["workspace"]) == (key(case, arm), case.pair, case.template.sha256)
    return row


def live(cases, spec):
    seal = read(HERE / "preflight.json")
    if seal["protocol"] != spec or len(seal["starts"]) != len(cases):
        raise ValueError("P70 preflight changed")
    _, profiles = suite.load_gateway_credentials_checked([c.task for c in cases])
    profile, = profiles
    address = urlparse(profile.base_url)
    assert address.scheme == "https" and address.hostname == "api.galaxywaveai.com"
    assert profile.model == MODEL and CONCURRENCY == 16 and CAP == 3
    semaphore = BoundedSemaphore(DOCKER_SLOTS)
    with run_lock(RUN):
        frozen(RUN / "frozen_manifest.json", seal)
        meter = Meter(RUN)
        if meter.bad:
            raise RuntimeError("Reconcile the P70 usage journal before resuming")

        def publish(state, arm, active, reason=None):
            usage = meter.snapshot()
            turns = {k: len(list((RUN / "turns" / k).glob("*.json"))) for k in active}
            completed = {a: sum(finished(c, a).is_file() for c in cases) for a in ARMS}
            progress = dict(state=state, arm=arm, updated_at=time.time(), active=turns,
                            stop_reason=reason, completed=completed, primary_total=len(cases),
                            usage=usage, charged_or_held=str(meter.spent), available=str(meter.free()),
                            limit=str(CAP))
            save_snapshot(RUN / "progress.json", progress)
            print(state, arm, completed, turns, "requests", usage["requests"],
                  "booked", round(meter.spent, 6), reason or "", flush=True)

        def worker(case, arm, fork):
            with meter.scope(record_key=key(case, arm), attempt=1, evaluated_model=MODEL):
                try:
                    row = play(case, arm, semaphore=semaphore, profile=profile, fork=fork,
                               preview=seal["starts"][key(case, "adaptive")])
                    frozen(finished(case, arm), row)
                finally:
                    meter.abandon(ACTIVE_REQUEST.get())

        with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
            for arm in ARMS:
                jobs = {}
                for c in cases:
                    fork = 0 if arm == "adaptive" else branch(checked(c, "adaptive"))
                    if fork is None:
                        continue
                    if finished(c, arm).is_file():
                        assert checked(c, arm)["fork"] == fork
                        continue
                    jobs[pool.submit(worker, c, arm, fork)] = key(c, arm)
                pending = set(jobs)
                while pending:
                    publish("running", arm, sorted(jobs[f] for f in pending))
                    _, pending = wait(pending, timeout=30)
                failures = [(jobs[f], f.exception()) for f in jobs if f.exception()]
                if failures or meter.bad or meter.write_failed:
                    reason = ("accounting" if meter.bad or meter.write_failed else
                              "cost_limit" if all(isinstance(e, BudgetStop) for _, e in failures) else "error")
                    publish("stopped", arm, [], reason)
                    if reason == "error":
                        for name, err in failures:
                            print(name, type(err).__name__, flush=True)
                        raise next(e for _, e in failures if not isinstance(e, BudgetStop))
                    return
            publish("completed", "all", [])


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("preflight", "live"))
    args = parser.parse_args()
    os.environ["SOCIALEXEC_STREAM"] = "0"
    cases = panel()
    spec = protocol(cases)
    if args.action == "preflight":
        preflight(cases, spec)
    else:
        live(cases, spec)


if __name__ == "__main__":
    main()
