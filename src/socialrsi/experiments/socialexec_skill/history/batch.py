"""V hides in-sample results, H sees them. Exact shared replies until the first nonempty replay."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from decimal import Decimal
import json
import time

from socialrsi.experiments.socialexec_loop import gateway, ledger, plan
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from socialrsi.experiments.socialexec_skill import study
from socialrsi.experiments.socialexec_skill.checked import batch as parent
from . import runtime

NAME = "workspace_policy_replay_screen_01"
MAX_USD = 3


def budget(value):
    cap = parent.budget(value)
    if cap > MAX_USD * gateway.UNIT:
        raise ValueError("shared budget exceeds 3 USD")
    return cap


def panel(n=12, task="all"):
    require(task in ("all", *plan.PANEL), "unknown development task")
    i = 0
    for _, job in parent.panel(n):
        if task in ("all", job.data.benchmark):
            yield ("VH" if i % 2 == 0 else "HV"), job
            i += 1


def manifest(n, task, cap):
    require(type(cap) is int and ledger.RESERVE <= cap <= MAX_USD * gateway.UNIT, "invalid shared cap")
    pairs = list(panel(n, task))
    files = {p.relative_to(runtime.HERE).as_posix(): sha(p.read_bytes()) for p in runtime.HERE.rglob("*.py")
             if not p.name.startswith("test_")}
    files["SKILL.md"] = sha(runtime.GUIDE)
    starts = {j.scenario: sha(dump({k: sha(v) for k,v in runtime.checkout(j.data).items()})) for _,j in pairs}
    return dict(protocol=NAME, parent_sha256=sha(dump(parent.manifest(n, False, cap))),
                code=files, workspaces=starts, n=n, task=task, cap=cap, model=plan.MODEL,
                workers=plan.WORKERS, order=[a+j.scenario for arms,j in pairs for a in arms])


def design(db):
    spec = json.loads(db.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0])
    require(spec["protocol"] == NAME and spec == manifest(spec["n"], spec["task"], spec["cap"]),
            "wrong study or implementation drift")
    return spec


def exercise(arm, leader, job, request, progress=lambda *_: None):
    """The two paths split *before* the authorization reply, never on observed benefit."""
    require(arm in ("V", "H") and leader in ("V", "H") and job.spec["split"] == "screen", "unexpected path")
    wire, fork = [], None

    def ask(s, t, trial, msgs, eligible):
        nonlocal fork
        require(s == job.scenario, "opening mismatch")
        visible = "replay" in json.loads(msgs[1]["content"])
        require(visible == (arm == "H" and eligible), "wrong exposure")
        if eligible and fork is None:
            fork = [t, trial]
        # Only a byte-identical prompt, same trial and seat, from this pair can hit the shared cache.
        owner = (arm if fork else leader) + s
        progress(t, "asking_" + str(trial))
        wire.append(dict(owner=owner, turn=t, trial=trial, wire_sha256=sha(gateway.wire(msgs, trial)),
                         saw_replay=visible))
        return request(owner, t, trial, msgs)

    row = dict(arm=arm, scenario=job.scenario, game=job.data.benchmark, pair=job.data.pair_key,
               opening=job.data.opening_sha256, wire=wire)
    try:
        data = runtime.episode(job, ask, arm == "H", lambda t, result: progress(t, "acting"))
    except runtime.NoDecision as exc:
        return dict(**row, fork=fork, failed="no_decision_in_three_replies",
                    failed_turn=exc.turn, failed_attempts=exc.attempts)
    require(len(wire) == sum(len(t["attempts"]) for t in data["turns"]), "unbound response")
    return dict(**row, fork=fork, payload=data)


def check_pair(left, right):
    require(left["arm"] != right["arm"] and all(left[k] == right[k] for k in
            ("scenario", "game", "pair", "opening", "fork")), "different pair or treatment point")
    if left["fork"] is None:
        require({**left, "arm": right["arm"]} == right, "unexposed paths must agree")
        return
    t, i = left["fork"]
    def before(row):
        return [w for w in row["wire"] if (w["turn"], w["trial"]) < (t, i)]
    require(before(left) == before(right), "unshared prefix")
    def attempts(row):
        return row["failed_attempts"] if row.get("failed_turn") == t else row["payload"]["turns"][t-1]["attempts"]
    if all("payload" in r or r.get("failed_turn") == t for r in (left, right)):
        require(attempts(left)[:i] == attempts(right)[:i], "different draft at fork")


def summary(db):
    s = study.summary(db)
    s["forked_paths"] = sum(json.loads(r[0])["fork"] is not None for r in db.execute("SELECT payload FROM done"))
    return s


def execute(db, meter, todo, *, play=None):
    """Run the lead path first. A follower can reuse only the lead's exact logged requests."""
    if play is None:
        play = exercise
    def one(arms, job):
        s, name = job.scenario, job.data.benchmark
        prior = None
        for a in arms:
            key = a+s

            def progress(t, status):
                with meter.lock:
                    db.execute("INSERT OR REPLACE INTO progress VALUES(?,?,?,?,?,?)",
                               (key, name, time.time(), t, status, a))

            def request(owner, t, trial, msgs):
                if owner == key:
                    return meter.ask(owner, t, trial, msgs)
                with meter.lock:
                    require(owner == arms[0]+s and prior is not None, "no shared lead")
                    return ledger.offline(db)(owner, t, trial, msgs)

            try:
                with meter.lock:
                    cached = db.execute("SELECT payload FROM done WHERE scenario=?", (key,)).fetchone()
                    if cached:
                        prior = json.loads(cached[0])
                        continue
                    if meter.stop:
                        raise ledger.Halt(meter.stop)
                    progress(0, "opening")
                row = play(a, arms[0], job, request, progress)
                if prior is not None:
                    check_pair(prior, row)
                with meter.lock:
                    db.execute("INSERT INTO done VALUES(?,?,?,?)", (key, name, time.time(), dump(row)))
                    progress(len(row.get("payload", {}).get("turns", [])), "done")
                    ledger.log(phase="saved", case=key, result=row.get("failed", "ok"), fork=row["fork"])
                prior = row
            except ledger.Halt:
                progress(0, "paused")
                raise
            except Exception as exc:
                with meter.lock:
                    progress(0, "error")
                    meter.stop = "infrastructure " + type(exc).__name__ + " at " + key
                    meter.lock.notify_all()
                raise

    with ThreadPoolExecutor(max_workers=plan.WORKERS) as pool:
        futures = [pool.submit(one, *item) for item in todo]
        errors = [f.exception() for f in as_completed(futures) if f.exception()]
    if errors or meter.stop:
        raise ledger.Halt(meter.stop or "incomplete") from None


