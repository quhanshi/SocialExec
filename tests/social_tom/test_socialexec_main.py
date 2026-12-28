"""Deterministic protocol tests. No network or execution of generated code on the host."""
import json
from unittest.mock import patch

import pytest
from socialrsi.experiments.socialexec_main import batch, budget, controller, native
from socialrsi.experiments.socialexec_main.options import Options
from socialrsi.experiments.socialexec_main.runtime import feedback, plans, sessions, versions
from socialrsi.experiments.socialexec_main.policy import PolicyFailure, validate
from socialrsi.experiments.socialexec_loop import gateway

A, B = {"action": 0}, {"action": 1}
PLAN = dict(goal="g", basis="e", target="object", trigger={"field":"clock","equals":2},
            cancel={"field":"clock","at_least":4}, acceptable=[B], deadline=4)


class Program:
    game = "rhs"
    after_move = False

    def __init__(self, *args, **kwargs):
        self.prob = .8
        self.review = False
        self.warning = None
        self.closed = False
        self.version = "fake"

    def propose(self, initial, obs):
        return dict(move=A, p=self.prob, review=self.review, fallback=False)

    def forecast(self, initial, obs, move):
        return .25 if move == B else self.prob

    def evaluate_action(self, initial, obs, move):
        return dict(facts={}, outcomes=[dict(condition="unknown", gain=None, cost=None)], assumptions=[])

    def check(self, view, move):
        return self.warning

    def close(self):
        self.closed = True


class Seat:
    def __init__(self, *, event=None, **features):
        self.program = Program()
        self.messages = []
        self.script = []
        self.log = []
        self.initial = dict(seat="hider", round=1, clock=1)
        def answer(t, i, msg):
            self.messages.append((t,i,json.loads(msg[1]["content"])))
            return json.dumps(self.script.pop(0) if self.script else {"move":"run","auto":True})
        source = "class Rules(Program):\n    def evaluate_action(self, c, move): pass"
        with patch.object(controller, "Policy", Program):
            self.agent = controller.SocialExec("rhs", {"rules.py":source}, {"rules.md":"public"},
                                               answer, event=event, options=Options(**features))

    def step(self, actual=1, clock=1, *, events=None, terminal=False):
        t = len(self.log)+1
        obs = dict(state=dict(self.initial, round=t, clock=clock), history=[])
        pending = self.agent.decide(obs, self.initial, self.program, self.log)
        receipt = dict(turn=t, visible_sha=native.sha(native.dump(obs)), move=pending.move,
                       feedback=events or [], actual=actual)
        item = self.agent.settle(pending, receipt, terminal=terminal)
        self.log.append(item)
        return item


def test_persistent_consent_and_periodic_review():
    s = Seat()
    assert s.step()["reasons"] == ["start"]
    for _ in range(7):
        assert not s.step()["requests"]
    assert s.step()["reasons"] == ["periodic"]
    assert len(s.messages) == 2
    assert s.log[-1]["count"] == 1


def test_only_a_matching_receipt_commits_the_sealed_decision_once():
    s = Seat()
    obs = dict(state=dict(s.initial), history=[])
    s.script = [dict(move="run", auto=True, plan=PLAN, note="pending")]
    pending = s.agent.decide(obs, s.initial, s.program, s.log)
    receipt = dict(turn=1, move=A, visible_sha=native.sha(native.dump(obs)), actual=0, feedback=[])
    pending.move["action"] = 1
    pending.info["plan"].clear()
    obs["state"]["clock"] = 9
    with pytest.raises(RuntimeError, match="receipt"):
        s.agent.decide(obs, s.initial, s.program, [])
    for change in (dict(turn=True), dict(turn=2), dict(visible_sha="other"),
                   dict(move=B), dict(move={"action": False}), dict(auto=False)):
        with pytest.raises(ValueError, match="Receipt"):
            s.agent.settle(pending, dict(receipt, **change))
    assert not s.agent.auto and not s.agent.plans.active and not s.agent.ws.observations
    assert s.agent.note == "" and s.agent.count == 0
    step = s.agent.settle(pending, receipt)
    assert step["count"] == step["consecutive"] == 1 and step["move"] == A
    assert s.agent.auto and s.agent.plans.active[1] == PLAN and s.agent.note == "pending"
    assert s.agent.ws.observations[0]["state"]["clock"] == 1
    with pytest.raises(RuntimeError, match="already settled"):
        s.agent.settle(pending, receipt)


