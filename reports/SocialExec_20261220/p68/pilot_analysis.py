"""Offline P68 pilot audit. Read only the registered pilot and write two aggregate CSVs on --write."""
from __future__ import annotations

import argparse
import ast
import builtins
from collections import Counter, defaultdict
import csv
from decimal import Decimal
import dis
import io
import re
from statistics import mean

from socialrsi.runtime.storage import read_jsonl
from . import plan, report

RUN = plan.ROOT / "runs/socialexec_p68"
CONTROLS = ("text", "p66", "r18")
INJECTED = {"obs", "submit", "_rng", *dir(builtins)}


def literal_submit(tree):
    """A single submit(dict-literal) statement cannot consult a previous helper."""
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.Expr):
        return False
    node = tree.body[0].value
    return (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "submit"
            and len(node.args) == 1 and not node.keywords and isinstance(node.args[0], ast.Dict)
            and all(isinstance(n, (ast.Dict, ast.List, ast.Constant, ast.Load))
                    for n in ast.walk(node.args[0])))


def python_audit(turns, persistent):
    """Inspect syntax, never run submitted Python. Restrict name reads to top-level bytecode."""
    prev, counts, errors = {}, Counter(), Counter()
    for t in turns:
        blocks = t["audit"].get("python", [])
        here, reads = {}, set()
        for b in blocks:
            counts["py_calls"] += 1
            counts["py_failed"] += not b["ok"]
            counts["py_timeouts"] += bool(b["timed_out"])
            if not b["ok"]:
                error = re.search(r"(?m)^([a-zA-Z]+(?:Error|Exception)):", str(b["stderr"]))
                errors[error[1] if error else "other"] += 1
            try:
                tree = ast.parse(b["code"])
                # Disassembly gives load/store order even for x = f(x). No exec or eval.
                code = compile(tree, "<pilot>", "exec", dont_inherit=True)
            except SyntaxError:
                assert not b["ok"]
                continue
            counts["literal_turns"] += int(len(blocks) == 1 and literal_submit(tree))
            counts["globals_blocks"] += any(isinstance(n, ast.Name) and n.id == "globals"
                                             for n in ast.walk(tree))
            scope = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                     and isinstance(n.func.value, ast.Call) and getattr(n.func.value.func, "id", "") == "globals"]
            counts["globals_obs_blocks"] += any(n.func.attr == "get" and n.args
                                                 and getattr(n.args[0], "value", None) == "obs" for n in scope)
            counts["globals_keys_blocks"] += any(n.func.attr == "keys" for n in scope)
            imported = {a.asname or a.name.split(".")[0] for n in tree.body
                        if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
            for op in dis.get_instructions(code):
                name = op.argval
                if op.opname not in ("STORE_NAME", "LOAD_NAME", "DELETE_NAME") or name in INJECTED:
                    continue
                if op.opname == "STORE_NAME":
                    here[name] = ("import" if name in imported else "data") if b["ok"] else None
                elif op.opname == "DELETE_NAME":
                    here[name] = None
                elif b["ok"] and name not in here and prev.get(name):
                    reads.add(prev[name])
        counts["data_store_turns"] += "data" in here.values()
        counts["prior_data_turns"] += "data" in reads
        counts["prior_import_turns"] += "import" in reads
        if persistent:
            prev.update(here)
    keys = ("py_calls", "py_failed", "py_timeouts", "literal_turns", "globals_blocks",
            "globals_obs_blocks", "globals_keys_blocks", "data_store_turns", "prior_data_turns",
            "prior_import_turns")
    return {**{k: counts[k] for k in keys},
            "py_errors": " ".join(f"{k}={n}" for k, n in sorted(errors.items()))}


def details(row, turns, events):
    """Use submitted actions, field-completion flags and public outcomes, never model prose."""
    game, seat, method = row["benchmark"], row["evaluated_seat"], row["arm_alias"]
    if game == "ct":
        actions = [e for e in events if e["kind"] == "ct_action"]
        end = actions[-1]
        closed = end["outcome"] == "withdraw"
        assert closed == (row["termination_reason"] == "withdrawn")
        return dict(withdrawal=("own" if end["player"] == seat else "other") if closed else "",
                    native_actions=len(actions), kr_predictions=sum(bool(t["audit"].get("other_level_1"))
                                                                    for t in turns) if method == "KR" else None)
    if game == "rhs":
        rounds = [e for e in events if e["kind"] == "rhs_round"]
        assert len(rounds) == len(turns) == 50
        out = dict(first10=sum(e["eval_payoff"] for e in rounds[:10]),
                   last40=sum(e["eval_payoff"] for e in rounds[10:]))
        if method == "Structured":
            reports = [t["audit"]["structured"] for t in turns]
            label = "seeker_action" if seat == "hider" else "hider_action"
            correct = [r["opponent_next_action"] == e[label] for r, e in zip(reports, rounds, strict=True)]
            out.update(role_consistent=sum(r["role_consistent"] for r in reports),
                       followed_best=sum(r["followed_best"] for r in reports),
                       predicted_first10=sum(correct[:10]), predicted_last40=sum(correct[10:]))
        return out
    assert game == "hanabi"
    moves = [e for e in events if e["kind"] == "hanabi_move"]
    own = [e for e in moves if e["player"] == seat]
    assert len(own) == len(turns)
    return dict(hints=sum(e["move"]["action_type"].startswith("REVEAL") for e in own),
                own_plays_scored=sum(e["move"]["action_type"] == "PLAY" and not e["life_lost"] for e in own),
                own_miss_moves=" ".join(str(e["turn"]) for e in own if e["life_lost"]),
                own_critical_discard=sum(e["critical_discard"] and e["move"]["action_type"] == "DISCARD"
                                         for e in own),
                fireworks_at_end=sum(moves[-1]["fireworks"].values()),
                annotated=sum(t["audit"]["complete_annotations"] for t in turns) if method == "Sherlock" else None)


def episodes():
    """Verify pilot keys and transcripts, even after the remaining 225 episodes are collected."""
    tasks = plan.schedule()[:plan.PILOT]
    expected = {t.record_key: t for t in tasks}
    manifest = plan.p67.read(RUN / "frozen_manifest.json")
    assert manifest["experiment_id"] == plan.EXPERIMENT and manifest["extra"]["p67_export"] == plan.EXPORT
    assert manifest["extra"]["pilot_keys"] == list(expected)
    assert manifest["tasks"][:plan.PILOT] == [t.manifest_entry() for t in tasks]
    refs = report.references(tasks)
    charges, rows = defaultdict(list), {}
    for q in read_jsonl(RUN / "requests.jsonl"):
        if q["record_key"] in expected:
            assert q["ok"] and q["status_code"] == 200 and q["cost_origin"] == "provider_reported"
            assert q["model"] == expected[q["record_key"]].model and q["role"] == "evaluated"
            charges[q["record_key"]].append(q)
    for row in read_jsonl(RUN / "episodes.jsonl"):
        key = row["record_key"]
        if key not in expected:
            continue
        t = expected[key]
        assert key not in rows and row.get("error") is None and row["run_mode"] == "screen_live"
        assert all(row[k] == v for k, v in t.manifest_entry().items())
        audit = report.verify_trace(RUN, row)
        trace = plan.p67.read(RUN / row["trace"])
        turns = trace["turns"]
        calls = [c for turn in turns for c in turn["call_records"]]
        assert not row["parse_failed"] and row["primary_score"] is not None
        assert not row["no_action_opportunity"] and len(turns) == row["effective_decisions"]
        assert len(calls) == row["model_calls"] == len(charges[key])
        assert all(c["finish_reason"] == "stop" for c in calls)
        assert all(sum(r["usage"][k] for r in charges[key]) == row[k] for k in ("input_tokens", "output_tokens"))
        costs = sum(Decimal(str(r["cost_usd"])) for r in charges[key])
        py = python_audit(turns, t.arm_alias == "CodeActMemory")
        assert py["py_calls"] == row["tool_calls"]
        assert not py["py_calls"] or t.arm_alias in ("CodeAct", "CodeActMemory")
        controls = {k: refs[t.pair_key][k] for k in CONTROLS}
        rows[key] = dict(game=t.benchmark, item=t.item_id, seat=t.evaluated_seat, other=t.other_roles,
                         method=t.arm_alias, score=row["primary_score"], **controls, end=row["termination_reason"],
                         decisions=len(turns), requests=len(calls), usd=costs, input_tokens=row["input_tokens"],
                         output_tokens=row["output_tokens"], max_output=max(c["output_tokens"] for c in calls),
                         **audit, **py, **details(row, turns, trace["events"]))
    assert set(rows) == set(expected) == set(charges)
    return [rows[k] for k in expected]


def summary(data):
    grouped = defaultdict(list)
    for r in data:
        grouped[r["game"], r["method"]].append(r)
    for (game, method), group in sorted(grouped.items()):
        n = len(group)
        assert n == {"ct": 10, "rhs": 2, "hanabi": 3}[game]
        items = {r["item"] for r in group}
        rec = dict(game=game, method=method, n=n, items=len(items), score=mean(r["score"] for r in group))
        for ref in CONTROLS:
            ds = [r["score"] - r[ref] for r in group]
            rec[ref] = mean(r[ref] for r in group)
            rec[ref + "_delta"] = mean(ds)
            rec[ref + "_wtl"] = f"{sum(v > 0 for v in ds)}/{ds.count(0)}/{sum(v < 0 for v in ds)}"
            if len(items) > 1:
                values = [mean(r["score"] - r[ref] for r in group if r["item"] != item) for item in items]
                rec[ref + "_drop_min"], rec[ref + "_drop_max"] = min(values), max(values)
        for k in ("decisions", "requests", "usd", "input_tokens", "output_tokens", "repairs", "fallbacks",
                  "python_turns", "py_calls", "py_failed", "py_timeouts", "literal_turns", "globals_blocks",
                  "globals_obs_blocks", "globals_keys_blocks", "data_store_turns", "prior_data_turns",
                  "prior_import_turns"):
            rec[k] = sum(r[k] for r in group)
        rec["multi_turn_games"] = sum(r["decisions"] > 1 for r in group)
        rec["multi_python_turn_games"] = sum(r["python_turns"] > 1 for r in group)
        yield rec


def export(name, rows, write):
    buf = io.StringIO()
    out = csv.DictWriter(buf, fieldnames=list(dict.fromkeys(k for r in rows for k in r)), lineterminator="\n")
    out.writeheader()
    out.writerows(rows)
    file = plan.HERE / name
    if write:
        file.write_bytes(buf.getvalue().encode())
    else:
        assert file.read_text(encoding="utf-8") == buf.getvalue(), f"Mismatch in {name}"


def main():
    if not __debug__:
        raise ValueError("Run with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Regenerate the two pilot CSVs")
    write = parser.parse_args().write
    rows = episodes()
    groups = list(summary(rows))
    assert len(rows) == plan.PILOT and len(groups) == 15
    export("pilot_episodes.csv", rows, write)
    export("pilot_summary.csv", groups, write)
    print(len(rows), "episodes verified,", sum(r["requests"] for r in rows), "requests, USD",
          sum(r["usd"] for r in rows), "max output", max(r["max_output"] for r in rows))


if __name__ == "__main__":
    main()
