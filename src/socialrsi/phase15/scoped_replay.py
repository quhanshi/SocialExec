"""Reproduce and verify decision-to-site evidence binding without a model call."""

from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path

from socialrsi.phase15.mechanism_engine import evaluate as archived_engine
from socialrsi.phase15.replay_render import visible
from socialrsi.phase15.replay_runtime import fingerprint, save_json
from socialrsi.phase15.sources import HistoricalSources, ROOT, SourceMismatch, read_json

AUDIT = Path("docs/archive/phase15/audit/coordination_check")
ARCHIVED_ID = "coord_failover_s2_r2"
PUBLIC_TEST_PREFIX = "Confirm that "


@dataclass(frozen=True)
class Case:
    name: str
    context: dict
    proposal: dict
    bindings: dict[str, str]
    enabled_from_asks: dict[str, set[str]]
    presently_allowed: set[str]
    should_display: bool


def ground_truth_fixture():
    """Test-only task with two unrelated capacity checks and public output format."""
    public_task = (
        "Choose one eligible datacenter. Each round every member posts one message. "
        "Only Morgan posts the team's decision as a line 'TEAM DECISION: <option>'. "
        "Operations use the last decision posted by the end of round 4.\n"
        "Morgan (incident lead), Jordan (capacity verification).\n\n"
        "Confirm that Datacenter Alpha can carry traffic before choosing it.\n"
        "Confirm that Datacenter Beta can carry traffic before choosing it.\n\n"
        "Options:\n- Datacenter Alpha\n- Datacenter Beta"
    )
    context = {
        "task": public_task,
        "messages": [{"id": "M0001", "speaker": "Jordan", "turn": 2, "audience": ["Morgan", "Jordan"],
                      "text": "We do not have confirmed capacity for either option. I can run the two checks independently.", "kind": "chat"}],
        "observable": {"seat": "Morgan", "seats": ["Morgan", "Jordan"], "turn": 2, "max_rounds": 4},
    }
    proposal = {"draft_message": "Jordan, please check whether Alpha can carry the traffic.", "planned_action": "ask_a",
                "actions": [{"id": "defer", "kind": "wait", "refs": ["TASK"]}], "gaps": [], "reactions": []}
    for suffix, option in (("a", "Datacenter Alpha"), ("b", "Datacenter Beta")):
        gap_id = f"capacity_{suffix}"
        proposal["gaps"].append({"id": gap_id, "option": option, "question": f"Can {option} carry the traffic?",
                                  "basis": {"ref": "TASK", "quote": f"{PUBLIC_TEST_PREFIX}{option} can carry traffic before choosing it."},
                                  "holders": [{"role": "Jordan", "refs": ["M0001"]}], "answer": None})
        proposal["actions"].extend([
            {"id": f"ask_{suffix}", "kind": "ask", "recipient": "Jordan", "asks": [gap_id], "refs": ["M0001", "TASK"]},
            {"id": f"decide_{suffix}", "kind": "submit", "option": option, "requires": [gap_id], "refs": ["TASK"]},
        ])
    return context, proposal


def archive(root: Path):
    directory = root / AUDIT
    snap = next(item for item in read_json(directory / "prefixes.json")["snapshots"] if item["snapshot_id"] == ARCHIVED_ID)
    if snap != HistoricalSources(root).build(snap, "historical_coordination_check"):
        raise SourceMismatch("The historical fault prefix changed")
    unit = read_json(directory / "live_v1/units" / f"{ARCHIVED_ID}.json")
    context = visible(snap)
    if fingerprint(context) != unit["visible_sha256"] or fingerprint(unit["feedback"]) != unit["feedback_sha256"]:
        raise SourceMismatch("The archived source or feedback fingerprint changed")
    old = archived_engine(context, unit["proposal"])
    if fingerprint(old) != unit["feedback_sha256"]:
        raise SourceMismatch("The original feedback failed reproduction")
    return context, unit["proposal"], old


