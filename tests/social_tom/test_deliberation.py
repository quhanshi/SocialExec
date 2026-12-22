"""R16 evidence, adaptation and isolation checks, all offline."""
import json
from types import SimpleNamespace

import pytest

from socialrsi.agents.social_tom import build_social_tom_agent
from socialrsi.agents.social_tom.deliberation import conflicts
from socialrsi.agents.social_tom.deliberation.reuse import Reuse, looks_one_off
from socialrsi.workspace.paths import digest
from tests.social_tom.test_review_controls import fixture


def test_silent_when_no_contradiction_or_stale_check():
    _, play, received = fixture("SocialExec", [0], revision=16)
    r = play(1)
    assert r.action.payload == {"action": 0}
    assert r.audit["decision_review"]["status"] == "no_current_conflict"
    assert r.budget["model_calls"] == 1
    assert "w.test(" in received[0][0]
    assert "private-name" not in str(received) and "private-truth" not in str(received)
    assert not r.audit.get("domain_audit")
    assert r.audit["deliberation"]["operation"] == "none"


def test_scoped_domain_control_can_count_prior_answers_without_hidden_fields():
    query = dict(text="", tool_calls=[dict(id="d", name="domain", input={"field":"my_choice"})],
                 finish_reason="tool_calls")
    _, turn, received = fixture("SocialExec+Domain", [0, query, 1], revision=16)
    turn(1)
    r = turn(2)
    assert r.audit["deliberation"]["domain"]
    entry, = r.audit["domain_audit"]
    assert entry["ok"] and entry["result_delivered"]
    assert entry["evidence"]["opponent_counts"] == {0:[0, 0], 1:[0, 0]}
    assert entry["evidence"]["latest_condition"] == 0
    assert r.action.payload == {"action":1}
    assert r.budget["tool_calls"] == 1 and not r.audit["bash_audit"]
    assert "private-name" not in str(received) and "private-truth" not in str(received)


@pytest.mark.parametrize("reply,status,move", [
    (0, "kept", 0),
    (1, "no_citation", 0),
    (json.dumps({"action":1,"evidence":"invented support"}), "unmatched_citation", 0),
    (json.dumps({"action":1,"evidence":"Current round: 1 / 50"}), "accepted", 1),
    (json.dumps({"action":3,"evidence":"Current round: 1 / 50"}), "invalid", 0),
    ({"finish_reason":"length","text":'{"action":1}'}, "incomplete", 0),
])
def test_only_grounded_legal_changes_bound_to_current_table(reply, status, move):
    _, turn, requests = fixture("SocialExec", ["install", 0, reply], revision=16)
    r = turn(1)
    review = r.audit["decision_review"]
    assert review["shown"] and review["status"] == status
    assert r.budget["model_calls"] == 3 and r.budget["tool_calls"] == 1
    assert not requests[-1][2] and r.call_records[-1]["stage"] == "decision_review"
    assert r.action.payload == {"action":move} and r.audit["action_comparison"]["selected"] == move
    assert "evidence" not in r.action.payload


def test_unconfirmed_change_does_not_consume_a_nonexistent_call():
    _, turn, _ = fixture("SocialExec", ["install", 0], revision=16, calls=2)
    r = turn(1)
    assert r.audit["decision_review"]["status"] == "budget"
    assert r.action.payload == {"action":0}


def test_comparison_failure_reminder_is_before_submission_and_bash_is_still_available():
    agent, turn, requests = fixture("SocialExec", ["install", 1, 1, 0, 0, 1], revision=16)
    turn(1)
    turn(2)
    bad = turn(3)
    assert bad.audit["adaptation"]["review_due"]
    info = bad.audit["deliberation"]
    assert info["reuse"]["reason"] == "recent_misses" and info["reuse"]["followup"]
    assert bad.budget["tool_calls"] == 0
    assert requests[-1][2][0]["name"] == "bash" and "suspended" in str(requests[-1][1])
    assert bad.call_records[-1]["stage"] == "draft_review"
    assert agent.workspace.files["compare.py"] == b"install"
    nxt = turn(4)
    assert nxt.budget["tool_calls"] == 0 and nxt.budget["model_calls"] == 1
    assert nxt.audit["deliberation"]["reuse"]["reason"] == "awaiting_manual_check"


def test_alert_does_not_block_a_manual_edit_or_destroy_previous_files():
    edit = dict(text="", tool_calls=[dict(id="edit", name="bash", input={"command":"updated"})],
                finish_reason="tool_calls")
    agent, turn, _ = fixture("SocialExec", ["install", 1, 1, edit, 1, 1], revision=16)
    turn(1)
    turn(2)
    changed = turn(3)
    assert agent.workspace.files["compare.py"] == b"updated"
    assert changed.audit["deliberation"]["operation"] == "replaced"
    assert not changed.audit["deliberation"]["reuse"]["followup"]
    assert turn(4).audit["bash_audit"][0]["scheduled_check"]


def test_snapshot_detection_and_unreliable_flat_profile():
    one = b"import w\np=0.6\nw.branches(actions, outcomes)\n"
    assert looks_one_off(one)
    for expression in (b"w.moves", b"w.c", b"w.trials", b"open('x')", b"import helper"):
        assert not looks_one_off(one + expression)
    source = one+b"w.moves"
    key = digest(source)
    ws = SimpleNamespace(files={"compare.py":source}, round=10, forecast_benchmark="rhs",
                         audit=[dict(comparison={"version":key}, deleted=[], round=9)])
    stats = dict(comparison=dict(version=key,turn=9,unchanged_run=3,recent_n=3,recent_brier=.28))
    assert Reuse.inspect(ws, stats).reason == "flat_above_chance_loss"
    stats["comparison"]["turn"] = 8
    assert Reuse.inspect(ws, stats).reason == ""
    ws.files["compare.py"] = one
    ws.audit[0]["comparison"]["version"] = digest(one)
    assert Reuse.inspect(ws, stats).reason == "no_visible_input_reference"


def test_unseen_bad_or_clipped_receipt_is_not_a_review_trigger():
    ok = dict(stdout='text\nCONFLICT {"action":1}\nCONFLICT bad', result_delivered=True, exit_code=0)
    assert conflicts([ok]) == [{"action":1}]
    for kw in [dict(result_delivered=False), dict(exit_code=1), dict(preview_clipped=True),
               dict(truncated=True), dict(timed_out=True), dict(comparison_error="error")]:
        assert not conflicts([{**ok, **kw}])


@pytest.mark.parametrize("arm", ["A", "DomainTools"])
def test_cannot_silently_overwrite_control(arm):
    with pytest.raises(ValueError):
        build_social_tom_agent(method_id=arm,benchmark="ct",episode_key="test",seat_name="P1",
                               call_model=None,model="mock",control_revision=16)
