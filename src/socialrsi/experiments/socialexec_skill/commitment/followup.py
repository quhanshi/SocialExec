"""Optional follow-up. Reuse the first study's sealed prompts before any new evidence."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from decimal import Decimal
import json
from pathlib import Path
import threading
import time

from socialrsi.experiments.hanabi_gap import design, hle
from socialrsi.experiments.socialexec_loop import gateway, ledger, plan
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha

from . import comparison, policy, rescue, study


def panel(stage, source):
    # Finish every available no-token block before spending on optional early-warning cases.
    items = study.panel(stage)
    if stage == "native":
        return items
    available = {r[0] for r in source.execute("SELECT scenario FROM done")}
    return sorted([(k, v) for k, v in items if k in available], key=lambda x: x[1].budget != "tight")


def paired_case(stage, key, item, first, ask, cached, engine, template, alternate=False):
    exposed = set()

    def request(owner, turn, trial, messages):
        arm, origin, *suffix = owner.split("/")
        require(origin == key, "unexpected opening")
        changed = arm == policy.TREATMENT and comparison.prepare(messages)
        if stage == "gap":
            if not changed:
                return cached(owner, turn, trial, messages)
            require(len(suffix) == 1, "comparison unexpectedly touched the shared prefix")
        if changed:
            exposed.add((owner, turn))
        if arm == policy.TREATMENT:
            owner = comparison.NAME + owner[len(arm):]
        return ask(owner, turn, trial, messages)

    if stage == "gap":
        reg = rescue.register(key, design.start(engine, item), request)
        result = rescue.exercise(engine, item, template, policy.TREATMENT, reg, request)
        for field in ("judgment", "plan", "middle"):
            require(result["raw"][field] == first["raw"][field], "different paired history")
        require(result["audit"]["prefix"] == first["audit"]["prefix"], "different workspace")
        for side, branch in first["raw"]["branches"].items():
            require(result["raw"]["branches"][side]["observation_sha256"] == branch["observation_sha256"],
                    "different observation")
        result["raw"]["method"] = result["scored"]["method"] = comparison.NAME
        pair = {}
    else:
        order = study.ARMS[::-1] if alternate else study.ARMS
        pair = study.exercise(stage, item, order, request, None, None)
        result = pair.pop(policy.TREATMENT)
    result["comparisons"] = len(exposed)
    return {**pair, comparison.NAME: result}


def manifest(stage, items, source):
    old = source.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0]
    require(old == dump(study.manifest("gap", study.panel("gap"))), "unexpected source")
    require(not source.execute("SELECT 1 FROM req WHERE state='held'").fetchone(), "unsettled source")
    paid = source.execute("SELECT SUM(reserved) FROM req").fetchone()[0]
    held = max(paid, gateway.nano(max(0, Decimal(ledger.status(source)["drop"] or 0))))
    require(held <= study.CAP, "source over budget")
    spec = study.manifest(stage, items)
    spec.update(protocol="hanabi_compare_01", source=sha(old), arms=[comparison.NAME] if stage == "gap"
                else [policy.CONTROL, comparison.NAME], cap=study.CAP-held if stage == "gap" else study.CAP)
    for path in (Path(comparison.__file__), Path(__file__)):
        spec["code"][path.name] = sha(path.read_bytes())
    return spec


def work(stage, db, source, items, workers, meter=None):
    saved = dict(db.execute("SELECT scenario,payload FROM done"))
    todo = [(i, k, v) for i, (k, v) in enumerate(items) if (k not in saved if meter else k in saved)]
    lock = meter.lock if meter else threading.RLock()
    template = study.games()[0] if stage == "gap" else None

    def cached(*args):
        with lock:
            return ledger.offline(source)(*args)

    def request(*args):
        if meter:
            return meter.ask(*args)
        with lock:
            return ledger.offline(db)(*args)

    def one(spec):
        i, k, item = spec
        if meter and meter.stop:
            return
        try:
            original = None
            if stage == "gap":
                with lock:
                    row = source.execute("SELECT payload FROM done WHERE scenario=?", (k,)).fetchone()
                    require(row, "missing original condition")
                    original = json.loads(row[0])[policy.TREATMENT]
            result = paired_case(stage, k, item, original, request, cached, engine, template, (i+i//2)%2)
            if meter:
                with lock:
                    db.execute("INSERT INTO done VALUES(?,?,?,?)", (k, stage, time.time(), dump(result)))
                    ledger.log(case=k, phase="saved", **ledger.status(db))
            else:
                require(dump(result) == saved[k], "replay mismatch "+k)
        except Exception as exc:
            if meter:
                with lock:
                    meter.stop = meter.stop or type(exc).__name__+" "+k
                    meter.lock.notify_all()
            raise

    with (hle.HLE(study.CACHE) if stage == "gap" else nullcontext()) as h:
        engine = study.SharedEngine(h) if h else None
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(one, todo))
    if meter and meter.stop:
        raise ledger.Halt(meter.stop)
    if not meter:
        ledger.log(verified=len(todo), stage=stage, new_requests=0)


def run(stage, action, until=None, workers=8):
    root = study.ROOT
    target = root/(stage+"_comparison")
    require(1 <= workers <= 16 and stage in ("gap", "native"), "invalid comparison request")
    if action == "status":
        with closing(ledger.open_db(target, True)) as db:
            ledger.log(**ledger.status(db))
        return
    plan.check_images(benchmarks=("hanabi",))
    with ledger.exclusive(root), closing(ledger.open_db(root/"gap", True)) as source:
        items = panel(stage, source)
        spec = manifest(stage, items, source)
        if action == "replay":
            with closing(ledger.open_db(target, True)) as db:
                require(db.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0] == dump(spec),
                        "comparison design changed")
                work(stage, db, source, items, workers)
            return
        require(action == "live" and until is not None and 1 <= until <= len(items)
                and not (target/"PAUSE").exists() and not (target/"CLOSED").exists(), "invalid prefix or paused")
        require(source.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0] ==
                dump(ledger.binding(gateway.safe_account())), "different account")
        if stage == "native":
            require(not (root/"native"/"loop.sqlite3").exists(), "native budget already in use")
            with closing(ledger.open_db(root/"gap_comparison", True)) as prior:
                require(prior.execute("SELECT 1 FROM done").fetchone(), "verify comparison first")
                require(ledger.status(prior)["protected"] <= manifest("gap", panel("gap", source), source)["cap"]
                        / gateway.UNIT, "combined gap cap reached")
        # Freeze the source before spending only the residual. One native route can use its separate USD 5.
        (root/stage).mkdir(exist_ok=True)
        (root/stage/"CLOSED").touch()
        with closing(study.init_db(target)) as db:
            meter = ledger.Meter(target, db, spec, cap=spec["cap"])
            try:
                work(stage, db, source, items[:until], workers, meter)
            finally:
                meter.client.close()
                try:
                    meter.refresh()
                except Exception:
                    ledger.log(phase="account check pending")
                ledger.log(phase="end", stage=stage, guard=meter.stop, **ledger.status(db))