def test_plan_is_closed_by_settlement_even_without_a_delayed_event():
    s = Seat()
    s.script = [dict(move=A, auto=True, plan=PLAN)]
    last = s.step(terminal=True)
    assert last["unresolved_plans"] == [1] and last["pending_outcomes"] == []
    with pytest.raises(RuntimeError, match="closed"):
        s.step()


def test_review_cannot_grant_control_or_change_a_plan_or_use_tools():
    s = Seat()
    s.agent.guard.warning = "check"
    s.script = [dict(move=A, auto=False, note="original", plan=PLAN),
                dict(tool="Read", file="rules.py"), dict(move=B, auto=True, cancel_plans=[1], note="new")]
    step = s.step()
    assert [a["kind"] for a in step["attempts"]] == ["decision", "guard", "guard"]
    assert "operations" not in s.messages[-1][2]
    assert not step["auto"] and step["move"] == B and step["note"] == "original"
    assert s.agent.plans.active == {1: PLAN}


def test_runtime_reads_require_explicit_permission_and_cannot_edit_or_escape():
    from socialrsi.experiments.socialexec_main.runtime import runtime_sources
    name = "runtime/loop.py"
    read = dict(tool="Read", file=name, start_line=1, end_line=2)
    hidden = Seat()
    hidden.script = [read, dict(move=A, auto=False)]
    assert hidden.step()["attempts"][0]["failed"]
    assert name not in hidden.agent.rule
    s = Seat(read_runtime=True)
    assert name in s.agent.rule
    s.script = [read, dict(read, file="runtime/../controller.py"), dict(tool="Write", file=name, content="x"),
                dict(move=A, auto=True)]
    row = s.step()
    first, escape, write = s.messages[-1][2]["operations"]
    assert first["content"] == "".join(runtime_sources()[name].splitlines(keepends=True)[:2])
    assert escape["unchanged"] and write["unchanged"] and row["version"] == row["version_before"]
    assert row["requests"] == 4


def test_transport_and_sandbox_failures_stop_without_an_automatic_move():
    s = Seat()
    s.script = [dict(tool="Run")]
    with patch.object(s.agent.ws, "_test", side_effect=RuntimeError("guest unavailable")):
        with pytest.raises(RuntimeError, match="guest unavailable"):
            s.step()
    assert len(s.messages) == 1 and not s.agent.auto and not s.agent.count
    other = Seat()
    with patch.object(other.agent.harness, "invoke", side_effect=RuntimeError("budget exhausted")):
        with pytest.raises(RuntimeError, match="budget exhausted"):
            other.step()
    assert not other.agent.auto and not other.agent.count and not other.log


def _stage_shadow(seat, p=.2):
    def checked(file, initial, obs):
        other = Program()
        other.prob, other.version = p, file.version
        return other, dict(move=B,p=p)
    seat.agent.ws._test = checked
    seat.script.append(dict(tool="Edit",preview=True,
                            edits=[dict(old_string="pass",new_string=f"x = {p}")]))


def _observing(*,enabled=True):
    s = Seat(shadow=True,review_disagreement=enabled)
    _stage_shadow(s)
    s.script.append(dict(move="run",auto=True,shadow=True))
    s.step()
    return s


def test_disagreement_and_action_comparison_combine_without_granting_preview_control():
    s = Seat(scope=True, shadow=True, review_disagreement=True, comparison="compare_actions")
    assert sessions.SCOPE in s.agent.rule and "CompareActions" in s.agent.rule
    _stage_shadow(s)
    s.script.append(dict(move="run", auto=True, shadow=True))
    s.step()
    s.script += [dict(tool="CompareActions", actions=[A, B]), dict(move=B, auto=False)]
    with patch.object(s.agent.ws.preview, "propose", return_value=dict(move=B, p=.3, review=False, fallback=False)):
        row = s.step()
    assert row["reasons"] == ["disagreement"] and row["requests"] == 2
    receipt, = s.messages[-1][2]["operations"]
    assert [a["move"] for a in receipt["actions"]] == [A, B]
    assert row["version"] == row["version_before"] and row["observing_preview"]
    assert row["move"] == B and not row["program"] and not row["auto"]


