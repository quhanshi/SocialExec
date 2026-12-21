"""Shared cue control and explicitly delegated decisions. No live model requests."""
import ast
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from socialrsi.adapters.benchmarks.rhs import RepeatedHideSeekAdapter
from socialrsi.adapters.benchmarks.hanabi import HanabiAdapter
from socialrsi.agents.social_tom import build_social_tom_agent, resolve_method_id, SOCIAL_TOM_BUDGET_POLICY
from socialrsi.agents.social_tom.methods import FORECAST_CUE, FORECAST_LIMIT, RESPONSE_CUE
from socialrsi.agents.social_tom.policy import POLICY_RUN, install_command
from socialrsi.experiments import rhs, social_tom_suite
from socialrsi.workspace.shell_backend import ShellExecResult


BODY = "if c['round'] == 3:\n    return None\nreturn {'action': c['round'] % 2}"


def policy(body=BODY):
    return {"name": "policy", "id": "p", "input": {"python": body}}


def model(replies, requests):
    choices = iter(replies)

    def call(model, system, messages, **kwargs):
        requests.append((system, messages, kwargs.get("tools")))
        response = next(choices)
        calls = response if isinstance(response, list) else []
        data = response if isinstance(response, dict) else {"action": response}
        return dict(text="" if calls else json.dumps(data), tool_calls=calls,
                    usage={"input_tokens": 9, "output_tokens": 4}, finish_reason="tool_calls" if calls else "stop")
    return call


class Backend:
    def __init__(self, outputs):
        self.outputs = iter(outputs)
        self.commands = []

    def run(self, command, files, inputs, library):
        self.commands.append((command, json.loads(inputs["context.json"])))
        source, install = install_command(policy()["input"], with_trials="trials.json" in inputs)
        if command == install:
            files["policy.py"] = source
        elif command == "rm policy.py":
            del files["policy.py"]
        output, rc = next(self.outputs)
        return ShellExecResult(command, output, "syntax" if rc else "", rc, False, False, 0.01), files


def start(arm="S2", replies=(), outputs=(), budget=SOCIAL_TOM_BUDGET_POLICY):
    requests = []
    agent = build_social_tom_agent(method_id=arm, benchmark="rhs", episode_key="test", seat_name="hider",
                                   model="scripted", call_model=model(replies, requests), budget_policy=budget)
    if hasattr(agent, "workspace"):
        agent.workspace.backend = Backend(outputs)
    return agent, requests


def turn(agent, n):
    state = SimpleNamespace(history=[dict(round=i,eval_choice=1,opp_choice=1,eval_payoff=-1,q_truth=0.12)
                                     for i in range(1,n)], round_no=n, evaluated_role="hider",
                            cumulative_payoff=1-n, opponent_name="hidden_partner", events=[])
    return agent.decide_turn(adapter=RepeatedHideSeekAdapter(), state=state, seat_name="hider",
                             turn_idx=n, tag_prefix="test")


def test_cue_is_matched_and_optional(monkeypatch):
    sent = {}
    for alias in ("A", "C1", "S0", "S1", "S2"):
        agent, requests = start(alias, [1])
        result = turn(agent, 1)
        assert result.method_alias == alias
        sent[alias], = requests
        assert (RESPONSE_CUE in sent[alias][0]) == alias.startswith("S")
    assert sent["S0"][0] == sent["A"][0] + "\n\n" + RESPONSE_CUE
    assert sent["S1"][0].replace(RESPONSE_CUE + "\n\n", "") == sent["C1"][0]
    assert sent["S0"][2] is None and sent["S1"][2] == sent["C1"][2]
    assert [t["name"] for t in sent["S2"][2]] == ["bash", "policy"]
    assert len({json.dumps(s[1]) for s in sent.values()}) == 1
    for b in ("craft", "enact"):
        with pytest.raises(ValueError):
            resolve_method_id("S0", benchmark=b)
    monkeypatch.setattr(social_tom_suite, "_docker_image_id", lambda _: "offline")
    args = SimpleNamespace(arms=["A","S0","S1","S2"], split="smoke", roles=["hider"], opponents=["WSLS"])
    manifest = rhs.build_manifest(rhs.plan(args))
    assert manifest["paired_units"] == 1
    assert manifest["shell_workspaces"][resolve_method_id("S2")]["policy_tool"]["name"] == "policy"


