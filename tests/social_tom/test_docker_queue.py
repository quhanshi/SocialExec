"""Docker permit timing with scripted chat and sandbox results."""

import json
from types import SimpleNamespace

import pytest

from socialrsi.adapters.benchmarks.ct import ColoredTrailsAdapter
from socialrsi.adapters.benchmarks.rhs import RepeatedHideSeekAdapter
from socialrsi.agents.social_tom import build_social_tom_agent
from socialrsi.agents.social_tom import workspace_c
from socialrsi.agents.social_tom.policy import install_command
from socialrsi.workspace.errors import SandboxInfrastructureError
from socialrsi.workspace.shell_backend import ShellExecResult


_QUEUE_FIELD = "docker_queue_wait_s"
_POLICY_ARGS = {"python": "return {'action': 1}"}


class Permit:
    def __init__(self, waits):
        self.waits = iter(waits)
        self.now = 0.0
        self.held = False

    def __enter__(self):
        assert not self.held
        self.now += next(self.waits)
        self.held = True

    def __exit__(self, *_):
        assert self.held
        self.held = False


class OfflineShell:
    def __init__(self, results, permit):
        self.results = iter(results)
        self.permit = permit
        self.seen = []

    def run(self, command, files, inputs, library):
        if self.permit is not None:
            assert self.permit.held
            self.permit.now += 2.0
        self.seen.append((command, dict(files), dict(inputs)))
        source, install = install_command(_POLICY_ARGS)
        if command == install:
            files["policy.py"] = source
        outcome = dict(stdout="", stderr="", exit_code=0, timed_out=False, truncated=False)
        outcome.update(next(self.results))
        return ShellExecResult(command=command, elapsed_s=2.0, **outcome), files


def _bash(command, **flags):
    return {"name": "bash", "id": "b", "input": {"command": command, **flags}}


def _agent(monkeypatch, *, arm, benchmark, seat, waits, chat_replies, shell_results):
    permit = Permit(waits) if waits is not None else None

    def clock():
        assert permit is not None
        return permit.now

    monkeypatch.setattr(workspace_c, "monotonic", clock)
    requests = []
    replies = iter(chat_replies)

    def scripted_chat(model, system, messages, **kwargs):
        requests.append((system, repr(messages)))
        reply = next(replies)
        tool_calls = reply if isinstance(reply, list) else []
        return dict(text="" if tool_calls else json.dumps(reply), tool_calls=tool_calls,
                    usage={"input_tokens": 9, "output_tokens": 4},
                    finish_reason="tool_calls" if tool_calls else "stop")

    agent = build_social_tom_agent(method_id=arm, benchmark=benchmark, episode_key="offline",
                                   seat_name=seat, model="scripted", call_model=scripted_chat,
                                   semaphore=permit)
    shell = agent.workspace.backend = OfflineShell(shell_results, permit)
    return agent, requests, shell


def _rhs_turn(agent, number):
    state = SimpleNamespace(
        history=[dict(round=i, eval_choice=1, opp_choice=1, eval_payoff=-1, q_truth=0.12)
                 for i in range(1, number)],
        round_no=number, evaluated_role="hider", cumulative_payoff=1 - number,
        opponent_name="hidden_partner", events=[],
    )
    return agent.decide_turn(adapter=RepeatedHideSeekAdapter(), state=state, seat_name="hider",
                             turn_idx=number, tag_prefix="offline")


@pytest.mark.parametrize("failure", [
    {"exit_code": 1, "stderr": "failed"},
    {"exit_code": None, "timed_out": True},
    {"snapshot_error": "invalid file"},
])
def test_bash_and_submission_record_per_command_wait(monkeypatch, failure):
    agent, requests, shell = _agent(
        monkeypatch, arm="F", benchmark="ct", seat="P0", waits=[0.75, 0.25],
        chat_replies=[[_bash("check")], [_bash("decide", submit=True)]],
        shell_results=[failure, {"stdout": '{"action":"withdraw"}'}],
    )
    adapter = ColoredTrailsAdapter()
    state = adapter.initialize({"item_id": "ct_b01", "evaluated_seat": "P0", "other_roles": "ToM0"})
    result = agent.decide_turn(adapter=adapter, state=state, seat_name="P0", turn_idx=1, tag_prefix="offline")

    failed, submitted = result.audit["bash_audit"]
    assert [failed[_QUEUE_FIELD], submitted[_QUEUE_FIELD]] == [0.75, 0.25]
    assert failed["elapsed_s"] == submitted["elapsed_s"] == 2.0
    assert submitted["submission"] == "accepted" and result.action.name == "withdraw"
    assert _QUEUE_FIELD not in repr(requests)
    assert _QUEUE_FIELD not in repr(shell.seen)


def test_policy_install_and_failed_automatic_replay_keep_wait_in_audit(monkeypatch):
    agent, requests, shell = _agent(
        monkeypatch, arm="S2", benchmark="rhs", seat="hider", waits=[4.0, 7.0],
        chat_replies=[[{"name": "policy", "id": "p", "input": _POLICY_ARGS}], {"action": 0}],
        shell_results=[{"stdout": '{"action":1}'}, {"exit_code": 1, "stderr": "policy error"}],
    )
    installed, = _rhs_turn(agent, 1).audit["bash_audit"]
    replayed, = _rhs_turn(agent, 2).audit["bash_audit"]
    assert (installed["policy_event"], installed[_QUEUE_FIELD]) == ("install", 4.0)
    assert (replayed["policy_event"], replayed[_QUEUE_FIELD]) == ("replay", 7.0)
    assert replayed["exit_code"] == 1 and replayed["submission"] == "rejected"
    assert _QUEUE_FIELD not in repr(requests)
    assert _QUEUE_FIELD not in repr(shell.seen)


def test_without_permit_only_existing_commands_get_zero_wait(monkeypatch):
    agent, _, shell = _agent(
        monkeypatch, arm="C1", benchmark="rhs", seat="hider", waits=None,
        chat_replies=[[_bash("")], [_bash("check")], {"action": 0}], shell_results=[{}],
    )
    entry, = _rhs_turn(agent, 1).audit["bash_audit"]
    assert entry["command"] == "check" and entry[_QUEUE_FIELD] == 0.0
    assert len(shell.seen) == 1


def test_infrastructure_failure_releases_permit_without_a_new_audit_row(monkeypatch):
    agent, _, shell = _agent(
        monkeypatch, arm="C1", benchmark="rhs", seat="hider", waits=[1.25],
        chat_replies=[[_bash("check")]],
        shell_results=[{"sandbox_error": True, "error_message": "Docker unavailable"}],
    )
    with pytest.raises(SandboxInfrastructureError, match="Docker unavailable"):
        _rhs_turn(agent, 1)
    assert not shell.permit.held
    assert agent.workspace.audit == []