def test_disagreement_is_opt_in_and_requires_two_runnable_moves():
    with pytest.raises(ValueError,match="shadow"):
        Seat(review_disagreement=True)
    alternative = dict(move=B,p=.7,review=False,fallback=False)
    s = _observing(enabled=False)
    with patch.object(s.agent.ws.preview,"propose",return_value=alternative) as call:
        assert not s.step()["requests"]
        call.assert_not_called()
    s = _observing()
    assert not s.step()["requests"]  # The forecasts differ, both choose A.
    with patch.object(s.agent.ws.preview,"propose",return_value=dict(alternative,review=True)):
        assert not s.step()["requests"]
    with patch.object(s.agent.ws.preview,"propose",side_effect=PolicyFailure("bad candidate")):
        assert not s.step()["requests"]
    s.program.review = True
    s.script.append(dict(move=A,auto=True))
    with patch.object(s.agent.ws.preview,"propose",return_value=alternative):
        assert s.step()["reasons"]==["review"]


def test_disagreement_allows_a_single_override_without_installing():
    s = _observing()
    s.script.append(dict(move=B,auto=True))
    alternative = dict(move=B,p=.7,review=False,fallback=False)
    with patch.object(s.agent.ws.preview,"propose",return_value=alternative):
        row = s.step(0)
    assert row["reasons"]==["disagreement"] and row["requests"]==1
    assert row["move"]==B and not row["program"] and row["auto"] and row["observing_preview"]
    assert row["version"]==row["version_before"] and row["program_p"]==row["previous_p"]==.25
    data = s.messages[-1][-1]
    assert data["action_comparison"]==row["action_comparison"]
    assert data["action_comparison"]["active"]==A and data["action_comparison"]["preview"]==B
    assert data["subsequent_version_comparison"]["total"]==1
    assert s.step()["move"]==A and not s.log[-1]["requests"]


def test_disagreement_coalesces_reviews_and_install_clears_stale_comparison():
    s = _observing()
    s.agent.count = 8
    s.script.extend([dict(tool="Install"),dict(move=A,auto=False)])
    with patch.object(s.agent.ws.preview,"propose",return_value=dict(move=B,p=.7,review=False,fallback=False)):
        row = s.step()
    assert row["reasons"]==["periodic","disagreement"] and row["requests"]==2
    assert row["move"]==A and not row["auto"] and row["version"]==s.log[0]["observed_version"]
    assert "action_comparison" in s.messages[-2][-1] and "action_comparison" not in s.messages[-1][-1]
    assert not row["observing_preview"]


def test_shadow_never_acts_or_grants_itself_control():
    s = Seat(shadow=True)
    _stage_shadow(s)
    s.script.append(dict(move="run",auto=True,shadow=True))
    first = s.step(0)
    pending = s.agent.ws.preview
    assert first["version_before"]==first["version"]!=first["observed_version"]
    assert first["observing_preview"] and first["move"]==A
    assert (first["program_p"],first["previous_p"])==(.8,.2)
    assert s.step(0)["requests"]==0
    s.script.append(dict(move="run",auto=False))
    third = s.step(1)
    assert third["reasons"]==["forecast"] and third["observing_preview"]
    assert s.messages[-1][-1]["subsequent_version_comparison"]==dict(
        eligible=2,total=2,current_brier=.64,other_brier=.04)
    s.script.append(dict(move="run",auto=True,shadow=False))
    last = s.step()
    assert not last["shadow"] and last["previous_p"] is None and pending.closed
    assert s.agent.ws.preview is None and not s.agent.window and last["version"]==first["version"]


def test_shadow_needs_a_candidate_and_leaves_default_prompt_unchanged():
    s = Seat(shadow=True)
    assert sessions.CAUSE in s.agent.rule and "only as a forecaster" in s.agent.rule
    assert "on the same turn." not in s.agent.rule
    assert sessions.CAUSE not in Seat().agent.rule
    s.script.extend([dict(move="run",auto=True,shadow=True),dict(move="run",auto=True,shadow=False)])
    row = s.step()
    assert row["requests"]==2 and not row["shadow"] and row["observed_version"] is None
    assert "No alternate exists" in s.messages[-1][-1]["issue"]
    assert row["version"]==row["version_before"]


def test_shadow_install_still_allows_comparison_to_prior_program():
    s = Seat(shadow=True)
    _stage_shadow(s)
    s.script.extend([dict(tool="Install"),dict(move="run",auto=False,shadow=True)])
    row = s.step(0)
    assert row["shadow"] and not row["observing_preview"]
    assert row["previous_p"]==.8 and row["program_p"]==.2
    s.script.append(dict(move="run",auto=True,shadow=False))
    assert not s.step()["shadow"]
    assert s.messages[-1][-1]["shadow_role"]=="previous version"