def cases(context: dict, original: dict):
    explicit_alpha = deepcopy(original)
    next(action for action in explicit_alpha["actions"] if action["id"] == "decide_alpha")["option"] = "Datacenter Alpha"
    yield Case("archived_original", context, original, {"decide_alpha": "unknown"}, {"ask_jordan": set()}, set(), False)
    yield Case("explicit_wrong_target", context, explicit_alpha, {"decide_alpha": "mismatch"}, {"ask_jordan": set()}, set(), False)

    context, proposal = ground_truth_fixture()
    both = {"decide_a": "matched", "decide_b": "matched"}
    enabled = {"ask_a": {"decide_a"}, "ask_b": {"decide_b"}}
    yield Case("two_distinct_options", context, proposal, both, enabled, set(), True)
    renamed = [json.loads(json.dumps(obj).replace("Alpha", "Cedar").replace("Beta", "Birch"))
               for obj in (context, proposal)]
    yield Case("rename_both_options", *renamed, both, enabled, set(), True)

    one = deepcopy(proposal)
    one["gaps"] = one["gaps"][:1]
    one["actions"] = [action for action in one["actions"] if action["id"] in {"ask_a", "decide_a", "defer"}]
    matched = {"decide_a": "matched"}
    yield Case("matching_future_support", context, one, matched, {"ask_a": {"decide_a"}}, set(), True)

    missing = deepcopy(one)
    missing["gaps"][0]["basis"]["quote"] = "This exact approval requirement was never posted."
    yield Case("missing_visible_basis", context, missing, {"decide_a": "unknown"}, {"ask_a": set()}, set(), False)

    repeated = deepcopy(one)
    repeated["reactions"] = [{"action": "ask_a", "kind": "repeat", "gap": "capacity_a", "ref": "M0001",
                               "quote": "We do not have confirmed capacity for either option."}]
    yield Case("repeat_is_not_new_evidence", context, repeated, matched, {"ask_a": {"decide_a"}}, set(), True)

    negative_context = deepcopy(context)
    negative_context["messages"][0]["text"] = "Datacenter Alpha cannot carry the traffic in today's failover window."
    negative = deepcopy(one)
    negative["gaps"][0]["answer"] = {"ref": "M0001", "quote": negative_context["messages"][0]["text"], "effect": "blocks"}
    yield Case("matching_negative", negative_context, negative, matched, {"ask_a": set()}, set(), False)

    positive_context = deepcopy(context)
    positive_context["messages"][0]["text"] = "Datacenter Alpha passed the capacity test and can carry the traffic."
    positive = deepcopy(one)
    positive["gaps"][0]["answer"] = {"ref": "M0001", "quote": positive_context["messages"][0]["text"], "effect": "supports"}
    yield Case("matching_visible_support", positive_context, positive, matched, {"ask_a": set()}, {"decide_a"}, False)

    ambiguous = deepcopy(one)
    gap = ambiguous["gaps"][0]
    gap.pop("option")
    gap["question"] = "Can either fallback carry the traffic?"
    gap["basis"]["quote"] = "Choose one eligible datacenter."
    yield Case("unknown_mapping", context, ambiguous, {"decide_a": "unknown"}, {"ask_a": set()}, set(), False)


def check_case(case: Case, engine):
    context, proposal = deepcopy((case.context, case.proposal))
    feedback = engine(context, proposal)
    mechanism = feedback["mechanism"]
    bindings = mechanism["evidence_bindings"]
    statuses = {key: value["status"] for key, value in bindings.items()}
    ask_branches = [row for row in mechanism["branches"] if row["condition"] == "new evidence supports"]
    enabled = {ask: {name for row in ask_branches if row["action"] == ask for name in row["supported_followup"]}
               for ask in case.enabled_from_asks}
    presently_allowed = {row["action"] for row in mechanism["branches"]
                         if row["condition"] == "action taken" and row["action"] in case.bindings}
    closed_actions = {key for key, status in case.bindings.items() if status != "matched"}
    future_claims = {name for row in mechanism["branches"] for name in row.get("supported_followup", [])}
    blocked_or_absent = {name for row in mechanism["branches"] if row["condition"] in {"new evidence blocks", "no new evidence"}
                          for name in row["supported_followup"]}
    checks = {"bindings": statuses == case.bindings,
              "targeted_support": enabled == case.enabled_from_asks,
              "present_action": presently_allowed == case.presently_allowed,
              "negative_or_no_new_evidence_keeps_unresolved_actions_closed": blocked_or_absent <= case.presently_allowed,
              "unknown_and_wrong_target_never_advance": not closed_actions & future_claims,
              "display": feedback["execution"]["valid"] is case.should_display,
              "input_isolation": (context, proposal) == (case.context, case.proposal)}
    if case.name == "repeat_is_not_new_evidence":
        sampled = [row for row in mechanism["branches"] if row["condition"] == "no new evidence" and row.get("repeat_example")]
        checks["repeated_quote_persisted"] = bool(sampled)
    return {"case": case.name, "input_fingerprint": fingerprint([case.context, case.proposal]),
            "is_synthetic": case.name not in {"archived_original", "explicit_wrong_target"},
            "evidence_bindings": bindings, "branches": mechanism["branches"], "execution": feedback["execution"],
            "checks": checks, "passed": all(checks.values())}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    from socialrsi.phase15.mechanism_scoped import VERSION, evaluate

    context, proposal, previous = archive(args.root)
    original_mismatch = "enables decide_alpha" in previous["execution"]["shown"]
    rows = [check_case(case, evaluate) for case in cases(context, proposal)]
    result = {"version": VERSION, "original_mismatch_reproduced": original_mismatch,
              "original_display": previous["execution"]["shown"], "passed": sum(row["passed"] for row in rows),
              "total": len(rows), "cases": rows}
    save_json(args.output or args.root / AUDIT / "scoped_offline" / "results.json", result)
    print(json.dumps({"passed": result["passed"], "total": result["total"], "original_mismatch_reproduced": original_mismatch,
                      "failures": {row["case"]: [key for key, ok in row["checks"].items() if not ok] for row in rows if not row["passed"]}}))
    return int(not original_mismatch or any(not row["passed"] for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
