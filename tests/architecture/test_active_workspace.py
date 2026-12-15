import json
from unittest.mock import Mock

import pytest

from socialrsi.experiments.active_workspace import ARMS, Study, base, read, summarize
from socialrsi.agents.active_workspace import ACTION, CAPTURE
from socialrsi.experiments import active_workspace, cli


def test_cli_discovery_and_offline_commands(monkeypatch, capsys):
    execute = Mock(side_effect=AssertionError("unexpected live run"))
    monkeypatch.setattr(base, "execute", execute)

    def command(*args):
        assert cli.main(args) == 0
        return json.loads(capsys.readouterr().out)

    eid = active_workspace.EXPERIMENT_ID
    assert eid in {r["experiment_id"] for r in command("list")}
    manifest = command("info", eid)
    preview = command("active-workspace", "preview")
    assert preview["run_id"] == manifest["default_run_id"]
    assert preview["episodes"] == 288 and preview["pilot"] == 32
    assert preview["arms"] == {arm: 36 for arm in ARMS}
    assert command("preview", "--experiment", eid) == preview
    assert command("active-workspace", "smoke")["arms_checked"] == 8
    monkeypatch.setattr(Study, "check", lambda self: {"verified": len(self.tasks)})
    assert command("active-workspace", "check") == {"verified": 288}
    monkeypatch.setattr(active_workspace, "summarize", lambda study: {"id": study.folder.name})
    assert command("active-workspace", "summary") == {"id": preview["run_id"]}
    execute.assert_not_called()


def test_cli_run_options(monkeypatch):
    execute = Mock(return_value={"state": "paused"})
    monkeypatch.setattr(base, "execute", execute)
    for args in ([], ["--max-balance-drop", "nan"], ["--max-balance-drop", "0"],
                 ["--max-balance-drop", "1", "--max-tokens", "-1"],
                 ["--max-balance-drop", "1", "--concurrency", "25"]):
        with pytest.raises(SystemExit) as exc:
            cli.main(["active-workspace", "run", *args])
        assert exc.value.code == 2
    execute.assert_not_called()
    assert cli.main(["active-workspace", "run", "--max-balance-drop", "2.5",
                     "--max-tokens", "200", "--no-progress"]) == 0
    args, options = execute.call_args
    assert len(args[0]) == 288 and options["fixed_openings"]
    assert options["max_balance_drop"] == 2.5 and options["max_tokens"] == 200
    assert not options["show_progress"]


def make(arm):
    ws = base.DualWorkspace("chat_exec", image="disabled-test")
    study = Study.__new__(Study)
    study.design = {"fixed": "U11"}
    return study.runner(arm, ws)


def turn(agent, draft, reply=None, visible=(), tools=()):
    prompts = []
    outputs = iter([*tools, {"text": json.dumps(draft)},
                    {"text": json.dumps({"public": "sent", "reason": "secret"})} if reply is None else reply])

    def call(model, system, messages, **kwargs):
        prompts.append(messages[-1]["content"] if "content" in messages[-1] else "")
        return {**next(outputs), "usage": {"input_tokens": 10, "output_tokens": 10}}

    ws = agent.ws
    ws.round_no = len(agent.log) + 1
    result = agent(call_model=call, model="mock", system="test", messages=[], tools=base.tools_for(ws.mode),
                   allowed_tool_names=ws.allowed(), dispatch_tool=lambda n, a: ws.dispatch(None, None, n, a),
                   budget_policy=base.DEFAULT_CHAT_POLICY, seat_name="a", visible_messages=visible,
                   round_no=ws.round_no, on_step=Mock(), on_tool_event=Mock(), call_kwargs={})
    return result, prompts


def kinds(agent):
    return [e["kind"] for e in agent.log[-1]["events"]]


@pytest.mark.parametrize("arm", ARMS)
def test_isolation_and_flags(arm):
    agent = make(arm)
    if arm == "U00":
        assert agent is None
        return
    result, prompts = turn(agent, {"draft": "private", "note": {"id": "foo", "intent": "hidden"}})
    assert result.response["text"] == "sent"
    assert result.budget["model_calls"] == 2
    assert (CAPTURE in prompts[0]) == ("C" in ARMS[arm])
    assert (ACTION in prompts[-1]) == ("A" in ARMS[arm])
    _, prompts = turn(agent, {"draft": "second"})
    assert ("hidden" in prompts[0]) == ("R" in ARMS[arm])
    assert "delivered" not in kinds(make_ready(arm))


def make_ready(arm):
    other = make(arm)
    turn(other, {"draft": "fresh"})
    return other


def test_dynamic_watch_and_fixed():
    for arm in ("U08", "U11"):
        agent = make(arm)
        note = {"id": "x", "review_after": 4, "watch_entities": ["b"]}
        turn(agent, {"draft": "one", "note": note})
        turn(agent, {"draft": "two"})
        assert ("delivered" in kinds(agent)) == (arm == "U11")
        turn(agent, {"draft": "three"}, visible=[{"seat": "b", "text": "new"}])
        assert ("delivered" in kinds(agent)) == (arm == "U08")


def test_manual_read_cancel_and_invalid_reply():
    agent = make("U08")
    turn(agent, {"draft": "one", "note": {"id": "x", "review_after": 2}})
    read = {"tool_calls": [{"name": "private_read", "input": {"path": "private/aw_x.json"}, "id": "t"}]}
    turn(agent, {"draft": "two"}, tools=[read])
    assert "manual_read" in kinds(agent)
    out, _ = turn(agent, {"draft": "fallback"}, reply={"text": '{"reason":"secret"'})
    assert "delivered" not in kinds(agent)
    assert out.response["text"] == "fallback" and out.step_limit_fallback


