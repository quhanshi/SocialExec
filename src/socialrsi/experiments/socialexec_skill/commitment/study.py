"""Two fixed local development stages, using the existing metered GalaxyWave route."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing, nullcontext
from pathlib import Path
import threading
import time

from socialrsi.experiments.hanabi_gap import design, hle, protocol, scoring
from socialrsi.experiments.socialexec_loop import gateway, ledger, plan
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from socialrsi.experiments.socialexec_skill.history import runtime
from socialrsi.experiments.socialexec_study import qwen4_full
from socialrsi.experiments.socialexec_study.design import code_hash

from . import policy, rescue

ROOT = Path("runs/hanabi_gap_v2/commitment_20261226_v2")
CACHE = Path(".cache/plan-hle")
CAP = 5 * gateway.UNIT  # Two sequential ledgers, USD 10 maximum combined.
METHOD = "hanabi_commitment_dev_02"
ARMS = policy.ARMS


def positions():
    # Cross both initial preferences on all 16 decks. Rotate wait limits over decks and preferences.
    # Tight is primary. The second tight replicate and the other open cells are optional extensions.
    for budget, flip in (("tight", 0), ("open", 0), ("tight", 1), ("open", 1)):
        for block in range(16):
            for i, side in enumerate(design.SIDES):
                yield design.case(block, side, budget, 1 if (block+i+flip) % 2 == 0 else 3)


def games():
    # Use only the native opening definitions and frozen Program seats. No AMD client or results.
    items = [job for shard in "AB" for job in qwen4_full.panel(shard, plan.MODEL, "low")
             if job.data.benchmark == "hanabi" and job.arm == "Program"]
    return sorted(items, key=lambda job: job.scenario)


def manifest(stage, items):
    home = Path(__file__).parent
    modules = [Path(module.__file__) for module in (policy, rescue, design, hle, protocol, scoring)]
    modules += [home/"study.py", Path(design.__file__).with_name("replay.cpp.inc")]
    return dict(protocol=METHOD, stage=stage, route=gateway.URL, model=plan.MODEL, effort="low",
                cap=CAP, arms=list(ARMS), workspace=qwen4_full.history_hash(), native=code_hash("screen"),
                code={p.name: sha(p.read_bytes()) for p in modules},
                order=[k for k, _ in items],
                panel=[sha(dump(vars(v) if stage == "gap" else v.spec)) for k, v in items])


def panel(stage):
    if stage == "gap":
        return [(c.key, c) for c in positions()]
    require(stage == "native", "unexpected stage")
    return [(j.scenario, j) for j in games()]


class SharedEngine:
    def __init__(self, engine):
        self.engine, self.lock = engine, threading.Lock()

    def view(self, *args):
        with self.lock:
            return self.engine.view(*args)


def exercise(stage, item, order, ask, engine, template):
    if stage == "gap":
        initial = design.start(engine, item)
        registration = rescue.register(item.key, initial, ask)
        return {a: rescue.exercise(engine, item, template, a, registration, ask) for a in order}
    answers = {}
    for arm in order:
        answers[arm] = policy.native(item, arm, ask)
    # Always use the same frozen recommendation. No calls, no edits, no scorer hints.
    program = runtime.episode(item, lambda *_: '{"move":"run","auto":true}')
    require(all(t["program"] and not t["changed"] and t["move"] == t["base"]["move"]
                for t in program["turns"]), "baseline deviated from frozen program")
    return dict(**answers, Program=program)


def work(db, stage, items, workers, meter=None):
    saved = dict(db.execute("SELECT scenario,payload FROM done"))
    todo = [(i, k, v) for i, (k, v) in enumerate(items) if (k not in saved if meter else k in saved)]
    lock = meter.lock if meter else threading.RLock()
    template = games()[0] if stage == "gap" else None
    engine = None

    def one(i, key, item):
        order = ARMS if (i + i//2) % 2 == 0 else ARMS[::-1]
        def request(owner, turn, trial, messages):
            require(owner.split("/")[1] == key, "prompt assigned to wrong opening")
            if meter:
                return meter.ask(owner, turn, trial, messages)
            with lock:
                return ledger.offline(db)(owner, turn, trial, messages)
        try:
            if meter and meter.stop:
                return
            result = exercise(stage, item, order, request, engine, template)
            if meter:
                with lock:
                    db.execute("INSERT INTO done VALUES(?,?,?,?)", (key, stage, time.time(), dump(result)))
                    ledger.log(case=key, phase="saved", **ledger.status(db))
            else:
                require(dump(result) == saved[key], "replay mismatch " + key)
        except ledger.Halt:
            raise
        except Exception as exc:
            if meter:
                with lock:
                    meter.stop = "infrastructure " + type(exc).__name__ + " at " + key
                    meter.lock.notify_all()
            raise

    with (hle.HLE(CACHE) if stage == "gap" else nullcontext()) as h:
        engine = SharedEngine(h) if h else None
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(one, *args) for args in todo]
            errors = [f.exception() for f in as_completed(futures) if f.exception()]
        for error in errors:
            if not isinstance(error, ledger.Halt):
                raise error
        if errors or (meter and meter.stop):
            raise ledger.Halt(meter.stop or "interrupted")
    if not meter:
        ledger.log(verified=len(todo), stage=stage, new_requests=0)


def run(stage, action, until=None, workers=8, root=ROOT):
    target = root / stage
    require(1 <= workers <= 16, "choose 1..16 workers")
    if action == "status":
        with closing(ledger.open_db(target, True)) as db:
            ledger.log(**ledger.status(db))
        return
    items = panel(stage)
    spec = manifest(stage, items)
    limit = until if until is not None else (48 if stage == "gap" else 24)
    require(1 <= limit <= len(items), "invalid prefix")
    plan.check_images(benchmarks=("hanabi",))
    with ledger.exclusive(root), closing(ledger.open_db(target, True) if action == "replay"
                                        else init_db(target)) as db:
        if action == "replay":
            pin = db.execute("SELECT v FROM pin WHERE k='design'").fetchone()
            require(pin and pin[0] == dump(spec), "replay protocol mismatch")
            work(db, stage, items, workers)
            return
        require(action == "live" and not (target/"CLOSED").exists() and not (target/"PAUSE").exists(),
                "invalid action or paused/closed ledger")
        if stage == "native":
            with closing(ledger.open_db(root/"gap", True)) as old:
                require(old.execute("SELECT COUNT(*) FROM done").fetchone()[0] > 0, "verify gap first")
                require(ledger.status(old)["protected"] <= CAP / gateway.UNIT, "gap budget exceeded")
                require(old.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0] ==
                        dump(ledger.binding(gateway.safe_account())), "different account")
        meter = ledger.Meter(target, db, spec, cap=CAP)
        try:
            work(db, stage, items[:limit], workers, meter)
        finally:
            meter.client.close()
            try:
                meter.refresh()
            except Exception:
                ledger.log(phase="account check pending")
            ledger.log(phase="end", stage=stage, guard=meter.stop, **ledger.status(db))


def init_db(target):
    target.mkdir(parents=True, exist_ok=True)
    return ledger.open_db(target)
