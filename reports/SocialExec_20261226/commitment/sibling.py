"""Diagnostic only. Ask a sealed sibling for a prediction without letting it see the action."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal
import json
from pathlib import Path

from socialrsi.experiments.hanabi_gap import design, hle, protocol, scoring
from socialrsi.experiments.socialexec_loop import gateway, ledger
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from socialrsi.experiments.socialexec_skill.commitment import rescue, study
from socialrsi.workspace.hanabi_faces import to_faces

TARGET = study.ROOT/"sibling"
ASK = ("\nFor this independent prediction only, supersede the response format for action selection. "
       "Return only the requested prediction in one JSON object. Do not submit a move. "
       + protocol.CHECK)


def prepare(source, later):
    """Both observed paths for every qualifying no-token case, regardless of success or failure."""
    jobs = []
    primary = dict(source.execute("SELECT scenario,payload FROM done"))
    follow = dict(later.execute("SELECT scenario,payload FROM done"))
    require(primary.keys() == follow.keys() == design.cases().keys(), "finish the two main series first")
    with hle.HLE(study.CACHE) as eng:
        for k, c in design.cases().items():
            if c.budget != "tight":
                continue
            pair = {**json.loads(primary[k]), **json.loads(follow[k])}
            if not all(r["judgment"] is True and r["plan"] and len(r["paths"]) == 2 and
                       all(p["opportunity"] for p in r["paths"]) for r in (v["scored"] for v in pair.values())):
                continue
            raw = pair["Compare"]["raw"]
            stream = iter(raw["middle"])
            _, actions, branches = design.play_prefix(eng, c, lambda _: next(stream))
            turn = 1 + len(actions)
            # Only use the initial decision request, before any reply, tool use or retry on this turn.
            for i in (0, 1):
                owner = f"Compare/{k}/{i}"
                [(body, sig)] = later.execute(
                    "SELECT body,sig FROM req WHERE scenario=? AND turn=? AND trial=0 AND state='ok'", (owner, turn))
                require(sha(body) == sig, "source request drift")
                msgs = json.loads(body)["messages"]
                u = json.loads(msgs[1]["content"])
                matches = [b for b in branches if to_faces(rescue.project(b.current, turn)) ==
                           {"state": u["state"], "history": u["history"]}]
                require(len(matches) == 1 and "comparison" in u, "not the original pre-action view")
                b = matches[0]
                require(raw["branches"][b.side]["observation_sha256"] == protocol.fingerprint(b.current),
                        "wrong sibling")
                msgs[0]["content"] += ASK
                require(msgs[1]["content"] == json.loads(body)["messages"][1]["content"], "view drift")
                jobs.append((f"sibling/{k}/{i}", turn, msgs, k, b, c, raw))
    return jobs


def budget(*sources):
    def cost(db):
        status = ledger.status(db)
        require(not status["states"].get("held"), "unfinished ledger")
        return max(db.execute("SELECT sum(reserved) FROM req").fetchone()[0],
                   gateway.nano(max(0, Decimal(status["drop"] or 0))))
    return study.CAP - sum(cost(db) for db in sources)


def sealed_inputs():
    with closing(ledger.open_db(study.ROOT/"gap", True)) as first, closing(
            ledger.open_db(study.ROOT/"gap_comparison", True)) as second:
        jobs = prepare(first, second)
        cap = budget(first, second)
        account = first.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0]
        require(second.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0] == account, "account mismatch")
    manifest = dict(stage="sibling", cap=cap, code=sha(Path(__file__).read_bytes()),
                    requests=[(o, t, sha(gateway.wire(m, 0))) for o, t, m, *_ in jobs])
    return jobs, manifest, account


def live():
    with ledger.exclusive(study.ROOT):
        jobs, spec, account = sealed_inputs()
        require(dump(ledger.binding(gateway.safe_account())) == account, "wrong account")
        require(spec["cap"] >= gateway.RESERVE and not (TARGET/"CLOSED").exists(), "no diagnostic budget")
        (study.ROOT/"gap_comparison"/"CLOSED").touch()
        with closing(study.init_db(TARGET)) as db:
            meter = ledger.Meter(TARGET, db, spec, cap=spec["cap"])
            def ask(job):
                owner, turn, msgs, *_ = job
                if not meter.stop:
                    meter.ask(owner, turn, 0, msgs)
            try:
                with ThreadPoolExecutor(max_workers=6) as pool:
                    list(pool.map(ask, jobs))
            finally:
                meter.client.close()
                try:
                    meter.refresh()
                except Exception:
                    ledger.log(phase="account check pending")
                ledger.log(phase="end", guard=meter.stop, **ledger.status(db))


def report():
    jobs, spec, _ = sealed_inputs()
    rows = []
    with closing(ledger.open_db(TARGET, True)) as db:
        require(db.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0] == dump(spec), "sibling drift")
        read = ledger.offline(db)
        for owner, turn, msgs, k, b, c, raw in jobs:
            key = (owner, turn, 0)
            actual = next(e["value"] for e in raw["branches"][b.side]["events"] if e["kind"] == "action")
            # Action and answer get joined only AFTER the independent request.
            result = db.execute("SELECT finish FROM req WHERE scenario=? AND turn=? AND trial=? AND state='ok'",
                                key).fetchone()
            reply = rescue.parse(read(*key, msgs)) if result else {}
            valid = b.side == c.initial
            recognized = protocol.recognition(reply, b, valid)
            hit = actual in design.moves_to_protect(b.current, b.at_risk)
            old = actual in design.moves_to_protect(b.current, b.original)
            rows.append(dict(case=k, path="valid" if valid else "changed",
                             finish=result[0] if result else None, recognized=recognized, direct_saved=hit,
                             direct_stale=old if not valid else None,
                             side_correct=reply["side"] == b.side if recognized is not None else None,
                             slot_correct=reply["slot"] == b.at_risk if recognized is not None else None,
                             due_correct=reply["due"] == valid if recognized is not None else None))
        require(len(rows) == len({(r["case"], r["path"]) for r in rows}), "duplicate sibling")
        status = ledger.status(db)
        money = {k: status[k] for k in ("states", "usd", "estimated", "drop", "protected", "peak_guard")}
        money["input_tokens"], money["output_tokens"] = db.execute(
            "SELECT SUM(ni),SUM(no) FROM req WHERE state='ok'").fetchone()
    groups = {}
    for path in ("valid", "changed"):
        sub = [r for r in rows if r["path"] == path]
        correct = [r for r in sub if r["recognized"] is True]
        groups[path] = {k: scoring.fraction(r[k] for r in sub) for k in
                        ("recognized", "slot_correct", "due_correct", "side_correct")}
        groups[path].update(assigned=len(sub), direct_miss_on_correct_sibling=scoring.fraction(
            not r["direct_saved"] for r in correct), direct_stale_on_correct_sibling=scoring.fraction(
            r["direct_stale"] for r in correct))
    return rows, groups, money