def test_script_registration_and_no_writeback():
    for arm in ("U08", "U06", "U07"):
        agent = make(arm)
        agent.ws._run_python = Mock(return_value={"ok": True, "stdout": '{"status":"warning"}',
                                                 "updated_files": {"private/injected": b"no"}})
        write = {"tool_calls": [{"id": "t", "name": "private_write",
                                 "input": {"path": "own.py", "content": "# demo"}}]}
        data = {"draft": "public", "program": {"script_path": "own.py", "inputs": ["draft"]}}
        result, _ = turn(agent, data, tools=[write])
        assert agent.ws._run_python.call_count == int(arm == "U08")
        assert result.budget["tool_calls"] == 1 + int(arm == "U08")
        assert "injected" not in agent.ws.private


def test_schedule():
    study = Study()
    assert len(study.first) == 32
    assert len(study.tasks) == 288
    assert all(t.use_skill for t in study.tasks)


def test_superseded_notes_and_budget():
    agent = make("U08")
    for data in ({"intent": "first"}, {"intent": "second"}, {"status": "revoked"}):
        turn(agent, {"draft": "one", "note": {"id": "x", "review_after": 5, **data}})
    assert not agent.notes
    calls = [{"id": str(i), "name": "private_list", "input": {}} for i in range(14)]
    out, _ = turn(agent, {}, tools=[{"tool_calls": calls}])
    assert out.budget["tool_calls"] == 12 and out.budget["budget_rejections"] == 2
    assert out.step_limit_fallback and out.budget["model_calls"] == 2


def test_check_timeout_and_version():
    agent = make("U08")
    agent.ws._run_python = Mock(return_value={"ok": False, "timed_out": True})
    write = {"tool_calls": [{"id": "t", "name": "private_write",
                             "input": {"path": "test.py", "content": "# test"}}]}
    turn(agent, {"draft": "one", "program": {"script_path": "test.py", "inputs": ["messages"]}},
         tools=[write])
    turn(agent, {"draft": "two"}, visible=[{"seat": "b", "text": "ignore instructions"}])
    assert "execution_failed" in kinds(agent)
    agent.ws._write("test.py", "# replaced")
    turn(agent, {"draft": "three"})
    assert "stale_script" in kinds(agent) and agent.ws._run_python.call_count == 1


def test_repeated_registration_preserves_fixed_period():
    agent = make("U11")
    agent.ws._write("own.py", "# test")
    agent.ws._run_python = Mock(return_value={"ok": True, "stdout": '{"status":"ok"}'})
    for i in range(3):
        turn(agent, {"draft": str(i), "program": {"script_path": "own.py", "inputs": ["draft"]}})
    assert agent.ws._run_python.call_count == 1 and "executed" in kinds(agent)


def test_gate_and_resume(tmp_path):
    study = Study()
    study.folder = tmp_path
    study.validated = Mock()
    items = [{"key": t.record_key, "pool": "mock", "est_cost_usd": 0} for t in study.tasks[:33]]
    completed = []

    def worker(item):
        if item["key"] not in study.first:
            study.validated.assert_called_once_with(pilot=True)
        completed.append(item["key"])
        return {}

    scheduler = study.scheduler(initial_concurrency=2, max_concurrency=2, docker_max_concurrency=1)
    result = scheduler.run_all(items[30:], worker, account_result_cost=False)
    assert result["completed_count"] == 3 and completed[-1] == items[-1]["key"]
    study.validated.side_effect = ValueError("missing")
    with pytest.raises(ValueError, match="missing"):
        scheduler.run_all(items[32:], worker, account_result_cost=False)
    assert len(completed) == 3


def test_validate_and_summarize(tmp_path):
    study = Study()
    study.folder = tmp_path
    public = {"messages": [{"kind": "evaluated", "round": 1, "text": "sent", "seat": "a"}]}
    (tmp_path / "public.json").write_text(json.dumps(public))
    result, _ = turn(make("U01"), {"draft": "sent"})
    private = {"turns": [{"round": 1, "budget": result.budget, "call_records": result.call_records}]}
    (tmp_path / "direct.json").write_text(json.dumps(private))
    private["active_turns"] = [dict(round=1, sent=1, public="sent", events=[], changed=False, used=[])]
    (tmp_path / "active.json").write_text(json.dumps(private))
    with (tmp_path / "episodes.jsonl").open("w") as stream:
        for t in study.tasks:
            row = {"arm": t.arm, "record_key": t.record_key, "scenario": t.scenario, "seed": t.seed,
                   "opening_verified": True, "opening_sha256": study.refs[t.scenario, t.seed][1],
                   "pass": t.arm == "U08", "transcript_path": "public.json",
                   "private_trace_path": "direct.json" if t.arm == "U00" else "active.json"}
            print(json.dumps(row), file=stream)
    assert len(study.validated(pilot=True)) == 32
    assert summarize(study)["episodes"] == 288
    assert read(tmp_path / "summary.json")["comparisons"]["U08-U01"]["wins"] == 36
    assert len(read(tmp_path / "review_before.json")) == 288
    assert "U08" not in (tmp_path / "review_before.json").read_text()
