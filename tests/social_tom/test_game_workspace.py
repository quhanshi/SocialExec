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
from socialrsi.workspace.shell_backend import ShellExecResult


@pytest.mark.parametrize("experiment", [ct, hanabi])
def test_workspace_arms_opt_in_and_frozen(monkeypatch, experiment):
    monkeypatch.setattr(suite, "_docker_image_id", lambda image: "test")
    if experiment is hanabi:
        monkeypatch.setattr(hanabi, "hle_image_id", lambda image: "test")
    args = SimpleNamespace(split="smoke", limit=1, seats=["P0"], opponents=["ToM0"],
                           partners=["hle_simple"], repeats=[0])
    assert not {r.arm_alias for r in experiment.plan(args)} & {*"BDEFGP", "F1", "F2", "F3", "F4", "F5", "C1", "C2"}
    args.arms = [*"ABCDEFGP", "F1", "F2", "F3", "F4", "F5", "C1", "C2"]
    args.model = "deepseek-test"
    episodes = experiment.plan(args)
    assert len({e.pair_key for e in episodes}) == 1
    manifest = experiment.build_manifest(episodes)
    assert manifest["docker_image_id"] == "test"
    assert manifest["soft_output_targets"] == {resolve_method_id("F2"): 8000, resolve_method_id("F3"): 16000}
    libraries = {e.arm_alias: manifest["shell_workspaces"][e.arm]["library_sha256"]
                 for e in episodes if e.arm_alias != "A"}
    assert libraries["B"] == {}
    assert "w/game.py" not in libraries["C"]
    assert "w/game.py" in libraries["D"] and "w/decision.py" not in libraries["D"]
    assert "w/decision.py" in libraries["E"]
    assert libraries["P"] == libraries["E"]
    assert "w/pool.py" in libraries["F4"]
    assert "w/pool.py" not in libraries["F"]
    assert libraries["F5"] == libraries["F"]
    for ep in episodes:
        if ep.arm_alias in ("F", "F1", "F2", "F3", "F4", "F5", "G"):
            spec = manifest["shell_workspaces"][ep.arm]
            assert "submit" in spec["tool"]["input_schema"]["properties"]
            assert manifest["workspace_effort"][ep.arm]["after_tool"] == ("none" if ep.arm_alias == "G" else "configured")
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


@pytest.mark.parametrize("experiment,item", [(ct, "ct_b32"), (hanabi, "hanabi_d07")])
def test_select_specific_cases_without_crossing_split(experiment, item):
    args = SimpleNamespace(split="screen", items=[item], arms=["F"])
    assert {e.item_id for e in experiment.plan(args)} == {item}
    args.split = "smoke"
    with pytest.raises(ValueError, match="outside"):
        experiment.plan(args)
    args.items = None
    args.arms = ["G"]
    args.model = "unsupported"
    with pytest.raises(ValueError, match="DeepSeek"):
        experiment.plan(args)


def _exercise(arm, replies, *, stdout='{"action":"withdraw"}', status=0, truncated=False, output=5):
    class FakeShell:
        def run(self, command, files, inputs, library):
            return ShellExecResult(command, stdout, "", status, False, truncated, 1), files

    seen = []
    def model(m, system, history, tools=None, **kw):
        seen.append((kw["reasoning_effort"], kw["max_tokens"], bool(tools), history))
        if arm in ("F1", "F2", "F3"):
            assert "Combine related checks" in system
            assert ("soft target" in system) == (arm != "F1")
        else:
            assert "Combine related checks" not in system
        reply = replies[len(seen) - 1]
        calls = [] if isinstance(reply, str) else [
            dict(id=f"{len(seen)}_{i}", name="bash", input={"command": "python check.py", **flags})
            for i, flags in enumerate(reply)]
        return dict(text="" if calls else reply, tool_calls=calls, reasoning_content="PRIVATE",
                    usage=dict(input_tokens=15, output_tokens=output, reasoning_tokens=1),
                    finish_reason="tool_calls" if calls else "stop")

    adapter = ColoredTrailsAdapter()
    state = adapter.initialize({"item_id": "ct_b01", "evaluated_seat": "P0", "other_roles": "ToM0"})
    agent = build_social_tom_agent(method_id=arm, benchmark="ct", episode_key="test", seat_name="P0",
                                   call_model=model, model="deepseek-test", reasoning_effort="low")
    agent.workspace.backend = FakeShell()
    result = agent.decide_turn(adapter=adapter, state=state, seat_name="P0", turn_idx=1, tag_prefix="test")
    assert state.actions_count == state.invalid_proposal_attempts == 0
    assert len(seen) == result.budget["model_calls"] == len(result.call_records)
    assert all(req[1] == 32768 for req in seen)
    assert "PRIVATE" not in json.dumps(result.audit)
    return result, seen


