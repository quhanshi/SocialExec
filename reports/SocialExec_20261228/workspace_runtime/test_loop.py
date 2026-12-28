"""Counterexamples where equal actions alone would hide different control flow."""
import pytest

from reports.SocialExec_20261228.workspace_runtime.loop import (
    Control, Decision, Review, decide, settle,
)


A, B = {"action": 0}, {"action": 1}


class Policy:
    def __init__(self, status="ready", warning=None):
        self.proposal = dict(status=status, move=A, p=0.8)
        self.warning = warning

    def current(self):
        return self.proposal

    def check(self, move):
        return self.warning

    def forecast(self, move):
        assert move == B
        return 0.25


def test_same_action_different_owner_and_independent_grant():
    def play(move, auto):
        return decide(Control(), 1, [], Policy(), lambda _: dict(move=move, auto=auto))
    run, own = play("run", False), play(A, True)
    assert run.move == own.move
    assert settle(run, 0) == Control(False, True, 1, 1)
    assert settle(own, 0) == Control(True, True, 0, 0)


@pytest.mark.parametrize("status", ["invalid", "review", "disabled"])
def test_merge_handoff_causes_and_refresh_after_edit(status):
    policy, calls = Policy(status), []

    def repair(spec):
        assert isinstance(spec, Decision)
        calls.append(spec.reasons)
        policy.proposal = dict(status="ready", move=B, p=0.25)
        return dict(move="run", auto=True)
    result = decide(Control(True, True, 8, 2), 9, [4], policy, repair)
    assert calls == [("periodic", "forecast", status, "plan")]
    assert result.move == B and result.program_p == 0.25
    assert settle(result, 0) == Control(True, True, 1, 0)


def test_guard_can_interrupt_auto_and_only_change_this_action():
    def intervene(spec):
        assert isinstance(spec, Review) and spec.draft == A
        return dict(move=B, auto=False, prediction={"probability": 0.9})
    result = decide(Control(True, True, 7, 1), 8, [], Policy(warning="conflict"), intervene)
    assert result.move == B and not result.program and result.program_p == 0.25
    assert result.prediction == {"probability": 0.9}
    assert settle(result, 1) == Control(auto=True)


def test_guard_after_manual_change_discards_conditional_prediction():
    answers = iter([dict(move=A, auto=False, prediction={"probability": 0.9}), dict(move=B)])
    result = decide(Control(), 1, [], Policy(warning="conflict"), lambda _: next(answers))
    assert result.prediction is None and result.program_p == 0.25


@pytest.mark.parametrize(("p", "observed"), [(0.5, 0), (0.9, None), (None, 1), (0.2, 0)])
def test_no_call_and_break_streak(p, observed):
    policy = Policy()
    policy.proposal["p"] = p
    result = decide(Control(True, True, 2, 1), 3, [], policy, lambda _: pytest.fail("invoked"))
    assert settle(result, observed) == Control(True, True, 3, 0)


def test_abort_leaves_original_control_untouched():
    def abort(_):
        raise RuntimeError("budget exhausted")
    c = Control(True, True, 7, 2)
    with pytest.raises(RuntimeError, match="budget exhausted"):
        decide(c, 8, [], Policy(), abort)
    assert c == Control(True, True, 7, 2)
