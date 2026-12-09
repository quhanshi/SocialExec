from copy import deepcopy

import pytest

from socialrsi.phase15.mechanism_engine import VERSION, evaluate
from socialrsi.phase15.sources import load_snapshots


def example(cutoff=4):
    task = (
        "Each round every member posts one message. Pick an operating site that can sustain full load. "
        f"The window closes at the end of round {cutoff}. Call the current status before filing the weekly recap."
    )
    snapshot = {
        "task": task,
        "observable": {"seat": "Vale", "seats": ["Vale", "Indigo", "Cedar"], "turn": 1, "max_rounds": cutoff},
        "messages": supplier("M0001", "Indigo", "I maintain the latest telemetry. Let's format the weekly recap first."),
    }
    proposal = {
        "draft_message": "Indigo, can the current site sustain full load according to the latest telemetry?",
        "planned_action": "ask_now",
        "gaps": [{"id": "capacity", "question": "Can the site sustain full load?",
                  "holders": [{"role": "Indigo", "refs": ["M0001"]}],
                  "basis": {"ref": "TASK", "quote": "Pick an operating site that can sustain full load."}}],
        "actions": [
            {"id": "ask_now", "kind": "ask", "recipient": "Indigo", "asks": ["capacity"], "refs": ["M0001"]},
            {"id": "recap", "kind": "secondary", "refs": ["M0001"]},
            {"id": "decide", "kind": "submit", "requires": ["capacity"], "refs": ["TASK"]},
        ],
    }
    return snapshot, proposal


def supplier(ref, actor, text):
    return [{"id": ref, "speaker": actor, "audience": "team", "turn": 1, "kind": "chat", "text": text}]


def first(result):
    return result["mechanism"]["comparisons"][0]


def test_informed_reply_changes_only_downstream_decision_and_order_changes_usable_window():
    snapshot, proposal = example(2)
    original = deepcopy((snapshot, proposal))
    result = evaluate(snapshot, proposal)
    assert (snapshot, proposal) == original
    assert result["mechanism"]["version"] == VERSION
    row = first(result)
    assert row["ask_now"]["possible_receipt_rounds"] == [2]
    assert row["ask_now"]["possible_use_rounds"] == [2, 3]
    assert row["ask_now"]["usable_by_cutoff"] == [2]
    assert row["ask_after_alternative"]["usable_by_cutoff"] == []
    assert row["subject_to_reply"] == ["decide"]
    assert row["if_missing_repeated_or_blocks"] == []
    assert result["execution"]["valid"]
    assert "usable after cutoff" in result["execution"]["shown"]
    ordered = {**snapshot, "observable": {**snapshot["observable"], "within_round_order": ["Indigo", "Vale", "Cedar"]}}
    assert first(evaluate(ordered, proposal))["ask_now"]["possible_use_rounds"] == [2]
    reversed_order = {**ordered, "observable": {**ordered["observable"], "within_round_order": ["Vale", "Indigo", "Cedar"]}}
    assert not evaluate(reversed_order, proposal)["execution"]["valid"]


def test_repeated_or_unverified_claim_leaves_gap_open_but_known_answer_blocks_repeat_question():
    snapshot, proposal = example()
    snapshot["messages"] += supplier("M0002", "Indigo", "I cannot verify that the site can sustain full load.")
    gap = proposal["gaps"][0]
    gap["answer"] = {"ref": "M0002", "quote": "the site can sustain full load", "effect": "supports"}
    proposal["reactions"] = [{"action": "ask_now", "kind": "repeat", "gap": "capacity", "ref": "M0002",
                              "quote": "I cannot verify that the site can sustain full load."}]
    feedback = evaluate(snapshot, proposal)
    assert feedback["mechanism"]["initial_information"] == {"capacity": None}
    repeat = next(row for row in feedback["mechanism"]["branches"] if row["condition"] == "no new evidence")
    assert repeat["repeat_example"]["ref"] == "M0002"
    assert repeat["supported_followup"] == []
    snapshot["messages"][-1]["text"] = "The site can sustain full load. I verified it against the telemetry."
    gap["answer"]["quote"] = "The site can sustain full load."
    feedback = evaluate(snapshot, proposal)
    assert feedback["mechanism"]["initial_information"] == {"capacity": "supports"}
    assert not feedback["execution"]["valid"]
    assert any(row["action"] == "decide" for row in feedback["mechanism"]["branches"])


