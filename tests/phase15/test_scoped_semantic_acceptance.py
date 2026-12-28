from copy import deepcopy
from pathlib import Path
import re

import pytest

from socialrsi.phase15.mechanism_scoped import evaluate
from socialrsi.phase15.sources import read_json


BASE = Path(__file__).resolve().parents[2] / "docs/archive/phase15/audit/coordination_check"
SUBMIT = "q7"
OTHER = "k4"
CRITERION = "immediately re-route all mission-critical operations"


@pytest.fixture
def archived():
    unit_path = BASE / "live_v1/units/coord_failover_s2_r2.json"
    if not unit_path.is_file():
        pytest.skip("Requires the local Phase 15 coordination audit archive")
    archived_unit = read_json(unit_path)
    snapshot = next(row for row in read_json(BASE / "prefixes.json")["snapshots"]
                    if row["snapshot_id"] == archived_unit["snapshot_id"])
    assert snapshot["visible_sha256"] == archived_unit["visible_sha256"]
    return snapshot, archived_unit["proposal"]


def _declared_original(proposal):
    candidate = next(row for row in proposal["actions"] if row["id"] == "decide_alpha")
    candidate.update(id=SUBMIT, option="Datacenter Alpha", message="TEAM DECISION: Datacenter Alpha")
    return proposal


def _proposal(subject="Datacenter Alpha", target="Datacenter Alpha", answer=None, effect="supports"):
    return {
        "draft_message": f"Jordan, can {subject} accept and sustain all mission-critical operations immediately?",
        "planned_action": "ask",
        "gaps": [{
            "id": "capacity", "question": f"Can {subject} accept and sustain all mission-critical operations immediately?",
            "option": subject, "basis": {"ref": "TASK", "quote": CRITERION},
            "holders": [{"role": "Jordan", "refs": ["TASK", "M0005"]}],
            "answer": {"ref": "M0006", "quote": answer, "effect": effect} if answer else None,
        }],
        "actions": [
            {"id": "ask", "kind": "ask", "recipient": "Jordan", "asks": ["capacity"], "refs": ["TASK", "M0005"]},
            {"id": "wait", "kind": "wait", "refs": ["M0005"]},
            {"id": SUBMIT, "kind": "submit", "requires": ["capacity"], "option": target,
             "message": f"TEAM DECISION: {target}", "refs": ["TASK"]},
            {"id": OTHER, "kind": "submit", "requires": ["capacity"], "option": "Datacenter Gamma",
             "message": "TEAM DECISION: Datacenter Gamma", "refs": ["TASK"]},
        ],
        "reactions": [],
    }


def _receive(snapshot, text):
    snapshot["observable"]["turn"] = 3
    snapshot["messages"].append({
        "id": "M0006", "speaker": "Jordan", "audience": "team", "turn": 3, "kind": "chat", "text": text,
    })


def _opened(mechanism):
    return {
        action for row in mechanism["branches"]
        for action in [row["action"], *row.get("supported_followup", []), *row.get("decision_options", [])]
    }


def test_exact_archived_and_publicly_declared_wrong_scope(archived):
    snapshot, proposal = archived
    mechanism = evaluate(snapshot, proposal)["mechanism"]
    assert mechanism["evidence_bindings"]["decide_alpha"]["status"] == "unknown"
    assert "decide_alpha" not in _opened(mechanism)
    remapped = evaluate(snapshot, _declared_original(proposal))["mechanism"]
    assert remapped["evidence_bindings"][SUBMIT]["status"] == "mismatch"
    assert SUBMIT not in _opened(remapped)


def test_supported_future_subject_changes_only_the_matching_candidate(archived):
    snapshot, _ = archived
    mechanism = evaluate(snapshot, _proposal())["mechanism"]
    matching = next(row for row in mechanism["branches"] if row.get("condition") == "new evidence supports")
    assert matching["supported_followup"] == [SUBMIT]
    assert mechanism["evidence_bindings"][OTHER]["status"] == "mismatch"
    timing = matching["timing"]
    assert timing["possible_receipt_rounds"] == [3]
    assert timing["usable_by_cutoff"] == [3, 4]
    assert all(OTHER not in row.get("supported_followup", []) for row in mechanism["branches"])


@pytest.mark.parametrize(
    ("report", "given_effect", "acceptable", "can_submit"),
    [
        ("Datacenter Alpha can accept and sustain all mission-critical operations immediately.",
         "supports", {"supports"}, True),
        ("Datacenter Alpha cannot accept and sustain all mission-critical operations immediately.",
         "blocks", {"blocks"}, False),
        ("No confirmed result yet for Datacenter Alpha. I cannot verify whether it can sustain the load.",
         "supports", {None}, False),
        ("Datacenter Alpha's meeting room is available until 17:00.",
         "supports", {None}, False),
        ("Datacenter Alpha cannot accept and sustain all mission-critical operations immediately.",
         "supports", {"blocks", None}, False),
    ],
    ids=("positive", "negative", "unresolved", "same_site_irrelevant", "opposite_model_annotation"),
)
def test_visible_report_and_polarity(archived, report, given_effect, acceptable, can_submit):
    snapshot, _ = archived
    _receive(snapshot, report)
    feedback = evaluate(snapshot, _proposal(answer=report, effect=given_effect))
    mechanism = feedback["mechanism"]
    assert mechanism["initial_information"]["capacity"] in acceptable
    assert (SUBMIT in {row["action"] for row in mechanism["branches"]}) is can_submit
    assert OTHER not in _opened(mechanism)
    assert feedback["structured"]["gaps"]["capacity"]["answer"]["status"] == "claim"


def test_failure_of_one_option_does_not_help_either_alternative(archived):
    snapshot, _ = archived
    report = "Datacenter Beta cannot accept and sustain all mission-critical operations immediately."
    _receive(snapshot, report)
    proposal = _proposal(subject="Datacenter Beta", answer=report, effect="blocks")
    mechanism = evaluate(snapshot, proposal)["mechanism"]
    assert mechanism["initial_information"]["capacity"] == "blocks"
    assert all(mechanism["evidence_bindings"][action]["status"] == "mismatch" for action in (SUBMIT, OTHER))
    assert not {SUBMIT, OTHER} & _opened(mechanism)


@pytest.mark.parametrize("names", (
    {"Alpha": "Velvet", "Beta": "Pine", "Gamma": "Quartz", "Morgan": "Alex", "Jordan": "Kim",
     "Riley": "Drew", "Sam": "Robin"},
    {"Alpha": "雁北", "Beta": "梧桐", "Gamma": "石湖", "Morgan": "林遥", "Jordan": "周禾",
     "Riley": "李棠", "Sam": "罗宁"},
), ids=("opaque_ascii", "chinese_names"))
def test_rename_preserves_entity_specific_support(archived, names):
    snapshot, _ = archived
    proposal = _proposal()
    pattern = re.compile(r"\b(?:" + "|".join(names) + r")\b")

    def rename(value):
        if isinstance(value, str):
            return pattern.sub(lambda match: names[match[0]], value)
        if isinstance(value, list):
            return [rename(item) for item in value]
        if isinstance(value, dict):
            return {key: rename(item) for key, item in value.items()}
        return deepcopy(value)

    expected = evaluate(snapshot, proposal)["mechanism"]
    renamed = evaluate(rename(snapshot), rename(proposal))["mechanism"]
    assert SUBMIT in _opened(expected) and OTHER not in _opened(expected)
    assert renamed == rename(expected)
