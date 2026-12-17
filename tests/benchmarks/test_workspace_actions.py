"""Scripted model turns. Only the last test needs the existing local sandbox image."""
import json

import pytest

from socialrsi.agents.hiddenbench import HiddenBenchAgent
from socialrsi.agents.workspace_seat import WorkspaceSeatAgent, arm_capability_spec
from socialrsi.experiments.ncp_exploretom import POLICY


def reply(*calls):
    return {"usage": {"input_tokens": 50, "output_tokens": 10}, "text": "" if calls else "ok",
            "tool_calls": [{"id": str(i), "name": name, "input": args} for i, (name, args) in enumerate(calls)]}


def test_bounded_tools_and_private_recall():
    for arm, extra in (("exec", []), ("exec_r", ["private_pin"]), ("exec_e", ["private_schedule"]),
                       ("exec_re", ["private_pin", "private_schedule"])):
        spec = arm_capability_spec(arm, skill_sha256="x", max_private_steps=5)
        assert spec["tools"] == ["private_list", "private_read", "private_write", "private_run_python", *extra]
    seen = []

    def model(_, system, messages, tools=None, **kw):
        seen.append((tools, json.dumps(messages)))
        if len(seen) == 2:
            return reply(("private_write", {"path": "private/topic/item.md", "content": "first"}),
                         ("private_pin", {"path": "topic/item.md"}),
                         ("private_write", {"path": "topic/item.md", "content": "updated"}))
        return reply()

    agent = HiddenBenchAgent(arm="exec_r", focus_seat="self", model="fake", call_model=model,
                             budget_policy=POLICY, skill="")
    for i, (seat, phase) in enumerate([("self", "initial_vote"), ("self", "discussion"),
                                       ("partner", "discussion"), ("self", "discussion"), ("self", "final_vote")]):
        agent.respond(seat=seat, phase=phase, round_no=i, max_rounds=5, system="test",
                      messages=[{"role": "user", "content": "speak"}])
    assert seen[0][0] is None and seen[3][0] is None
    assert "updated" not in seen[3][1] and "updated" in seen[4][1] and "updated" not in seen[5][1]
    assert agent.workspace.private == {"topic/item.md": b"updated"}
    assert agent.turn_records[-2]["budget"]["tool_calls"] == 1


def run_scripted_turns(script, *, change=False):
    seen = []

    def model(_, system, messages, tools=None, **kw):
        seen.append(json.dumps(messages))
        if len(seen) == 1:
            calls = [("private_write", {"path": "code/check.py", "content": script}),
                     ("private_write", {"path": "plan.md", "content": "pending"}),
                     ("private_schedule", {"path": "private/code/check.py"}),
                     ("private_pin", {"path": "plan.md"})]
            if change:
                calls.append(("private_write", {"path": "code/check.py", "content": "raise SystemExit"}))
            return reply(*calls)
        return reply()

    agent = WorkspaceSeatAgent(arm="exec_re", seat_name="controller", model="fake",
                               call_model=model, budget_policy=POLICY, skill="")
    for i in (1, 2, 3):
        agent.respond(phase="action", round_no=i, max_rounds=3, system="excluded",
                      messages=[{"role": "user", "content": f"event{i}", "reasoning_content": "excluded"}],
                      closing_prompt="finish")
    assert len(seen) == 4 and "Private scheduled data" not in seen[-1]
    assert agent.workspace.turn_input is None
    return agent, seen[2]


def test_script_edits_cancel_automatic_execution():
    agent, visible = run_scripted_turns("print(1)", change=True)
    assert "script changed" in visible and "pending" in visible
    assert agent.turn_records[1]["budget"]["python_exec_calls"] == 0
    assert agent.actions.counts["failed"] == 1


@pytest.mark.docker
def test_scheduled_private_python_then_recall():
    agent, visible = run_scripted_turns("""
import json
from pathlib import Path
assert json.loads(Path('turn.json').read_text()) == [{'role': 'user', 'content': 'event2'}]
Path('private/plan.md').write_text('revised')
print('checked')
""")
    assert "checked" in visible and "revised" in visible
    assert agent.workspace.private["plan.md"] == b"revised"
    assert agent.actions.counts == dict(pins=1, schedules=1, auto_reads=1, auto_runs=1, failed=0)
    assert agent.turn_records[1]["budget"]["tool_calls"] == 2
    assert agent.turn_records[1]["budget"]["python_exec_calls"] == 1
