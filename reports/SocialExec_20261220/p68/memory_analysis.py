"""Summarize the fixed-code replay and the first divergence from CodeAct and text."""
from __future__ import annotations

from collections import Counter
from itertools import product
import ast
import csv

from reports.SocialExec_20261220.p66.core import read, save_table
from socialrsi.runtime.storage import read_jsonl
from . import plan, report
from .pilot_analysis import RUN


def constant_move(code, expected):
    """Conservative syntactic check. Only plain constants, same-block aliases and print allowed."""
    aliases = {}

    def value(node):
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name) and node.id in aliases:
            return aliases[node.id]
        if isinstance(node, ast.List):
            return [value(v) for v in node.elts]
        if isinstance(node, ast.Dict):
            return {value(k): value(v) for k, v in zip(node.keys, node.values)}
        raise ValueError("nonconstant")

    try:
        stmts = ast.parse(code).body
        for i, stmt in enumerate(stmts):
            if (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
                    and isinstance(stmt.targets[0], ast.Name)):
                aliases[stmt.targets[0].id] = value(stmt.value)
            elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
                call = stmt.value
                if not isinstance(call.func, ast.Name) or call.keywords:
                    return False
                if call.func.id == "print":
                    for arg in call.args:
                        value(arg)
                    continue
                if call.func.id == "submit" and len(call.args) == 1 and i == len(stmts) - 1:
                    action = value(call.args[0])
                    return isinstance(action, dict) and all(action.get(k) == x for k, x in expected.items())
                return False
            else:
                return False
    except (ValueError, TypeError, SyntaxError):
        return False
    return False


def first_split(left, right):
    for i, (a, b) in enumerate(zip(left, right), 1):
        if a != b:
            return i
    assert len(left) == len(right)
    return None


def sign_flip(diffs):
    """Two-sided descriptive reference, flipping both seats of the same board together."""
    observed = abs(sum(diffs))
    null = [sum(x * s for x, s in zip(diffs, signs)) for signs in product((-1, 1), repeat=len(diffs))]
    return sum(abs(v) >= observed for v in null), len(null)


def samples():
    jobs = {t.record_key: t for t in plan.schedule()[:plan.PILOT]
            if t.arm_alias in ("CodeAct", "CodeActMemory")}
    logs = {}
    for row in read_jsonl(RUN / "episodes.jsonl"):
        key = row["record_key"]
        if key in jobs:
            task = jobs[key]
            assert all(row[k] == v for k, v in task.manifest_entry().items())
            report.verify_trace(RUN, row)
            k = task.pair_key, task.arm_alias
            assert k not in logs
            logs[k] = (row["primary_score"], read(RUN / row["trace"])["turns"])
    assert len(logs) == len(jobs) == 30
    text = {r["pair"]: r for r in read_jsonl(plan.P67 / "episodes.jsonl")
            if r["arm"] == "text" and (r["pair"], "CodeAct") in logs}
    with (plan.HERE / "memory_blocks.csv").open(encoding="utf-8") as f:
        comparison = list(csv.DictReader(f))
    assert len(comparison) == sum(len(x["audit"].get("python", []))
        for (pair, arm), (_, turns) in logs.items() if arm == "CodeActMemory" for x in turns)
    for t in jobs.values():
        if t.arm_alias != "CodeActMemory":
            continue
        pair = t.pair_key
        score, turns = logs[pair, "CodeActMemory"]
        reset, control = logs[pair, "CodeAct"]
        actions = [s["audit"]["submitted_action"]["payload"] for s in turns]
        before = first_split(actions, [s["audit"]["submitted_action"]["payload"] for s in control])
        for a, b in zip(turns[:before], control[:before], strict=True):
            assert a["visible_evidence_summary"] == b["visible_evidence_summary"]
        assert text[pair]["opening"] == t.opening_sha256
        other = first_split(actions, text[pair]["moves"])
        if before is None:
            assert score == reset
        data = [r for r in comparison if (r["item"], r["seat"], r["other"]) ==
                (t.item_id, t.evaluated_seat, t.other_roles)]
        buckets = {(int(r["turn"]), int(r["block"])): r for r in data}
        py = [s["audit"].get("python", []) for s in turns]
        assert len(data) == sum(map(len, py)) == len(buckets)
        submissions = fixed = feedback = 0
        for i, (blocks, turn, move) in enumerate(zip(py, turns, actions, strict=True), 1):
            nc = len(turn["call_records"])
            for j, b in enumerate(blocks, 1):
                assert int(buckets[i,j]["submitted"]) == int(j == nc)
            if blocks and nc == len(blocks):
                submissions += 1
                fixed += constant_move(blocks[-1]["code"], move)
            feedback += int(bool(blocks) and nc > 1)
        rec = dict(game=t.benchmark, item=t.item_id, seat=t.evaluated_seat, other=t.other_roles,
                   memory=score, codeact=reset, text=text[pair]["score"], delta_codeact=score-reset,
                   delta_text=score-text[pair]["score"], first_diff_codeact=before, first_diff_text=other,
                   earlier_python_turns=sum(bool(x) for x in py[:before-1]) if before else None,
                   turns=len(turns), blocks=len(data), python_turns=sum(bool(x) for x in py),
                   later_python_turns=max(0, sum(bool(x) for x in py)-1),
                   feedback_turns=feedback, via_submit=submissions, fixed_submit=fixed,
                   direct=len(turns)-submissions, keep_mismatches=sum(bool(r["keep_diff"]) for r in data))
        for mode in ("drop_data", "reset"):
            rec[mode+"_changed_blocks"] = sum(int(r[mode+"_visible_or_action"]) for r in data)
            rec[mode+"_changed_moves"] = sum("move" in r[mode+"_vs_keep"].split(",") for r in data)
        yield rec


def main():
    if not __debug__:
        raise ValueError("Checks must remain enabled")
    data = sorted(samples(), key=lambda r: (r["game"], r["item"], r["seat"]))
    save_table(plan.HERE / "memory_episodes.csv", data)
    for game in ("ct", "rhs", "hanabi"):
        rows = [r for r in data if r["game"] == game]
        print(game, {k: sum(r[k] for r in rows) for k in ("turns", "blocks", "via_submit", "fixed_submit",
              "feedback_turns", "later_python_turns", "keep_mismatches", "drop_data_changed_blocks",
              "reset_changed_blocks", "reset_changed_moves")})
    for label in ("codeact", "text"):
        boards = Counter()
        for r in data:
            if r["game"] == "ct":
                boards[r["item"]] += r["delta_" + label]
        print("CT vs", label, dict(boards), sign_flip(list(boards.values())))


if __name__ == "__main__":
    main()