@pytest.mark.parametrize("arm", ["S5", "S6"])
def test_private_prediction_is_bounded_expires_and_never_becomes_a_move(arm):
    note = "partner may switch\n" + "a" * 300
    agent, req = start(arm, [{"action":1, "_next":note}, 0, {"action":0, "_next": {"bad":True}}])
    one, two, three = [turn(agent, n) for n in range(1,4)]
    assert all(FORECAST_CUE in system and RESPONSE_CUE in system for system, _, _ in req)
    assert all((tools is None) == (arm == "S5") for _, _, tools in req)
    assert one.action.payload == {"action":1} and json.loads(one.raw_text) == one.action.payload
    assert all(t.budget["model_calls"] == 1 for t in (one,two,three))
    assert one.audit["forecast_in"] == three.audit["forecast_in"] == three.audit["forecast_out"] == ""
    assert one.audit["forecast_out"] == two.audit["forecast_in"] == " ".join(note.split())[:FORECAST_LIMIT]
    assert ["partner may switch" in str(r) for r in req] == [False,True,False]
    other, seen = start(arm, [1])
    assert turn(other, 1).audit["forecast_in"] == ""
    assert "partner may switch" not in str(seen)
    assert "hidden_partner" not in str(req)
    with pytest.raises(ValueError, match="seat"):
        agent.forecast.begin([], "another")


@pytest.mark.parametrize("arm", ["S5", "S6"])
def test_only_the_accepted_prediction_survives_format_repair(arm):
    agent, req = start(arm, [{"action":8,"_next":"rejected"}, {"action":0,"_next":"valid note"},1])
    one, two = turn(agent,1),turn(agent,2)
    assert one.repair_attempted and one.action.payload == {"action":0}
    assert one.audit["forecast_out"] == two.audit["forecast_in"] == "valid note"
    assert "rejected" not in str(req) and len(req) == 3


def test_forecast_clipped_between_words_has_no_dangling_separator():
    agent, req = start("S5", [{"action": 1, "_next": "z" * (FORECAST_LIMIT - 1) + " after"}, 0])
    assert turn(agent, 1).audit["forecast_out"] == "z" * (FORECAST_LIMIT - 1)
    assert turn(agent, 2).audit["forecast_in"] == "z" * (FORECAST_LIMIT - 1)


def test_prediction_manifest_and_matching_controls(monkeypatch):
    for alias in ("S0","S4"):
        agent, req = start(alias, [1])
        assert "forecast_in" not in turn(agent, 1).audit
        assert FORECAST_CUE not in str(req)
    for alias in ("S5","S6"):
        for b in ("craft","enact"):
            with pytest.raises(ValueError):
                resolve_method_id(alias, benchmark=b)
    monkeypatch.setattr(social_tom_suite, "_docker_image_id", lambda _: "offline")
    args = SimpleNamespace(arms=["S0","S4","S5","S6"], split="smoke", roles=["hider"], opponents=["WSLS"])
    manifest = rhs.build_manifest(rhs.plan(args))
    ws = manifest["shell_workspaces"]
    assert ws[resolve_method_id("S6")] == ws[resolve_method_id("S4")]
    assert resolve_method_id("S5") not in ws
    assert manifest["method_notes"][resolve_method_id("S6")]["forecast_cue"] == FORECAST_CUE


def test_private_review_pauses_exactly_one_move_and_keeps_s4_unchanged():
    from socialrsi.analysis.social_tom_work import audit_turns

    outputs = [('{"action":1}', 0)] * 19
    agent, req = start("S8", replies=[[policy()], 0, 0], outputs=outputs)
    control, before = start("S4", replies=[[policy()]], outputs=outputs)
    turns = [turn(agent, n) for n in range(1, 20)]
    baseline = [turn(control, n) for n in range(1, 20)]
    assert req[0] == before[0] and len(before) == 1 and len(req) == 3
    assert all(t.action.payload == {"action": 1} for t in baseline)
    assert all("Scheduled review after 8" in str(r[1]) for r in req[1:])
    assert "q_truth" not in str(req) and "hidden_partner" not in str(req)
    assert [n for n, t in enumerate(turns, 1) if t.budget["model_calls"]] == [1, 10, 19]
    assert [n for n, t in enumerate(turns, 1) if t.action.payload == {"action": 0}] == [10, 19]
    for n in (10, 19):
        t = turns[n-1]
        entry, = t.audit["bash_audit"]
        assert entry["submission"] == "review" and entry["automatic_before_review"] == 8
        assert entry["result_delivered"] and not t.audit["program_submitted"]
        assert t.budget["tool_calls"] == t.budget["model_calls"] == 1
    rows = list(audit_turns([{"turn_idx": i, "audit": t.audit} for i, t in enumerate(turns, 1)]))
    assert sum(r["policy_auto_accepted"] for r in rows) == 16
    assert sum(r["policy_reviews"] for r in rows) == sum(r["policy_reviews_delivered"] for r in rows) == 2
    assert sum(r["policy_auto_failures"] for r in rows) == 0


