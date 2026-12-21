"""Offline P43 evidence checks. Never execute saved model source or expose counterfactuals to a player."""
import csv
import json
import re

from reports.SocialExec_20261220.audit import csv_report
from socialrsi.workspace import domain, unified
from .run import HERE, NEW, ROOT, check, folder, p, read, sha, window


def trace(name):
    root = folder(name)
    verified = read(root / "verified.json")
    check(sha(root / "frozen_manifest.json") == verified["manifest_sha256"]
          and sha(root / "episodes.jsonl") == verified["episodes_sha256"], "input drift")
    e, = [e for e in p.read_jsonl(root / "episodes.jsonl") if e["arm_alias"] == NEW]
    info, = [s for s in verified["runs"] if s["key"] == e["record_key"]]
    path = root / e["trace"]
    check(sha(path) == info["trace_sha256"], "trace drift")
    return read(path)


def ct_values():
    """Only compare the printed results to an independent own-utility implementation."""
    m = read(folder("b32") / "frozen_manifest.json")
    opening = p.load_prefix(window.CASES["b32"], ROOT / "runs", m["upstream"], prior_views=True)
    with p.replay(opening.source, opening.history) as (adapter, state):
        c = p._trial_projection(adapter, state, opening.visible.view.seat_name, opening.visible.decision)["parameters"]
    turn, = trace("b32")["turns"]
    last = turn["audit"]["bash_audit"][-1]
    check(last["result_delivered"] and last["preview_clipped"] and not turn["armed"]
          and not last["stderr"] and "auto.py" in last["changed"], "unexpected receipt")
    preview = unified.receipt(dict(last), "auto.py paused. Test with python auto.py.", compact=True)
    pattern = re.compile(r"^(\[[0-9, ]+\]) u= (-?\d+) net_before_neg= (-?\d+) ")
    head, tail = re.split(r"\n… \d+ chars omitted \(_runs/last.out\) …\n", preview)
    start = [s for s in head.splitlines() if pattern.match(s)]
    end = tail.splitlines()
    lines = last["stdout"].splitlines()
    check(start == lines[:len(start)] and end == lines[-len(end):], "inconsistent row offsets")
    rows = []
    for idx, line in enumerate(lines, 1):
        match = pattern.match(line)
        check(match is not None, "unexpected row")
        holding = json.loads(match[1])
        own, = domain.query("ct", c, {"holdings": [holding]})["rows"]
        check(own["utility"] == int(match[2]) and own["gain"] == int(match[3]), "incorrect displayed utility")
        rows.append(dict(row=idx, holding=json.dumps(holding), utility=own["utility"], gain=own["gain"],
                         in_reconstructed_preview=int(idx <= len(start) or idx > len(lines) - len(end)),
                         submitted=int(holding == turn["audit"]["submitted_action"]["payload"]["offer"])))
    csv_report(HERE / "b32" / "printed_values.csv", rows)
    print(len(rows), "rows,", len({x["holding"] for x in rows}), "distinct,",
          sum(x["in_reconstructed_preview"] for x in rows), "visible in reconstructed preview")


def hanabi():
    """Join identical initial states to already replayed alternatives. Do not count as observed feedback."""
    first, second = trace("d06")["turns"]
    def rows(path):
        with path.open(encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))
    ref = window.HERE / "d06"
    check(first["visible_sha256"] == rows(ref / "turns.csv")[0]["view"], "different initial state")
    previous = rows(ref / "all_replies.csv")
    current = rows(HERE / "d06" / "comparisons.csv")
    legal = json.loads(second["first"]["user"].partition(
        "LEGAL MOVES (pick exact JSON object matching one entry):\n")[2].splitlines()[0])
    check("your probability 0.02" in second["first"]["user"], "missing prior feedback")
    result = []
    for row in current:
        move = json.loads(row["action"])
        item, = [r for r in previous if json.loads(r["move"]) == move]
        reply = json.loads(item["reply"])["action_type"]
        assigned = next((p for k, p, _ in json.loads(row["scenarios"]) if k == reply), 0)
        chosen = row["selected"] == "1"
        if chosen:
            check(reply == row["observed"] and assigned == float(row["probability"]), "reply drift")
        result.append(dict(action=row["action"], played=int(chosen), model_value=float(row["expected"]),
                           replayed_response=reply, assigned_probability=assigned,
                           life_delta=int(item["life_delta"]), critical=int(item["critical"]),
                           next_legal=int(move in legal)))
    csv_report(HERE / "d06" / "offline_alternatives.csv", result)
    print("Initial candidates", len(result), "selected", sum(x["played"] for x in result),
          "still legal", sum(x["next_legal"] for x in result))


if __name__ == "__main__":
    ct_values()
    hanabi()
