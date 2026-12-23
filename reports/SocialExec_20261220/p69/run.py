"""Preflight or run P69 in condition pairs. The live ledger is independent of P68."""
from __future__ import annotations

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor, as_completed, wait
from decimal import Decimal
import os
import time
from urllib.parse import urlparse

from reports.SocialExec_20261220.p67.meter import Meter
from socialrsi.runtime.accounting import ACTIVE_REQUEST
from socialrsi.runtime.billing import BudgetStop
from socialrsi.runtime.storage import run_lock

from .design import (ARMS, CAP, CONCURRENCY, HERE, MINIMUM, MODEL, RUN, canonical,
                     frozen, panel, protocol, read, references, save_snapshot, suite)
from .play import play


def preflight(cases, spec):
    refs = references(cases)
    checks = {}
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
        for c in cases:
            jobs = {a: pool.submit(play, c, a) for a in ARMS}
            previews = [jobs[a].result() for a in ARMS]
            first, second = previews
            assert first["view"] == second["view"] and first["report"] == second["report"]
            assert first["advice"] == second["advice"] == canonical(refs[c.pair, "p66"]["moves"][0])
            assert first["prompt"] != second["prompt"]
            checks.update({c.key(a): p for a, p in zip(ARMS, previews)})
            print("preview", c.index, c.game, c.task.item_id, c.task.evaluated_seat, "OK", flush=True)
    frozen(HERE / "preflight.json", dict(protocol=spec, starts=checks))


def live(cases, spec):
    seal = read(HERE / "preflight.json")
    if seal["protocol"] != spec or len(seal["starts"]) != len(cases) * 2:
        raise ValueError("P69 preflight inputs changed")
    _, profiles = suite.load_gateway_credentials_checked([c.task for c in cases])
    profile, = profiles
    address = urlparse(profile.base_url)
    assert address.scheme == "https" and address.hostname == "api.galaxywaveai.com"
    assert profile.model == MODEL and CONCURRENCY == 2 and CAP == 3
    with run_lock(RUN):
        frozen(RUN / "frozen_manifest.json", seal)
        meter = Meter(RUN)
        if meter.bad:
            raise RuntimeError("Incomplete or unexpected charges. Reconcile the journal first.")

        def path(c, a):
            return RUN / "finished" / (c.key(a) + ".json")

        def publish(state, case, active, reason=None):
            usage = meter.snapshot()
            turns = {k:len(list((RUN / "turns" / k).glob("*.json"))) for k in active}
            progress = dict(state=state, index=case.index if case else None, updated_at=time.time(),
                            active=turns, stop_reason=reason, completed=sum(path(c,a).is_file()
                                for c in cases for a in ARMS), total=2*len(cases), usage=usage,
                            charged_or_held=str(meter.spent), available=str(meter.free()), limit=str(CAP))
            save_snapshot(RUN / "progress.json", progress)
            if state != "running" or active:
                print(state, progress["completed"], turns, "requests", usage["requests"],
                      "booked", round(meter.spent, 6), reason or "", flush=True)

        def worker(c, arm):
            job = c.key(arm)
            with meter.scope(record_key=job, attempt=1, evaluated_model=MODEL):
                try:
                    row = play(c, arm, profile=profile, preview=seal["starts"][job])
                    frozen(path(c, arm), row)
                finally:
                    meter.abandon(ACTIVE_REQUEST.get())

        with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
            for c in cases:
                missing = []
                for a in ARMS:
                    if not path(c, a).exists():
                        missing.append(a)
                    else:
                        row = read(path(c, a))
                        assert (row["key"], row["pair"], row["workspace"]) == (c.key(a), c.pair, c.template.sha256)
                if not missing:
                    continue
                threshold = Decimal(MINIMUM[c.game])
                if meter.bad or meter.write_failed or meter.free() < threshold or (RUN / ".pause.request").exists():
                    reason = ("accounting" if meter.bad or meter.write_failed else
                              "operator_pause" if (RUN / ".pause.request").exists() else "pair_reserve")
                    publish("stopped", c, [], reason)
                    return
                jobs = {pool.submit(worker, c, a): c.key(a) for a in missing}
                publish("running", c, list(jobs.values()))
                while True:
                    _, pending = wait(jobs, timeout=45)
                    if not pending:
                        break
                    publish("running", c, [jobs[f] for f in pending])
                failures = [(jobs[f], f.exception()) for f in as_completed(jobs) if f.exception()]
                if failures:
                    reason = "cost_limit" if all(isinstance(e, BudgetStop) for _,e in failures) else "error"
                    publish("stopped", c, [], reason)
                    if reason == "error":
                        for key, err in failures:
                            print(key, type(err).__name__, flush=True)
                        raise next(e for _,e in failures if not isinstance(e, BudgetStop))
                    return
                publish("pair_complete", c, [])
        publish("completed", None, [])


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
