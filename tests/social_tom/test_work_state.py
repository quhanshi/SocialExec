"""Offline checks for optional C1/C2 prompts, seat-local continuity and freshness."""
import json
from types import SimpleNamespace

import pytest

from socialrsi.adapters.benchmarks.rhs import RepeatedHideSeekAdapter
from socialrsi.agents.social_tom import build_social_tom_agent, resolve_method_id
from socialrsi.agents.social_tom.workspace_c import MAX_WORK_STATE_CHARS, _work_state
from socialrsi.experiments import ct, hanabi, rhs, social_tom_suite
from socialrsi.workspace.shell import BASH_TOOL, ShellWorkspace
from socialrsi.workspace.shell_backend import ShellExecResult


@pytest.mark.parametrize("experiment", [rhs, ct, hanabi])
def test_compact_arms_preserve_c_inputs_and_defaults(experiment, monkeypatch):
    monkeypatch.setattr(social_tom_suite, "_docker_image_id", lambda image: "offline")
    if experiment is hanabi:
        monkeypatch.setattr(hanabi, "hle_image_id", lambda image: "offline")
    args = SimpleNamespace(split="smoke", limit=1, roles=["seeker"], seats=["P0"],
                           opponents=["WSLS" if experiment is rhs else "ToM0"], partners=["hle_simple"])
    assert not {ep.arm_alias for ep in experiment.plan(args)} & {"C1", "C2"}
    args.arms = ["C", "C1", "C2"]
    episodes = experiment.plan(args)
    assert len({ep.pair_key for ep in episodes}) == 1
    manifest = experiment.build_manifest(episodes)
    c, c1, c2 = (manifest["shell_workspaces"][resolve_method_id(a)] for a in args.arms)
    assert c["tool"] == BASH_TOOL and "README" in c["tool"]["description"]
    assert c1 == c2 and c1["library_sha256"] == c["library_sha256"]
    assert c1["tool"]["input_schema"] == c["tool"]["input_schema"]
    assert c1["max_calls"] == c["max_calls"]
    assert "README" not in c1["tool"]["description"]
    for other in ("enact", "craft"):
        for arm in ("C1", "C2"):
            with pytest.raises(ValueError):
                resolve_method_id(arm, benchmark=other)


SCRIPT = b"from w import context as c\nprint(len(c['round_history']))\n"
RUN = "python check.py"
WRITE_RUN = "cat > check.py <<'PY'\n" + SCRIPT.decode() + "PY\n" + RUN


class FakeBackend:
    """Simulate snapshots only. No execution of commands or model code."""

    def __init__(self):
        self.contexts = []

    def run(self, command, files, inputs, library):
        self.contexts.append(json.loads(inputs["context.json"]))
        if command == WRITE_RUN:
            files["check.py"] = SCRIPT
            files["note.txt"] = b"check transitions"
        if command == "edit":
            files["check.py"] = b"new contents"
        if command == "delete":
            del files["check.py"]
        result = ShellExecResult(command, "OLD DECISION", "", 0, False, False, 1)
        return result, files