def test_pending_candidate_rechecked_at_install_and_failure_preserves_original():
    s = Seat(shadow=True)
    _stage_shadow(s)
    s.script.append(dict(move="run",auto=False,shadow=True))
    f = s.step()
    old = s.agent.ws.preview
    s.script.extend([dict(tool="Install"),dict(move="run",auto=False)])
    with patch.object(s.agent.ws,"_test",side_effect=ValueError("not applicable")):
        t = s.step()
    assert t["attempts"][0]["failed"] and t["version"]==f["version"] and t["observing_preview"]
    s.script.extend([dict(tool="Install"),dict(move="run",auto=False)])
    t = s.step()
    assert not t["shadow"] and t["version"]==f["observed_version"] and old.closed
    assert t["program_p"]==.2 and t["previous_p"] is None and not s.agent.window
    assert "subsequent_version_comparison" not in s.messages[-1][-1]


def test_new_candidate_resets_paired_feedback_and_inactive_preview_expires():
    s = Seat(shadow=True)
    _stage_shadow(s)
    s.script.append(dict(move="run",auto=False,shadow=True))
    s.step()
    first = s.agent.ws.preview
    _stage_shadow(s,.3)
    s.script.append(dict(move="run",auto=False,shadow=True))
    s.step(0)
    assert first.closed and len(s.agent.window)==1
    s.script.append(dict(move="run",auto=False,shadow=False))
    s.step()
    assert s.messages[-1][-1]["subsequent_version_comparison"]["other_brier"]==.09
    _stage_shadow(s)
    s.script.append(dict(move="run",auto=False))
    assert not s.step()["shadow"] and s.agent.ws.preview is None


def test_shadow_preview_prevents_delayed_feedback_leaking_into_a_new_pair():
    def resolve(move, batches):
        return 1 if len(batches)==2 else None
    s = Seat(shadow=True,event=feedback.ForecastEvent("public outcome",2,True,resolve))
    _stage_shadow(s)
    s.script.append(dict(move=B,auto=False,shadow=True))
    f = s.step()
    assert f["program_p"]==f["previous_p"]==.25
    s.script.append(dict(move="run",auto=False))
    s.step()
    assert s.messages[-1][-1]["subsequent_version_comparison"]==dict(eligible=0,total=1)
    s.script.append(dict(move="run",auto=False,shadow=False))
    s.step()
    assert s.messages[-1][-1]["subsequent_version_comparison"]["eligible"]==1


def test_forecasts_ties_and_missing_observations_break_streaks():
    s = Seat()
    assert s.step(0)["consecutive"] == 1
    s.program.prob = .5
    assert s.step(0)["consecutive"] == 0
    s.program.prob = .6
    assert s.step(0)["consecutive"] == 1
    assert s.step(None)["consecutive"] == 0
    assert s.step(0)["consecutive"] == 1
    assert s.step(0)["consecutive"] == 2
    assert s.step()["reasons"] == ["forecast"]
    assert s.log[-1]["count"] == 1


def test_delayed_forecasts_resolve_in_decision_order_without_leaking_future_evidence():
    def resolve(move, batches):
        return next((r["bit"] for r in batches[-1] if r["age"]==len(batches)),None)
    s = Seat(event=feedback.ForecastEvent("later public bit",3,True,resolve))
    first = s.step()
    assert first["actual"] is None and first["forecast_status"]=="pending"
    second = s.step(events=[dict(age=1,bit=0)])
    assert second["actual"]==0 and second["consecutive"]==0 and first["actual"] is None
    third = s.step(events=[dict(age=3,bit=0)])
    assert third["consecutive"]==2 and first["actual"]==0 and first["settled_at"]==3
    assert first["consecutive"]==0 and third["actual"] is None
    assert s.step()["reasons"]==["forecast"]
    assert s.messages[0][-1]["program_p_errors"]["last_four"]["count"]==0
    assert s.messages[1][-1]["program_p_errors"]["last_four"]["count"]==2
    assert s.messages[1][-1]["pending_forecasts"]==[3]
    assert s.messages[1][-1]["recent_resolutions"]==[dict(turn=1,result=0,status="observed")]


def test_expiry_and_terminal_are_missing_and_old_feedback_cannot_revoke_a_new_grant():
    def resolve(move,batches):
        return batches[-1][0].get(len(batches)) if batches[-1] else None
    s = Seat(event=feedback.ForecastEvent("later public bit",3,False,resolve))
    s.script = [dict(move="run",auto=False),dict(move="run",auto=True)]
    a = s.step()
    b = s.step(events=[{2:0,1:0}])
    assert b["reasons"]==["manual"] and b["consecutive"]==1 and a["miss"]
    c = s.step()
    assert not c["reasons"]
    d = s.step(events=[{1:feedback.NOT_APPLICABLE}])
    e = s.step(terminal=True)
    assert c["forecast_status"]=="expired" and c["miss"] is None
    assert d["forecast_status"]=="not_applicable" and e["forecast_status"]=="terminal"
    assert e["consecutive"]==0


