"""Run the pre-change H as a secondary native control on the same completed openings."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import threading
import time

from socialrsi.experiments.socialexec_loop import gateway, ledger, plan
from socialrsi.experiments.socialexec_loop.plan import require, dump, sha
from socialrsi.experiments.socialexec_skill.commitment import study, followup
from socialrsi.experiments.socialexec_skill.history import runtime
from socialrsi.experiments.socialexec_study import qwen4_full

TARGET = study.ROOT/"native_reference"


def setup():
    items = study.panel("native")
    with closing(ledger.open_db(study.ROOT/"gap", True)) as source, closing(
            ledger.open_db(study.ROOT/"native_comparison", True)) as cur:
        expected = followup.manifest("native", items, source)
        require(cur.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0] == dump(expected),
                "different native experiment")
        require({r[0] for r in cur.execute("SELECT scenario FROM done")} == {k for k, _ in items},
                "complete current comparison first")
        status = ledger.status(cur)
        require(not status["states"].get("held"), "live requests")
        reserved = cur.execute("SELECT sum(reserved) FROM req").fetchone()[0]
        prior = max(reserved, gateway.nano(status["drop"]) if float(status["drop"] or 0) > 0 else 0)
        account = cur.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0]
    jobs = {j.scenario: j for shard in "AB" for j in qwen4_full.panel(shard, plan.MODEL, "low")
            if j.data.benchmark == "hanabi" and j.arm == qwen4_full.MAIN}
    for k, original in items:
        require(all(jobs[k].spec[field] == original.spec[field] for field in
                    ("opening", "seat", "partner", "pair_key", "program_sha256")), "different native pairing")
    spec = dict(protocol="unmodified_history_control", source=sha(dump(expected)),
                code=sha(Path(__file__).read_bytes()), cap=study.CAP-prior)
    return [(k, jobs[k]) for k, _ in items], spec, account


def game(job, ask):
    # Pass the original history messages and responses straight through.
    def answer(k, t, trial, messages, eligible):
        require(k == job.scenario, "wrong opening")
        return ask("H/"+k, t, trial, messages)
    try:
        record = runtime.episode(job, answer)
    except runtime.NoDecision as exc:
        record = dict(score=None, failure="no_decision", turn=exc.turn, attempts=exc.attempts)
    return {"H": record}


def run(action="replay", workers=10):
    require(action in ("live", "replay") and 1 <= workers <= 16, "invalid argument")
    plan.check_images(benchmarks=("hanabi",))
    live = action == "live"
    with ledger.exclusive(study.ROOT):
        jobs, spec, account = setup()
        if live:
            require(spec["cap"] >= gateway.RESERVE and not (TARGET/"CLOSED").exists(), "closed or out of budget")
            require(dump(ledger.binding(gateway.safe_account())) == account, "account mismatch")
            (study.ROOT/"native_comparison"/"CLOSED").touch()
        with closing(study.init_db(TARGET) if live else ledger.open_db(TARGET, True)) as db:
            if not live:
                require(db.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0] == dump(spec), "design drift")
            meter = ledger.Meter(TARGET, db, spec, cap=spec["cap"]) if live else None
            saved = dict(db.execute("SELECT scenario,payload FROM done"))
            lock = meter.lock if meter else threading.RLock()

            def ask(*args):
                if live:
                    return meter.ask(*args)
                with lock:
                    return ledger.offline(db)(*args)

            def one(arg):
                k, job = arg
                if (live and k in saved) or (live and meter.stop):
                    return
                try:
                    result = dump(game(job, ask))
                    if live:
                        with lock:
                            db.execute("INSERT INTO done VALUES(?,?,?,?)", (k, "native", time.time(), result))
                            ledger.log(case=k, phase="saved", **ledger.status(db))
                    else:
                        require(result == saved[k], "original H replay mismatch "+k)
                except Exception as exc:
                    if live:
                        with lock:
                            meter.stop = meter.stop or type(exc).__name__+" "+k
                            meter.lock.notify_all()
                    raise

            try:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    list(pool.map(one, jobs))
                if not live:
                    ledger.log(verified=len(jobs), stage="original_H", new_requests=0)
            finally:
                if live:
                    meter.client.close()
                    try:
                        meter.refresh()
                    finally:
                        ledger.log(phase="end", guard=meter.stop, **ledger.status(db))


if __name__ == "__main__":
    run()
