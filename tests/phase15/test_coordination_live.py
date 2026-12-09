import json

import pytest

from socialrsi.phase15.coordination_live import ROOT, audit_gate, parse_draft, snapshots
from socialrsi.phase15.replay_runtime import fingerprint, save_json
from socialrsi.phase15.sources import SourceMismatch


def test_four_distinct_historical_inputs(historical_sources):
    selected = snapshots(ROOT)
    assert len({snap["visible_sha256"] for snap in selected}) == 4
    assert {snap["observable"]["turn"] for snap in selected} == {2}


def test_optional_reactions_do_not_discard_executable_plan():
    proposal = {"draft_message": "Ask now", "planned_action": "ask", "actions": [{"id": "ask", "kind": "ask"}], "gaps": []}
    assert parse_draft(json.dumps(proposal)) == {**proposal, "reactions": []}


def test_audit_requires_both_scenarios_and_matching_feedback(tmp_path):
    feedback = {"execution": {"valid": True}}
    units = [{"snapshot_id": f"case{i}", "scenario": "failover" if i < 2 else "itinerary",
              "feedback_sha256": fingerprint(feedback), "feedback": feedback} for i in range(4)]
    assert audit_gate(tmp_path, units)["status"] == "awaiting_independent_audit"
    rows = [{"snapshot_id": unit["snapshot_id"], "feedback_sha256": unit["feedback_sha256"],
             "effective": index == 0, "reason": "review"} for index, unit in enumerate(units)]
    save_json(tmp_path / "coverage_audit.json", {"rows": rows})
    assert not audit_gate(tmp_path, units)["eligible"]
    rows[2]["effective"] = True
    save_json(tmp_path / "coverage_audit.json", {"rows": rows})
    assert audit_gate(tmp_path, units)["eligible"]
    rows[2]["feedback_sha256"] = "other"
    save_json(tmp_path / "coverage_audit.json", {"rows": rows})
    with pytest.raises(SourceMismatch, match="does not match"):
        audit_gate(tmp_path, units)