def test_delayed_observer_cannot_mutate_actions_and_rejects_invalid_labels():
    def hostile(move,batches):
        move["action"]=1
        batches[-1][0].clear()
        return 1
    s = Seat(event=feedback.ForecastEvent("later public bit",2,False,hostile))
    step = s.step(events=[dict(reveal=1)])
    assert step["move"]=={"action":0} and step["feedback"]==[dict(reveal=1)]
    broken = Seat(event=feedback.ForecastEvent("later public bit",2,False,lambda *args:2))
    with pytest.raises(ValueError,match="binary"):
        broken.step()


def test_future_permission_can_differ_from_current_execution():
    s = Seat()
    s.script = [dict(move=A, auto=True)]
    step = s.step()
    assert not step["program"] and step["count"] == 0 and step["auto"]
    s.agent.guard.warning = "contradiction"
    s.script = [dict(move=B, prediction=dict(probability=.44))]
    step = s.step()
    assert step["move"] == B and step["draft"] == A
    assert step["prediction"]["probability"] == .44 and step["program_p"] == .25
    assert step["count"] == 0 and step["auto"] and step["requests"] == 1
    s.agent.guard.warning = None
    assert s.step()["requests"] == 0


def test_scope_hint_does_not_force_authorization():
    s = Seat(scope=True)
    assert s.agent.rule.replace(sessions.SCOPE, "") == Seat().agent.rule
    s.script = [dict(move=B, auto=False), dict(move=B, auto=True)]
    assert not s.step()["auto"]
    assert s.step()["reasons"] == ["manual"]
    assert s.step()["requests"] == 0


def test_only_recover_exact_legal_top_level_action_on_last_attempt():
    s = Seat()
    s.script = [dict(action=1,auto=False,basis="selected")] * 4
    step = s.step()
    assert step["requests"] == 4 and step["move"] == B and not step["auto"]
    assert [i.get("recovered_envelope",False) for i in step["attempts"]] == [False]*3+[True]
    for invalid in (dict(action=2), dict(action=1,move=0),dict(action=1,extra=True),dict(action=1,tool="Read")):
        assert sessions.recover_envelope(invalid,"rhs",{}) is invalid
    for c in (False,True):
        result = sessions.recover_envelope(dict(action="accept",auto=True),"ct",dict(can_accept=c))
        assert ("move" in result) == c
    result = sessions.recover_envelope(dict(action_type="PLAY",card_index=1,auto=True),"hanabi",
                   dict(legal_moves=[dict(action_type="PLAY",card_index=1)]))
    assert result == dict(move=dict(action_type="PLAY",card_index=1), auto=True)
    s = Seat()
    s.script = [dict(action=1)] * 4
    with pytest.raises(ValueError, match="boolean auto"):
        s.step()


def test_disabled_advice_does_not_disable_frozen_check():
    s = Seat()
    s.script = [dict(move=A, auto=False, use_policy=False)]
    s.step()
    s.agent.guard.warning = "specific conflict"
    s.script = [dict(move=B, auto=False, prediction=dict(probability=.9)), dict(move=A)]
    step = s.step()
    assert step["proposal"]["status"] == "disabled"
    assert step["prediction"] is None and step["program_p"] is None and step["move"] == A


def test_plan_pause_before_condition_action_and_no_retrigger():
    s = Seat()
    s.script = [dict(move=B, auto=True, plan=PLAN), dict(move=B, auto=True)]
    assert not s.step()["plan_results"]
    assert s.step()["requests"] == 0
    step = s.step(clock=2)
    assert step["reasons"] == ["plan"] and step["due"] == [1]
    assert step["plan_results"][0]["matched"] and step["plan_results"][0]["goal_reached"] is None
    assert not s.step(clock=2)["requests"]


def test_unknown_condition_requires_a_review_and_deadline_expires():
    s = Seat()
    s.script = [dict(move=A, auto=True, plan=dict(PLAN,trigger="manual",deadline=2))]
    s.step()
    assert s.step()["reasons"] == ["plan"]
    assert s.step()["plan_results"][0]["status"] == "expired"
    assert not s.step()["reasons"]