def run(root, n, task, cap):
    def unlocked():
        require(not (root/"CLOSED").exists() and not (root/"PAUSE").exists(), "closed or paused")
    unlocked()
    spec = manifest(n, task, cap)
    plan.check_images()
    with ledger.exclusive(root), closing(ledger.open_db(root)) as db:
        unlocked()
        ledger.pin(db, "design", spec)
        ledger.pin(db, "limits", [cap, ledger.RESERVE, "1.25"])
        done = {r[0] for r in db.execute("SELECT scenario FROM done")}
        require(done <= set(spec["order"]), "foreign rows")
        todo = [(arms,j) for arms,j in panel(n, task) if any(a+j.scenario not in done for a in arms)]
        if not todo:
            ledger.log(phase="complete", **summary(db))
            return
        # One process, one account and one global guard across pairs, retries and restarts.
        prior, ledger.CAP = ledger.CAP, cap
        try:
            meter = ledger.Meter(root, db, spec)
            try:
                execute(db, meter, todo)
            finally:
                meter.client.close()
                try:
                    meter.refresh()
                except Exception:
                    ledger.log(phase="balance_pending")
                ledger.log(phase="end", guard=meter.stop, **summary(db))
        finally:
            ledger.CAP = prior


def replay(root):
    plan.check_images()
    with ledger.exclusive(root), closing(ledger.open_db(root, True)) as db:
        spec = design(db)
        rows = dict(db.execute("SELECT scenario,payload FROM done"))
        require(rows and set(rows) <= set(spec["order"]), "no rows or foreign row")

        def verify(item):
            arms, job = item
            path = []
            with closing(ledger.open_db(root, True)) as local:
                for arm in arms:
                    key = arm + job.scenario
                    if key not in rows:
                        continue
                    row = exercise(arm, arms[0], job, ledger.offline(local))
                    require(dump(row) == rows[key], "non-identical replay " + key)
                    sigs = [r[0] for r in local.execute(
                        "SELECT sig FROM req WHERE scenario=? AND state='ok' ORDER BY id", (key,))]
                    require(sigs == [w["wire_sha256"] for w in row["wire"] if w["owner"] == key],
                            "stray response " + key)
                    path.append(row)
            if len(path) == 2:
                check_pair(*path)
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(verify, panel(spec["n"], spec["task"])))
        proof = dict(rows={k:sha(v) for k,v in rows.items()}, design=sha(dump(spec)), model_calls=0)
        if not (root / "CLOSED").exists():
            (root/"verified.json").write_text(dump(proof), encoding="utf8")
        ledger.log(phase="verified", rows=len(rows), model_calls=0)


def proof_for(root, db):
    spec = design(db)
    proof = json.loads((root / "verified.json").read_bytes())
    rows = {k: sha(v) for k,v in db.execute("SELECT scenario,payload FROM done")}
    require(proof == dict(rows=rows, design=sha(dump(spec)), model_calls=0)
            and set(rows) == set(spec["order"]), "need a complete offline-verified panel")
    return spec


def seal(root):
    with ledger.exclusive(root), closing(ledger.open_db(root, True)) as db:
        spec = proof_for(root, db)
        s = summary(db)
        limit = Decimal(spec["cap"]) / gateway.UNIT
        require(set(s["states"]) <= {"ok", "limit", "denied"} and s["peak"] <= spec["workers"]
                and Decimal(str(s["peak_guard"])) <= limit and Decimal(str(s["protected"])) <= limit,
                "unresolved requests or exceeded cap")
        require(s["drop"] is not None and 0 <= Decimal(s["drop"]) <= limit, "check wallet bounds")
        with (root / "CLOSED").open("x", encoding="utf8") as f:
            f.write(dump(s))
        ledger.log(phase="closed", **s)