@pytest.mark.parametrize("arm", ["C1", "C2"])
def test_rhs_reuse_has_visible_history_only_and_no_automatic_calls(arm):
    replies = iter([WRITE_RUN, None, RUN, None, None])
    requests = []

    def model(model, system, messages, **kwargs):
        requests.append((system, messages[-1]))
        cmd = next(replies)
        return dict(text="" if cmd else '{"action":0}', usage={"input_tokens": 4, "output_tokens": 2},
                    finish_reason="tool_calls" if cmd else "stop",
                    tool_calls=[dict(id="one", name="bash", input={"command": cmd})] if cmd else [])

    adapter = RepeatedHideSeekAdapter()
    state = SimpleNamespace(history=[], round_no=1, evaluated_role="seeker", cumulative_payoff=0,
                            opponent_name="hidden", events=[{"q_truth": 0.92}])
    agent = build_social_tom_agent(method_id=arm, benchmark="rhs", episode_key="one", seat_name="seeker",
                                   call_model=model, model="scripted")
    backend = agent.workspace.backend = FakeBackend()
    turns = []
    for turn in (1, 2, 3):
        result = agent.decide_turn(adapter=adapter, state=state, seat_name="seeker", turn_idx=turn, tag_prefix="test")
        assert result.budget["model_calls"] == (2 if turn < 3 else 1)
        assert result.action.name == "choose_0"
        turns.append(result.audit)
        state.history.append(dict(round=turn, eval_choice=0, opp_choice=1, eval_payoff=-1, q_truth=0.92))
        state.round_no += 1
        state.cumulative_payoff -= 1
    assert len(backend.contexts) == 2
    assert backend.contexts[0]["round_history"] == []
    assert backend.contexts[1]["round_history"] == [dict(round=1, my_choice=0, opponent_choice=1, my_payoff=-1)]
    assert "hidden" not in str(requests) and "q_truth" not in str(requests)
    assert turns[1]["bash_summary"]["cross_turn_script_reuse"]
    system, msg = requests[2]
    assert "from w import context as c" in system and "c['round_history']" in system
    assert "already shows" in system and "README" not in system
    assert "OLD DECISION" not in msg["content"]
    for text in (RUN, "check transitions"):
        assert text not in system
        assert (text in msg["content"]) == (arm == "C2")
        assert (text in turns[1]["workspace_hint"]) == (arm == "C2")
    assert "check transitions" not in str(requests[0])


def _workspace(episode="one", seat="seeker"):
    ws = ShellWorkspace(episode=episode, seat=seat, compact=True, backend=FakeBackend())
    ws.begin_turn(context={"seat": seat, "round": 1}, history=[], events=[])
    return ws


@pytest.mark.parametrize("later", ["edit", "delete", "warning", "timed_out", "truncated", "exit_code", "self_edit"])
def test_changed_or_failed_script_is_not_suggested(later):
    ws = _workspace()
    ws.dispatch("bash", {"command": WRITE_RUN})
    assert json.loads(_work_state(ws))["last_successful_script"] == {"command": RUN, "decision": 1}
    ws.dispatch("bash", {"command": later if later in {"edit", "delete"} else RUN})
    if later == "self_edit":
        ws.audit[-1]["changed"] = {"check.py": "new"}
    elif later not in {"edit", "delete"}:
        ws.audit[-1][later] = 1
    assert "last_successful_script" not in json.loads(_work_state(ws))


def test_write_and_run_from_explicit_workspace_root():
    ws = _workspace()
    ws.dispatch("bash", {"command": WRITE_RUN})
    ws.audit[-1]["command"] = "cd /work && " + WRITE_RUN
    assert json.loads(_work_state(ws))["last_successful_script"] == {"command": RUN, "decision": 1}
    ws.audit[-1]["command"] = "cd /tmp && " + WRITE_RUN
    assert "last_successful_script" not in json.loads(_work_state(ws))


def test_private_summary_bounded_deterministic_and_isolated():
    ws = _workspace()
    ws.dispatch("bash", {"command": WRITE_RUN})
    ws.files["note.txt"] = b'"' * 900 + b"tail"
    for i in reversed(range(30)):
        ws.files[f"{i:045d}.py"] = b""
    text = _work_state(ws)
    assert len(text) <= MAX_WORK_STATE_CHARS
    assert json.loads(text)["prior_note"] == '"' * 160
    assert "tail" not in text and "OLD DECISION" not in text
    ws.files = dict(reversed(list(ws.files.items())))
    assert _work_state(ws) == text
    assert _work_state(_workspace(episode="two")) == _work_state(_workspace(seat="hider")) == ""
    with pytest.raises(ValueError):
        ws.begin_turn(context={"seat": "hider", "round": 2}, history=[], events=[])