@pytest.mark.parametrize("field",["clock","visible.clock","view.clock","state.clock","c.view.clock"])
def test_trigger_aliases_and_unrelated_action_do_not_end_plan(field):
    s = Seat()
    p = dict(PLAN, trigger={"field":field,"equals":2}, review_in=1)
    s.script = [dict(move=A,auto=True,plan=p),dict(move=B,auto=True),dict(move=B,auto=True)]
    s.step()
    first = s.step(clock=1)
    assert first["plan_checks"][0]["matched"] and not first["plan_checks"][0]["trigger"]
    assert not first["plan_results"]
    later = s.step(clock=2)
    assert later["reasons"] == ["plan"]
    assert later["plan_checks"][0]["trigger"] is True
    assert later["plan_results"][0]["status"] == "matched"


def test_explicit_cancellation_and_conflicting_signals():
    s = Seat()
    p = dict(PLAN, cancel={"field":"clock","equals":2})
    s.script = [dict(move=A,auto=True,plan=p),dict(move=B,auto=True,cancel_plans=[1])]
    s.step()
    event = s.step(clock=2)
    assert event["plan_results"][0]["status"] == "cancelled"
    assert event["plan_checks"][0]["cancel"]
    assert not s.agent.plans.active


def test_delayed_goal_does_not_rewrite_action_record():
    s = Seat()
    p = dict(PLAN, goal_test={"field":"visible.clock","equals":3})
    s.script = [dict(move=A,auto=True,plan=p),dict(move=B,auto=True)]
    s.step()
    prior = s.step(clock=2)
    snapshot = json.dumps(prior)
    current = s.step(clock=3)
    assert current["plan_outcomes"] == [dict(id=1,goal_reached=True,observed_at=3)]
    assert json.dumps(prior) == snapshot


def test_authoring_and_execution_share_the_forecast_contract():
    from socialrsi.experiments.socialexec_main import author, native
    for name, after in native.AFTER_MOVE.items():
        api = author.policy_api(name)
        assert ("move=None" in api) == (not after)
        assert ("考虑给定的本方 move" in api) == after


def test_revealed_outcome_is_bound_to_the_submitted_action():
    native.check_submission("rhs","hider",A,[dict(my_choice=0,opponent_choice=1)])
    with pytest.raises(RuntimeError,match="actions differ"):
        native.check_submission("rhs","hider",B,[dict(my_choice=0,opponent_choice=1)])
    choice = dict(action="propose",offer=[1,0,0,0,0])
    for label in ("withdraw","accept"):
        feedback = [dict(player="P1",action=label,offer_for_actor=choice["offer"])]
        native.check_submission("ct","P1",choice,feedback)
        assert native.decision.new_feedback("ct",feedback) is None
    with pytest.raises(RuntimeError,match="actions differ"):
        native.check_submission("ct","P1",choice,[dict(player="P1",action="propose",offer_for_actor=[0]*5)])
    with pytest.raises(RuntimeError,match="wrong actor"):
        native.check_submission("hanabi","P1",{},[dict(player="P0",move={})])


def test_unobserved_candidate_is_hidden_for_simultaneous_forecasts():
    from socialrsi.experiments.socialexec_main.guest_runtime import Program as Base, evaluate
    class Toy(Base):
        def suggest(self,c,rows):
            return rows[0]["action"]
        def forecast(self,c,move):
            return .13 if move is None else .73
    args = dict(view={},space=[A,B],actions=[A,B],history=[],step=1)
    assert evaluate(Toy, {}, args, after_move=False)["p"] == .13
    assert evaluate(Toy, {}, args, observed_move=A,after_move=False) == .13
    assert evaluate(Toy, {}, args, observed_move=B,after_move=True) == .73


def test_object_mapping_is_public_only_and_never_mutates_original():
    p = dict(PLAN, target={"seat":"P1","card_index":3},
             acceptable=[{"action_type":"PLAY","card_index":2}])
    book = plans.Plans(lambda a, b: native.update_references("hanabi","P0",a,b))
    play = {"action_type":"PLAY","card_index":1}
    book.advance(dict(turn=1,move=play,plan=p,feedback=[dict(player=x,move=play) for x in ("P0","P1")]))
    assert book.active[1]["target"]["card_index"] == 2
    assert book.active[1]["acceptable"][0]["card_index"] == 1
    assert p["acceptable"][0]["card_index"] == 2
    assert p["target"]["card_index"] == 3