def test_abstention_restarts_review_interval_and_review_can_retire_policy():
    ok = ('{"action":1}', 0)
    remove = {"id": "remove", "name": "bash", "input": {"command": "rm policy.py"}}
    agent, req = start("S8", replies=[[policy()], 0, [remove], 0, 1],
                       outputs=[ok] * 9 + [("null", 0)] + [ok] * 9 + [("", 0)])
    turns = [turn(agent, n) for n in range(1, 21)]
    assert turns[9].audit["bash_audit"][0]["submission"] == "abstain"
    assert "Scheduled review" not in str(req[1])
    assert turns[18].audit["bash_audit"][0]["submission"] == "review"
    assert turns[19].audit["bash_audit"] == [] and "policy.py" not in agent.workspace.files


def test_review_may_install_an_action_and_restart_automation():
    agent, req = start("S8", replies=[[policy()], [policy()]],
                       outputs=[('{"action":1}', 0)] * 10 + [('{"action":0}', 0)] * 2)
    turns = [turn(agent, n) for n in range(1, 12)]
    assert len(req) == 2
    assert [e["submission"] for e in turns[9].audit["bash_audit"]] == ["review", "accepted"]
    assert all(t.action.payload == {"action": 0} for t in turns[9:])
    assert turns[10].budget["model_calls"] == 0


def test_replay_is_fresh_private_and_spends_no_llm_calls():
    agent, requests = start(replies=[[policy()],0],
                            outputs=[('{"action":1}',0),('{"action":0}',0),("null",0),('{"action":0}',0)])
    first, second, third, fourth = [turn(agent, n) for n in range(1,5)]
    assert len(requests) == 2
    assert first.action.name == "choose_1" and first.budget["model_calls"] == 1
    assert first.audit["bash_audit"][0]["policy_event"] == "install"
    assert second.action.name == "choose_0" and second.budget["tool_calls"] == 1
    assert second.budget["model_calls"] == second.budget["total_tokens"] == 0
    assert second.call_records == [] and second.audit["bash_summary"]["cross_turn_script_reuse"]
    assert second.audit["bash_audit"][0]["policy_event"] == "replay"
    assert third.audit["bash_audit"][0]["submission"] == "abstain"
    assert "returned None" in str(requests[-1])
    assert third.audit["bash_audit"][0]["result_delivered"]
    assert not second.audit["bash_audit"][0]["result_delivered"]
    assert not third.audit["program_submitted"] and fourth.audit["program_submitted"]
    assert fourth.budget["model_calls"] == 0
    commands = agent.workspace.backend.commands
    assert all(c[0] == POLICY_RUN for c in commands[1:])
    assert [len(c["round_history"]) for _, c in commands] == [0,1,2,3]
    assert "q_truth" not in str(commands) and "hidden_partner" not in str(requests)
    other, _ = start(replies=[1])
    assert turn(other, 1).audit["bash_audit"] == []


@pytest.mark.parametrize("arm,receipt", [("S2", "null"), ("S4", '"counterexample"')])
def test_stop_replay_via_regular_bash(arm, receipt):
    remove = {"id": "remove", "name": "bash", "input": {"command": "rm policy.py"}}
    agent, req = start(arm, replies=[[policy()], [remove], 0, 1],
                       outputs=[('{"action":1}', 0), (receipt, 0), ("", 0)])
    turn(agent, 1)
    result = turn(agent, 2)
    assert "rm policy.py" in str(req[1][1])
    assert result.audit["bash_audit"][-1]["deleted"] == ["policy.py"]
    assert "policy.py" not in agent.workspace.files
    final = turn(agent, 3)
    assert final.budget["tool_calls"] == 0 and final.audit["bash_audit"] == []


@pytest.mark.parametrize("invalid", [('{"action":2}',0),("bad",0),("null",1),('{"action":1}\n{}',0)])
def test_invalid_policy_pauses_and_restores_model_control(invalid):
    agent, req = start(replies=[[policy()],1,0], outputs=[('{"action":1}',0),invalid])
    turn(agent, 1)
    second = turn(agent, 2)
    assert second.audit["bash_audit"][0]["submission"] == "rejected"
    assert "Policy paused" in str(req[-1])
    assert second.action.name == "choose_1"
    assert turn(agent, 3).audit["bash_audit"] == []


def test_replay_respects_budget_and_edited_file():
    limited = replace(SOCIAL_TOM_BUDGET_POLICY, max_tool_calls_per_turn=1)
    agent, req = start(replies=[[policy()],1,0], outputs=[('{"action":1}',0),("null",0)], budget=limited)
    turn(agent, 1)
    second = turn(agent, 2)
    assert second.budget["tool_calls"] == 1 and req[-1][2] is None
    agent.workspace.files["policy.py"] = b"edited"
    assert not turn(agent, 3).audit["bash_audit"]