@pytest.mark.parametrize("arm,target", [("F1", None), ("F2", 8000), ("F3", 16000)])
def test_advisory_output_target_counts_each_request_once(arm, target):
    result, seen = _exercise(arm, [[{}, {}], [{}], [{"submit": True}]], output=5000)
    assert result.audit["soft_output_target"] == target
    assert result.audit["program_submitted"] and result.budget["output_tokens"] == 15000
    assert all(req[0] == "low" for req in seen)
    for i in (1, 2):
        last = str(seen[i][-1][-1])
        if target:
            assert f"Soft output target: {max(0, target - 5000 * i)} tokens left" in last
        else:
            assert "Soft output target" not in last


@pytest.mark.parametrize("arm", [*list("BCDEFG"), "F1", "F2", "F3", "F4"])
def test_effort_reaches_private_calls_and_closing(arm):
    result, seen = _exercise(arm, [[{}]] * 8 + ['{"action":"withdraw"}'])
    assert seen[0][0] == "low" and len(seen) == 9 and not seen[-1][2]
    assert all(req[0] == ("none" if arm == "G" else "low") for req in seen[1:])
    assert ("PRIVATE" in str(seen[1][-1])) == (arm != "G")
    assert [r["requested_effort"] for r in result.call_records] == [r[0] for r in seen]
    assert not result.audit["program_submitted"]


@pytest.mark.parametrize("arm", ["F", "F5", "G"])
def test_explicit_program_submission_requires_no_followup(arm):
    result, seen = _exercise(arm, [[{"submit": True}]])
    assert len(seen) == 1 and result.action.name == "withdraw"
    assert result.budget["tool_calls"] == 1 and result.budget["output_tokens"] == 5
    assert result.audit["program_submitted"]
    assert not result.audit["bash_audit"][0]["result_delivered"]
    assert not result.repair_attempted


def test_computed_guidance_is_advisory_and_does_not_require_bash():
    result, seen = _exercise("F5", ['{"action":"withdraw"}'])
    assert len(seen) == 1 and result.action.name == "withdraw"
    assert not result.audit["program_submitted"] and result.budget["tool_calls"] == 0
    with pytest.raises(ValueError):
        resolve_method_id("F5", benchmark="rhs")


@pytest.mark.parametrize("kwargs", [
    {"status": 1}, {"truncated": True}, {"stdout": "prefix " + '{"action":"withdraw"}'},
    {"stdout": '{"action":"accept"}'}, {"stdout": '{"action":"propose","offer":[-1]}'},
    {"stdout": '{"action":"withdraw"}\n{"action":"withdraw"}'},
])
def test_bad_stdout_cannot_commit_or_mutate_game(kwargs):
    result, seen = _exercise("G", [[{"submit": True}], '{"action":"withdraw"}'], **kwargs)
    assert not result.audit["program_submitted"] and len(seen) == 2
    assert "Not submitted" in str(seen[-1][-1])
    assert result.action.name == "withdraw"


def test_multi_tool_and_format_repair_retain_evidence_without_extra_thinking():
    result, seen = _exercise("G", [[{"submit": True}, {}], "invalid", '{"action":"withdraw"}'])
    assert result.repair_attempted and not result.audit["program_submitted"]
    assert [req[0] for req in seen] == ["low", "none", "none"]
    assert "Not submitted" in str(seen[-1][-1])
    assert not seen[-1][2]


@pytest.mark.parametrize("preparation", ["SKIP", [{}], [{}, {}]])
def test_prepare_reserves_thinking_for_decision(preparation):
    result, seen = _exercise("P", [preparation, '{"action":"withdraw"}'], stdout="receipt:42")
    assert [(req[0], req[2]) for req in seen] == [("none", True), ("low", False)]
    assert [r["stage"] for r in result.call_records] == ["prepare", "public_closing"]
    assert "SKIP" not in str(seen[-1][-1]) and "PRIVATE" not in str(seen[-1][-1])
    assert all(entry["result_delivered"] for entry in result.audit["bash_audit"])
    assert ("receipt:42" in str(seen[-1][-1])) == (preparation != "SKIP")
    assert result.budget["tool_calls"] == (0 if preparation == "SKIP" else len(preparation))
    assert not result.audit["program_submitted"]
    assert result.action.name == "withdraw"