def test_no_score_or_hidden_state_is_exposed_to_either_decider():
    s = Seat()
    s.step()
    assert "actual" not in s.messages[0][-1] and "score" not in s.messages[0][-1]
    with pytest.raises(RuntimeError):
        native.prompt.public_only(dict(nested=[{"q_truth":0.0}]))
    assert plans.condition({"field":"a.0.b","equals":1},{"a":[{"b":1}]})
    assert plans.condition({"field":"unknown","equals":1},{}) is None


def test_forecast_comparison_only_scores_mutually_observed_pairs():
    stats = versions.paired([(.8,.2,1),(.1,None,0),(.5,.2,None)])
    assert stats == dict(eligible=1,total=3,current_brier=.04,other_brier=.64)


def test_protocol_bounds_and_shared_keys():
    scenarios = batch.conditions()
    assert len(scenarios) == 208 and len({r["opening_sha256"] for r in scenarios.values()}) == 115
    free = batch.choose("extra","free")
    assert len(free) == 12 and len({r["opening_sha256"] for r in free.values()}) == 6
    assert not {r["opening_sha256"] for r in free.values()} & {
        r["opening_sha256"] for r in batch.choose("all", "paid").values()}
    assert not {r["opening_sha256"] for r in scenarios.values()} & {r["opening_sha256"] for r in native.screen().values()}
    assert {k:r[-1] for k,r in budget.ROUTES.items()} == dict(galaxy=15,second=30,pair=10,judge=4.39)
    assert budget.ROUTES["judge"][:3] == budget.ROUTES["pair"][:3] == budget.ROUTES["second"][:3]
    assert budget.FOLLOWUPS["judge"] == ("judgment/rhs/",)
    assert not "judgment/rhs/".startswith(budget.FOLLOWUPS["pair"])
    msg = [dict(role="system",content="json"),dict(role="user",content="{}")]
    a = json.loads(gateway.wire(msg,3))
    assert a["max_tokens"] == 32768 and "temperature" not in a
    assert gateway.CAP == 5*gateway.UNIT


@pytest.mark.parametrize("route", ["pair","judge"])
def test_paired_receipt_budget_ignores_shared_spend_but_protects_cash(tmp_path,monkeypatch,route):
    from contextlib import closing
    from decimal import Decimal
    from types import SimpleNamespace
    from unittest.mock import Mock

    monkeypatch.setattr(budget, "ROOT", tmp_path)
    monkeypatch.setattr(budget, "credentials", lambda _:SimpleNamespace(api_key="test-only"))
    monkeypatch.setattr(gateway,"balance",Mock(side_effect=map(Decimal,["40","20","0.15","0.05"])))
    (tmp_path/route).mkdir()
    with closing(budget.ledger.open_db(tmp_path/route)) as db:
        m = budget.CampaignMeter(db, route)
        try:
            m.refresh()
            assert m.capacity==gateway.nano(budget.ROUTES[route][-1]) and m.stop is None
            m.held,m.active = gateway.UNIT+gateway.RESERVE,1
            m.refresh()
            assert m.capacity==gateway.UNIT+150000000
            m.refresh()
            assert m.stop=="wallet_guard"
        finally:
            m.client.close()


def test_rhs_concurrency_only_recovers_after_the_cooldown(monkeypatch):
    import threading
    from unittest.mock import Mock
    m = object.__new__(budget.CampaignMeter)
    m.route, m.stop, m.lock = "judge", None, threading.Condition()
    m.cooldown, m.last_increase, m.max_active, m.delay = 100, 10, 1, 1.7
    monkeypatch.setattr(budget.ledger.Meter,"ask",lambda *_:"ok")
    monkeypatch.setattr(budget.time,"monotonic",Mock(side_effect=[144,145,146,200,300]))
    for expected in (1,2,2,3):
        assert m.ask("judgment/rhs/test",1,3,[])=="ok"
        assert m.max_active==expected
    m.max_active = budget.plan.WORKERS
    m.ask("judgment/rhs/test",1,3,[])
    assert m.max_active==budget.plan.WORKERS


def test_reject_host_code_and_frozen_policy_digest():
    for game in native.TASKS:
        f = batch.selected(game)
        validate(f)
        with pytest.raises(RuntimeError):
            validate({**f, "rules.py": "import math\n"+f["rules.py"]})