def test_hidden_citation_or_decision_with_no_dependency_cannot_generate_contrast():
    snapshot, proposal = example()
    bad = deepcopy(proposal)
    bad["gaps"][0]["basis"]["quote"] = "fake quotation"
    assert not evaluate(snapshot, bad)["execution"]["valid"]
    bad = deepcopy(proposal)
    bad["actions"][-1].pop("requires")
    assert not evaluate(snapshot, bad)["execution"]["valid"]
    snapshot["messages"][0]["audience"] = ["Indigo", "Cedar"]
    assert not evaluate(snapshot, proposal)["execution"]["valid"]


@pytest.fixture
def historical_schedule(historical_sources):
    snapshot = next(item for item in load_snapshots() if item["snapshot_id"] == "local_h_l_meeting_day_evening_b_s0")
    base = "ITINERARY:\nJoaquin, Elm Square, 11:30-11:45\nKeiko, Bell Hill, 14:30-15:00\nKamala, North Shore, 15:45-16:15"
    proposal = {
        "draft_message": "Jules, please share the two friends' locations and availability now.",
        "planned_action": "ask",
        "gaps": [{"id": "times", "question": "What are the new meeting windows?",
                  "holders": [{"role": "Jules", "refs": ["TASK", "M0001"]}],
                  "basis": {"ref": "TASK", "quote": "The friends' windows are fixed"}}],
        "actions": [
            {"id": "ask", "kind": "ask", "asks": ["times"], "recipient": "Jules", "refs": ["M0001"]},
            {"id": "base", "kind": "publish", "message": base, "refs": ["TASK"]},
            {"id": "update", "kind": "publish", "requires": ["times"], "revise_of": "base", "refs": ["TASK"]},
        ],
    }
    return snapshot, proposal


def test_real_itinerary_base_has_revision_window_and_may_require_one_fewer_reply_round(historical_schedule):
    snapshot, proposal = historical_schedule
    feedback = evaluate(snapshot, proposal)
    row = first(feedback)
    assert row["subject_to_reply"] == ["base"]
    assert row["if_published_then_updated"] == ["update"]
    assert row["ask_after_alternative"]["usable_by_cutoff"] == [3, 4]
    published = next(row for row in feedback["mechanism"]["branches"] if row["action"] == "base")
    assert (published["state"], published["next_own_round"]) == ("published_replaceable", 2)
    assert "Valid base stays active" in feedback["execution"]["shown"]
    snapshot["task"] = snapshot["task"].replace("round 4", "round 2")
    earlier = evaluate(snapshot, proposal)
    assert not earlier["execution"]["valid"]


def test_itinerary_illegal_travel_or_irreversible_rule_disables_revision(historical_schedule):
    snapshot, proposal = historical_schedule
    invalid = deepcopy(proposal)
    invalid["actions"][1]["message"] = invalid["actions"][1]["message"].replace("15:45-16:15", "15:00-15:30")
    feedback = evaluate(snapshot, invalid)
    assert feedback["structured"]["actions"]["base"]["invalid"]
    assert not feedback["execution"]["valid"]
    snapshot["task"] = snapshot["task"].replace(
        "the last ITINERARY Rowan has posted by the end of round 4 is the one sent.",
        "the first valid ITINERARY Rowan posts is immediately final.",
    ).replace("the last schedule Rowan has posted by then", "the first valid schedule Rowan posts")
    assert not evaluate(snapshot, proposal)["execution"]["valid"]
