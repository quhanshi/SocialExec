"""Offline variant that verifies decision-changing contrasts on the same Phase 15 proposals."""

from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import re

from socialrsi.archive import repo_path
from socialrsi.phase15.engine import ASK_KINDS, evaluate
from socialrsi.phase15.replay_render import EXECUTION_MARKER, branch_payloads, visible
from socialrsi.phase15.replay_runtime import canonical, fingerprint
from socialrsi.phase15.sources import ROOT, load_snapshots, read_json


VERSION = "decision_contrast_v2_offline"
DEFAULT_REASON = "No displayed difference in feasible decision, confirmation, outcome, or remaining window."
ONE_MESSAGE = re.compile(r"one message per person per round|each round every member posts one message", re.I)


def _action_identity(action: dict) -> str:
    return canonical({key: action[key] for key in ("kind", "recipient", "requires", "asks", "terms", "offer_ref", "assign", "after")})


def _signature(row: dict, actions: dict) -> tuple:
    after = row["after"]
    # Re-asking a resolved question disappears from the queue. Compare concrete downstream
    # decisions and requests enabled by an explicit dependency, independent of that removal.
    next_actions = {
        _action_identity(actions[action_id])
        for action_id in after["options"]["feasible"]
        if actions[action_id]["kind"] not in ASK_KINDS or actions[action_id]["requires"]
    }
    return (
        row["terminal"], row["outcome_score"], after["options"]["closed"], frozenset(next_actions),
        after["turn"], after["window"]["review_replies"], after["window"]["latest_confirmation"],
    )


def _fix_reply_timing(snapshot: dict, rows: list[dict]) -> int:
    """Apply the current-round receipt constraint where the public protocol specifies one turn."""
    if not ONE_MESSAGE.search(snapshot["task"]):
        return 0
    turn = snapshot["observable"]["turn"]
    posted = {
        message["speaker"] for message in snapshot["messages"]
        if message["turn"] == turn and message["kind"] == "chat"
    }
    repaired = 0
    for row in rows:
        reaction = row["assumption"]
        if not reaction or reaction["actor"] not in posted:
            continue
        updates = [item for item in row["updates"] if item.get("turn_range") == [turn, turn + 1]]
        for update in updates:
            update["turn_range"] = None
            update["turn"] = turn + 1
            update["review_order"] = "next round order unknown"
            for effect in row["updates"]:
                if effect["kind"] == "information_received" and effect["turn"] is None:
                    effect["turn"] = turn + 1
            repaired += 1
    return repaired


def _render(row: dict, actions: dict) -> str:
    action = actions[row["action"]]
    assumption = row["assumption"]
    parts = [f"{row['action']} {action['kind']}"]
    if assumption:
        parts.append(f"if {assumption['actor']} {assumption['kind']} [{','.join(assumption['refs'])}]")
        replies = [item for item in row["updates"] if item.get("origin") == "assumed" and item.get("turn") is not None]
        if replies:
            parts.append(f"reply R{replies[0]['turn']}")
    elif row["reason"]:
        parts.append(row["reason"])
    if row["terminal"]:
        parts.append(row["terminal"])
    if row["outcome_score"] is not None:
        parts.append(f"points {row['outcome_score']}")
    after = row["after"]
    parts += [
        "next " + (",".join(after["options"]["feasible"]) or "none"),
        f"review R{after['turn']} ({after['window']['review_replies']} rounds left)",
        f"latest confirmation R{after['window']['latest_confirmation']}",
    ]
    return " · ".join(parts)


def recheck(snapshot: dict, feedback: dict, execution_limit: int = 900) -> dict:
    """Assess material differences and select minimal display witnesses from grounded branches."""
    rows = deepcopy(feedback["sim"]["branches"])
    corrected = _fix_reply_timing(snapshot, rows)
    actions = feedback["structured"]["actions"]
    groups: dict[str, list[dict]] = {}
    for row in rows:
        if row["action_possible"]:
            groups.setdefault(row["action"], []).append(row)
    witness = []
    for left, group in groups.items():
        by_signature = {
            _signature(row, actions): row for row in group if row["assumption"] and not row["reason"]
        }
        if len(by_signature) < 2:
            continue
        for right, alternatives in groups.items():
            if _action_identity(actions[left]) == _action_identity(actions[right]):
                continue
            right_signatures = {_signature(row, actions) for row in alternatives}
            if right_signatures == set(by_signature):
                continue
            candidates = [*list(by_signature.values())[:2], alternatives[0]]
            rendered = "Conditional results. Probabilities unknown.\n" + "\n".join(_render(row, actions) for row in candidates)
            if len(rendered) <= execution_limit:
                witness = candidates
                break
        if witness:
            break
    full = "\n".join(_render(row, actions) for row in rows)
    shown_lines = [_render(row, actions) for row in witness]
    shown = "Conditional results. Probabilities unknown.\n" + "\n".join(shown_lines) if witness else DEFAULT_REASON
    return {
        "valid": bool(witness), "shown": shown, "shown_lines": shown_lines, "full": full,
        "reason": None if witness else DEFAULT_REASON, "truncated": len(shown_lines) < len(rows),
        "timing_corrections": corrected,
        "corrected_assumed_replies": [
            {"action": row["action"], "reaction": (row["assumption"] or {}).get("kind"),
             "updates": [item for item in row["updates"] if "review_order" in item]}
            for row in rows if any("review_order" in item for item in row["updates"])
        ],
    }