def test_confirm_margin_requires_a_settled_wallet_and_keeps_unresolved_holds(tmp_path):
    from contextlib import closing
    from time import time

    with closing(budget.ledger.open_db(tmp_path)) as db:
        ts = time()
        db.executemany("INSERT INTO wallet(t,val) VALUES(?,?)", [(ts-600,"16"),(ts,"16")])
        db.execute("INSERT INTO req(state,ended,reserved,model,usd) VALUES('ok',?,?,?,?)",
                   (ts, 12_500_000, gateway.ALIASES[1], "0.01"))
        with pytest.raises(RuntimeError, match="delayed"):
            budget.confirm_receipts(db)
        db.execute("UPDATE req SET ended=?", (ts-400,))
        with pytest.raises(RuntimeError, match="unmatched"):
            budget.confirm_receipts(db)
        db.execute("INSERT INTO wallet(t,val) VALUES(?,?)", (ts, "15.99"))
        db.execute("INSERT INTO req(state,reserved) VALUES('held',?)", (gateway.RESERVE,))
        with pytest.raises(RuntimeError, match="inflight"):
            budget.confirm_receipts(db)
        db.execute("UPDATE req SET state='unresolved_held' WHERE state='held'")
        budget.confirm_receipts(db)
        budget.confirm_receipts(db)
        assert budget.status(db)["confirmed"]["requests"] == 1
        assert dict(db.execute("SELECT state,reserved FROM req")) == {"ok":10_000_000,
                                                                       "unresolved_held":gateway.RESERVE}


def test_docker_preview_compare_install_shadow_revert():
    """A harmless comment changes the version, leaving the forecast and policy intact."""
    from socialrsi.experiments import social_tom_suite
    if not social_tom_suite._docker_image_id(native.plan.IMAGE):
        pytest.skip("Requires the isolated workspace image")
    data = {}
    marker = "class Rules(Program):"
    script = {
        (3,0): dict(tool="Edit", preview=True,
                    edits=[dict(old_string=marker, new_string=marker+"\n    # version test")]),
        (3,1): dict(tool="Compare"),
        (3,2): dict(tool="Install"),
        (3,3): dict(move="run", auto=False, shadow=True),
        (4,0): dict(tool="Revert"),
    }
    def answer(key, turn, messages):
        i = int(key.rsplit("/r",1)[-1])
        data[turn,i] = json.loads(messages[1]["content"])
        return json.dumps(script.get((turn,i),dict(move="run",auto=turn>=4)))
    record = batch.episode("full","rhs02",batch.conditions()["rhs02"],answer)
    turns = record["turns"]
    assert len(turns) == 50
    assert data[3,1]["operations"][-1]["preview"]
    assert data[3,2]["operations"][-1]["replay"]["eligible"] == 2
    assert data[3,2]["operations"][-1]["action_disagreements"] == 0
    assert data[3,0]["version"] == data[3,2]["version"] != data[3,3]["version"]
    assert turns[2]["shadow"] and turns[2]["previous_p"] == turns[2]["program_p"]
    assert data[4,0]["subsequent_version_comparison"]["eligible"] == 1
    assert not turns[3]["shadow"] and turns[3]["version"] == turns[0]["version"]
    assert batch.selected("rhs")["rules.py"].count("# version test") == 0


def test_delayed_prospective_comparison_waits_for_a_real_feedback_batch():
    from socialrsi.experiments import social_tom_suite
    from socialrsi.experiments.socialexec_main import author, episode
    if not social_tom_suite._docker_image_id(native.plan.IMAGE):
        pytest.skip("Requires the isolated workspace image")
    # A synthetic two-interval event checks update ordering, not prediction quality.
    later = feedback.ForecastEvent("opponent chooses 1 in the following round",2,False,
                                    lambda move,packets: packets[1][0]["opponent_choice"] if len(packets)==2 else None)
    marker = "class Rules(Program):"
    script = {
        (2,0):dict(tool="Edit",edits=[dict(old_string=marker,new_string=marker+"  # shadow")]),
        (2,1):dict(move="run",auto=False,shadow=True),
    }
    seen = {}
    def answer(t,i,msg):
        seen[t,i]=json.loads(msg[1]["content"])
        return json.dumps(script.get((t,i),dict(move="run",auto=t>=4)))
    files = batch.selected("rhs")
    agent = controller.SocialExec("rhs",files,author.docs("rhs"),answer,event=later)
    record = episode.run(batch.conditions()["rhs02"],files,agent)
    turns = record["turns"]
    assert seen[2,0]["recent"][0]["actual"] is None
    assert seen[3,0]["subsequent_version_comparison"]["eligible"]==0
    assert seen[4,0]["subsequent_version_comparison"]["eligible"]==1
    assert turns[0]["actual"]==turns[1]["feedback"][0]["opponent_choice"]
    assert turns[0]["settled_at"]==2 and turns[-1]["forecast_status"]=="terminal"
    assert turns[-1]["actual"] is None