def test_deepseek_text_closing_contains_one_copy_of_scheduled_feedback():
    budget = replace(SOCIAL_TOM_BUDGET_POLICY, max_tool_calls_per_turn=2)
    bash = {"name": "bash", "id": "b", "input": {"command": "pwd"}}
    agent, req = start(replies=[[policy()], [bash], 1],
                       outputs=[('{"action":1}', 0), ("null", 0), ("bash feedback", 0)], budget=budget)
    agent.model = "deepseek-scripted"
    turn(agent, 1)
    t = turn(agent, 2)
    assert req[-1][2] is None
    assert str(req[-1][1]).count("Policy returned None") == 1
    assert str(req[-1][1]).count("bash feedback") == 1
    assert all(a["result_delivered"] for a in t.audit["bash_audit"])


def test_parallel_policy_and_bash_does_not_install():
    bash = {"name": "bash", "id": "b", "input": {"command": "pwd"}}
    agent, req = start(replies=[[policy(),bash],1,0], outputs=[("/work",0)])
    first = turn(agent, 1)
    assert "Call policy alone" in str(req[-1])
    assert first.budget["tool_calls"] == 2 and len(first.audit["bash_audit"]) == 1
    assert not turn(agent, 2).audit["bash_audit"]


@pytest.mark.parametrize("code", [
    "def choose(c):\n    return {'action': c['round_no'] % 2}",
    "import math\n\ndef choose(c):\n    return {'action': int(math.sqrt(1))}",
    BODY,
    "# A local helper belongs inside the body.\ndef helper(x): return x\nreturn helper(None)",
])
def test_policy_wraps_body_only_once(code):
    source, cmd = install_command({"python": code})
    tree = ast.parse(source)
    (choose,) = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "choose"]
    assert any(isinstance(node, ast.Return) for node in choose.body)
    assert source.decode() in cmd and cmd.endswith(POLICY_RUN)


@pytest.mark.parametrize("bad", ["", "def choose(c):", "print(c)"])
def test_failed_replacement_disables_stale_policy(bad):
    agent, requests = start(replies=[[policy()], [policy(bad)], 1, 0],
                            outputs=[('{"action":1}', 0), ("null", 0)])
    turn(agent, 1)
    result = turn(agent, 2)
    assert result.audit["policy_rejections"] == ["invalid_source"]
    assert "Policy paused" in str(requests[-1]) and result.budget["tool_calls"] == 2
    third = turn(agent, 3)
    assert third.action.name == "choose_0" and not third.audit["bash_audit"]


def test_transport_retry_is_part_of_resume_identity(monkeypatch):
    from socialrsi.runtime.controller import frozen_with_transport
    monkeypatch.setenv("SOCIALEXEC_STREAM", "1")
    monkeypatch.delenv("SOCIALEXEC_RETRY_STREAM_DISCONNECT", raising=False)
    previous = frozen_with_transport({})
    assert previous == {"transport_streaming": True}
    monkeypatch.setenv("SOCIALEXEC_RETRY_STREAM_DISCONNECT", "1")
    opted_in = frozen_with_transport(previous)
    assert opted_in["transport_retry_stream_disconnect"]
    assert frozen_with_transport(opted_in) == opted_in
    monkeypatch.delenv("SOCIALEXEC_RETRY_STREAM_DISCONNECT")
    assert frozen_with_transport(opted_in) == previous


def test_response_text_preview_matches_native_text():
    from socialrsi.experiments import ct, hanabi
    for name, module in (("ct", ct), ("hanabi", hanabi), ("rhs", rhs)):
        def preview(arm):
            args = SimpleNamespace(**{name + "_cmd": "preview"}, arms=[arm], split="screen",
                                   limit=1, export_manifest=None)
            return module.dispatch(args)["estimated_requests_heuristic"]
        assert preview("S0") == preview("A")


@pytest.mark.parametrize("clue", [{"action_type": "REVEAL_COLOR", "color": "G"},
                                  {"action_type": "REVEAL_RANK", "rank": 1}])
def test_malformed_hint_offsets_are_repairable(monkeypatch, clue):
    adapter = HanabiAdapter()
    view = SimpleNamespace(extra_visible={"legal_moves": [dict(clue, target_offset=1)]})
    monkeypatch.setattr(adapter, "seat_view", lambda *a: view)
    for bad in (None, True, "bad", "1", 1.9):
        action, _, reason = adapter.parse_action(None, "P0", json.dumps(dict(clue, target_offset=bad)))
        assert action is None and reason == "schema_error"
    for candidate in (clue, dict(clue, target_offset=1)):
        assert adapter.parse_action(None, "P0", json.dumps(candidate))[0] is not None