def _sent(output: Path, unit: dict, payload: dict, arm: str) -> dict:
    job_key = fingerprint([[unit["unit_id"], arm], payload])
    attempts = [read_json(path) for path in sorted((output / "requests" / job_key).glob("*.json"))]
    if any(attempt["payload"] != payload for attempt in attempts):
        raise ValueError(f"Archived {arm} payload mismatch for {unit['unit_id']}")
    return {"attempts": len(attempts), "http_200": any(a.get("status") == 200 for a in attempts),
            "path": f"requests/{job_key}" if attempts else None}


def audit(root: Path, output: Path) -> dict:
    units = []
    for path in sorted((output / "units").glob("*.json")):
        unit = read_json(path)
        if unit["experiment"] == "collaboration":
            units.append(unit)
    by_id = {unit["unit_id"]: unit for unit in units}
    results = []
    for snapshot in load_snapshots(root):
        if snapshot["experiment"] != "collaboration":
            continue
        context = visible(snapshot)
        for repeat in (0, 1):
            unit_id = f"{snapshot['snapshot_id']}__r{repeat}"
            unit = by_id.get(unit_id, {})
            row = {"unit_id": unit_id, "path": unit.get("unit_path"), "mother": snapshot["scenario"],
                   "proposal_available": bool(unit.get("proposal"))}
            if row["proposal_available"]:
                proposal, archived = unit["proposal"], unit["feedback"]
                fresh = evaluate(context, proposal)
                if fingerprint(fresh) != fingerprint(archived):
                    raise ValueError(f"Frozen engine did not reproduce {unit_id}")
                before, comparison = branch_payloads(context, proposal, archived, "collaboration")
                updated = recheck(context, archived)
                after, _ = branch_payloads(context, proposal, {**archived, "execution": updated}, "collaboration")
                if comparison != unit["render_diagnostics"] or before["S"] != after["S"]:
                    raise ValueError(f"Shared input mismatch for {unit_id}")
                assert after["X"]["messages"][1]["content"] == after["S"]["messages"][1]["content"] + EXECUTION_MARKER + updated["shown"]
                row.update(
                    archived_valid=archived["execution"]["valid"], archived_shown=archived["execution"]["shown"],
                    archived_truncated=archived["execution"]["truncated"],
                    archived_x=_sent(output, unit, before["X"], "X"),
                    archived_s=_sent(output, unit, before["S"], "S"), reviewed=updated,
                    proof={"proposal_sha256": fingerprint(proposal), "actual_visible_sha256": fingerprint(context),
                           "before_x_payload_sha256": comparison["x_hash"], "after_x_payload_sha256": fingerprint(after["X"])},
                )
            results.append(row)
    summary = Counter(expected=len(results))
    for row in results:
        if not row["proposal_available"]:
            continue
        summary["generated"] += 1
        summary["archived_valid"] += row["archived_valid"]
        summary["archived_x_http_200"] += row["archived_x"]["http_200"]
        summary["archived_valid_x_http_200"] += row["archived_valid"] and row["archived_x"]["http_200"]
        summary["v2_valid"] += row["reviewed"]["valid"]
        summary["adjusted_reply_lines"] += row["reviewed"]["timing_corrections"]
    return {"version": VERSION, "summary": dict(summary), "units": results}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=ROOT, type=Path)
    parser.add_argument("--run", default=repo_path(ROOT, "phase15/runs/development_diagnostic_v1"), type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = audit(args.root, args.run)
    if args.output:
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["summary"]))


if __name__ == "__main__":
    main()
