"""Public-feedback handoff. The real study also replays through S4 in Docker."""
from copy import deepcopy
from types import SimpleNamespace
import importlib.util
import json
from pathlib import Path
import sys

import pytest

from socialrsi.workspace import handoff
from socialrsi.workspace.initial import InitialWorkspace, starter
from socialrsi.workspace.shell_lib.handoff import monitor


def step(state, t, forecast=1, observed=0, mode="miss", *, version="v1", applies=True):
    return monitor.check(state, turn=t, version=version, prediction=forecast,
                         observed=observed, mode=mode, applies=applies)


def test_only_the_previous_auto_forecast_and_next_public_reply_can_trigger():
    mem = {}
    assert step(mem, 1, 0, None) is None
    assert step(mem, 2, 0, 1) == dict(after=1, forecast=0, revealed=1, consecutive_misses=1)
    assert mem["watch"]["pending"] is None
    assert step(mem, 3, 1, 1) is None  # A candidate rejected at t=2 earns no credit.
    assert step(mem, 4, 1, 0)["after"] == 3
    assert step(mem, 5, None, 0) is None


@pytest.mark.parametrize("unmatched", [
    dict(observed=None), dict(applies=False), dict(version="new"), dict(mode="three"),
])
def test_a_discontinuous_observation_resets_the_counter(unmatched):
    mem = {}
    step(mem, 1)
    assert step(mem, 2, **unmatched) is None
    assert mem["watch"]["misses"] == 0


def test_no_guess_and_skipped_turn_are_not_prediction_errors():
    mem = {}
    step(mem, 1, None)
    assert step(mem, 2) is None
    assert step(mem, 5) is None
    before = deepcopy(mem)
    with pytest.raises(ValueError):
        step(mem, 5)
    assert before == mem


def test_streak_stops_on_hit_absent_forecast_and_manual_action():
    mem = {}
    sequence = [(1, None), (1, 0), (1, 0), (1, 1), (None, 0),
                (1, 0), (1, 0), (1, 0), (1, 0), (1, 0)]
    receipts = [step(mem, t, pred, reply, "three") for t, (pred, reply) in enumerate(sequence, 1)]
    assert [r["after"] for r in receipts if r] == [8]
    assert receipts[8]["consecutive_misses"] == 3
    assert mem["watch"]["misses"] == 0


@pytest.mark.parametrize(("mode", "expected"), [
    ("never", []), ("periodic", [9, 18]), ("three", [4, 8, 12, 16]), ("miss", list(range(2, 20, 2))),
])
def test_schedules_are_private_and_count_only_auto_turns(mode, expected):
    mem = {}
    assert [t for t in range(1, 20) if step(mem, t, mode=mode)] == expected
    assert not step({}, 1, mode=mode)
    with pytest.raises(ValueError):
        step(mem, 20, mode="invalid")


def test_periodic_review_cannot_invent_a_forecast_when_the_program_abstains():
    mem = {}
    for t in range(1, 9):
        assert step(mem, t, None, 1, "periodic") is None
    assert step(mem, 9, None, 1, "periodic") == dict(
        after=8, forecast=None, revealed=None, consecutive_misses=0)


def test_loader_mounts_only_on_a_fresh_opt_in_policy_seat():
    from socialrsi.agents.social_tom import build_social_tom_agent

    def new_agent():
        return build_social_tom_agent(method_id="S4", benchmark="rhs", episode_key="test-handoff",
                                      seat_name="hider", model="unused", call_model=None)

    first, untouched = new_agent(), new_agent()
    template = InitialWorkspace.build("rhs", starter())
    handoff.preload(first, template, "three")
    assert not untouched.workspace.files and untouched._policy_source is None
    assert first._policy_source == first.workspace.files["policy.py"]
    assert b"seat_rhs import play" in first._policy_source
    assert {"strategy.py", "signals.py", "seat_rhs.py", "monitor.py"} <= first.workspace.files.keys()
    assert first.workspace.files["strategy.py"] == template.checkout("rhs")["strategy.py"]
    with pytest.raises(ValueError):
        handoff.preload(first, template)
    with pytest.raises(ValueError):
        handoff.preload(untouched, InitialWorkspace.build("ct", starter()))
    untouched.method_id = "other"
    with pytest.raises(ValueError):
        handoff.preload(untouched, template)
    assert not untouched.workspace.files


def test_retry_is_idempotent_and_rule_edit_invalidates_a_pending_guess(monkeypatch, tmp_path):
    # The only imported guest code is the trust-reviewed prebuilt shim. No generated code
    # is ever imported on the host. It receives a deterministic test double for strategy.
    def advise(c, moves, memory):
        memory["n"] = memory.get("n", 0) + 1
        return {"action": 0}, {"pred": 0}

    for name in ("strategy.py", "signals.py", "seat_rhs.py", "monitor.py"):
        (tmp_path/name).write_text("# synthetic", encoding="utf8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(sys.modules, "monitor", monitor)
    monkeypatch.setitem(sys.modules, "strategy", SimpleNamespace(advise=advise))
    spec = importlib.util.spec_from_file_location("test_guest", handoff.SCRIPTS/"seat_rhs.py")
    guest = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guest)
    monkeypatch.setattr(guest, "random", SimpleNamespace(seed=lambda seed: None))
    moves = []
    c = dict(round=1, role="seeker", seat="seeker", round_history=moves)
    assert guest.play(c, moves) == {"action": 0}
    moves.append(dict(round=1, my_choice=0, opponent_choice=1, my_payoff=-1))
    c["round"] = 2
    note = guest.play(c, moves)
    assert json.loads(note)["forecast"] == 0
    stored = Path("handoff.json").read_bytes()
    assert guest.play(c, moves) == note and Path("handoff.json").read_bytes() == stored
    assert json.loads(stored)["after"]["policy"]["n"] == 2
    Path("signals.py").write_text("# new version", encoding="utf8")
    assert guest.play(c, moves) == {"action": 0}
    assert json.loads(Path("handoff.json").read_bytes())["after"]["policy"]["n"] == 2
    with pytest.raises(ValueError):
        guest.play({**c, "role": "hider", "seat": "hider"}, moves)
    with pytest.raises(ValueError):
        guest.play({**c, "round": 3}, moves)
