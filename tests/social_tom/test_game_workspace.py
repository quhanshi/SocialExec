"""Opt-in workspace ablations. Scripted model only, no provider calls."""
import json
from types import SimpleNamespace

import pytest

from socialrsi.adapters.benchmarks.ct import ColoredTrailsAdapter
from socialrsi.adapters.benchmarks.hanabi import HanabiAdapter
from socialrsi.agents.social_tom import build_social_tom_agent, resolve_method_id
from socialrsi.agents.social_tom.workspace_c import _recent_script
from socialrsi.experiments import ct, hanabi
from socialrsi.experiments import social_tom_suite as suite


@pytest.mark.parametrize("experiment", [ct, hanabi])
def test_workspace_arms_opt_in_and_frozen(monkeypatch, experiment):
    monkeypatch.setattr(suite, "_docker_image_id", lambda image: "test")
    if experiment is hanabi:
        monkeypatch.setattr(hanabi, "hle_image_id", lambda image: "test")
    args = SimpleNamespace(split="smoke", limit=1, seats=["P0"], opponents=["ToM0"],
                           partners=["hle_simple"], repeats=[0])
    assert not {r.arm_alias for r in experiment.plan(args)} & {"B", "D", "E"}
    args.arms = list("ABCDE")
    episodes = experiment.plan(args)
    assert len({e.pair_key for e in episodes}) == 1
    manifest = experiment.build_manifest(episodes)
    assert manifest["docker_image_id"] == "test"
    libraries = {e.arm_alias: manifest["shell_workspaces"][e.arm]["library_sha256"]
                 for e in episodes if e.arm_alias != "A"}
    assert libraries["B"] == {}
    assert "w/game.py" not in libraries["C"]
    assert "w/game.py" in libraries["D"] and "w/decision.py" not in libraries["D"]
    assert "w/decision.py" in libraries["E"]
    with pytest.raises(ValueError):
        resolve_method_id("E", benchmark="rhs")


def test_hanabi_moves_only_use_public_fields():
    move = {"action_type": "PLAY", "card_index": 2}
    state = SimpleNamespace(public_log=[dict(turn=1, player="P1", move=move,
        summary="PLAY ... [MISFIRE -1 life]", private_data="forbidden")])
    assert HanabiAdapter().workspace_moves(state, "P0") == [
        dict(id=1, player="P1", move=move, misfire=True)
    ]


def test_prior_script_must_still_exist_and_be_unchanged():
    run = dict(command="python check.py", round=1, stdout="result", exit_code=0,
               changed={}, deleted=[], timed_out=False, warning="")
    assert _recent_script([run], {"check.py"})["old_stdout"] == "result"
    assert _recent_script([run], set()) is None
    assert _recent_script([{**run, "exit_code": 1}], {"check.py"}) is None
    edit = {**run, "command": "cat > check.py", "changed": {"check.py": "other"}}
    assert _recent_script([run, edit], {"check.py"}) is None


def test_ct_three_decisions_reuse_script_and_refresh_visible_moves():
    adapter = ColoredTrailsAdapter()
    state = adapter.initialize({"item_id": "ct_b01", "evaluated_seat": "P0", "other_roles": "ToM0"})
    pool = adapter.seat_view(state, "P0").extra_visible["total_chip_pool"]
    proposal = json.dumps({"action": "propose", "offer": pool})
    script = """from w.game import c, moves, new_moves
from w.decision import evaluate, regret
assert [m['player'] for m in new_moves] == ([] if not moves else ['P0', 'P1'])
assert len(moves) == 2 * (c['round'] - 1)
if moves:
    assert new_moves[-1]['offer_for_actor'] == c['total_chip_pool']
    assert c['incoming_offer_for_me'] == [0] * 5
    assert all(set(m) == {'id','player','action','offer_for_actor'} for m in moves)
actions = [{'x': [2, 4]}, {'x': [5, 0]}]
rows = evaluate(actions, {'a': 0, 'b': 1}, lambda a, s: a['x'][s])
assert regret(rows) == [(actions[0], 3), (actions[1], 4)]
print('checked', c['round'], len(new_moves))"""
    write = "cat >/tmp/check.py <<'PY'\n" + script + "\nPY\npython /tmp/check.py"
    commands = iter([write, None, "python /tmp/check.py", None, "python /tmp/check.py", None])

    def model(*args, **kwargs):
        cmd = next(commands)
        return dict(text="" if cmd else proposal, usage={"input_tokens": 5, "output_tokens": 4},
                    finish_reason="tool_calls" if cmd else "stop",
                    tool_calls=[dict(id="one", name="bash", input={"command": cmd})] if cmd else [])

    agent = build_social_tom_agent(method_id="E", benchmark="ct", episode_key="ct_check", seat_name="P0",
                                   call_model=model, model="scripted")
    for idx in (1, 2, 3):
        result = agent.decide_turn(adapter=adapter, state=state, seat_name="P0", turn_idx=idx, tag_prefix="test")
        audit = result.audit
        entry, = audit["bash_audit"]
        assert entry["exit_code"] == 0, entry["stderr"]
        assert entry["stdout"].strip() == f"checked {idx} {0 if idx == 1 else 2}"
        if idx > 1:
            assert f"checked {idx - 1}" in audit["workspace_hint"]
            assert audit["bash_summary"]["cross_turn_script_reuse"]
        adapter.execute_action(state, result.action)
        counter, err, _ = adapter.parse_action(state, "P1", proposal)
        assert not err
        adapter.execute_action(state, counter)
