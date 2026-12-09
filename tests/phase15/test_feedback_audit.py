from copy import deepcopy

import pytest

from socialrsi.phase15.engine import evaluate
from socialrsi.phase15.engine_preview import fixture_for
from socialrsi.phase15.feedback_audit import recheck
from socialrsi.phase15.sources import load_snapshots


@pytest.fixture
def historical_proposal(historical_sources):
    snapshot = next(s for s in load_snapshots() if s["snapshot_id"] == "local_h_l_meeting_day_evening_b_s0")
    return snapshot, fixture_for(snapshot)


def test_same_proposal_with_and_without_a_decision_gate(historical_proposal):
    snapshot, proposal = historical_proposal
    before = evaluate(snapshot, proposal)
    original = deepcopy(before)
    positive = recheck(snapshot, before)
    assert positive["valid"] and before == original
    assert "next defer,decide" in positive["shown"]
    assert "if Jules delay" in positive["shown"] and "next request,defer" in positive["shown"]
    assert positive["timing_corrections"] == 2
    assert "reply R2" in positive["shown"]
    assert "reply R1" not in positive["shown"]
    repeated_ask = deepcopy(proposal)
    repeated_ask["actions"] = [a for a in repeated_ask["actions"] if a["id"] != "decide"]
    original_engine = evaluate(snapshot, repeated_ask)
    assert original_engine["execution"]["valid"]
    checked = recheck(snapshot, original_engine)
    assert not checked["valid"]
    assert checked["shown_lines"] == []


def test_future_deadline_and_already_spoken_actor_change_bounds(historical_proposal):
    snapshot, proposal = historical_proposal
    received = recheck(snapshot, evaluate(snapshot, proposal))
    order_unknown = {**snapshot, "messages": [{**message, "turn": 0} for message in snapshot["messages"]]}
    absent = recheck(order_unknown, evaluate(order_unknown, proposal))
    assert absent["valid"] and absent["timing_corrections"] == 0
    assert absent["shown"] != received["shown"]
    final_round = deepcopy(snapshot)
    final_round["task"] = final_round["task"].replace("end of round 4", "end of round 1")
    final_round["observable"]["max_rounds"] = 1
    closed = recheck(final_round, evaluate(final_round, proposal))
    assert not closed["valid"]
