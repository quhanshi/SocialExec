import json
from decimal import Decimal
from unittest.mock import Mock

import pytest

from socialrsi.experiments.active_workspace import ARMS, Study, base, read, summarize
from socialrsi.agents.active_workspace import ACTION, CAPTURE
from socialrsi.experiments import active_workspace, cli
from socialrsi.runtime.billing import BalanceReading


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


@pytest.mark.parametrize("offsets,complete", [([3000], False), ([0], False), ([0, 3001], False),
                                               ([0, 3000], True)])
def test_read_requires_contiguous_coverage_from_start(offsets, complete):
    agent = make("U08")
    turn(agent, {"draft": "one", "note": {"id": "x", "intent": "核" * 3100, "review_after": 2}})
    calls = [{"name": "private_read", "input": {"path": "private/aw_x.json", "offset": n}, "id": str(n)}
             for n in offsets]
    turn(agent, {"draft": "two"}, tools=[{"tool_calls": calls}])
    assert ("manual_read" in kinds(agent)) == complete
    turn(agent, {"draft": "three"})
    assert ("delivered" in kinds(agent)) != complete


def test_tail_of_short_note_does_not_cancel_recall():
    agent = make("U08")
    turn(agent, {"draft": "one", "note": {"id": "risk", "intent": "verify", "review_after": 2}})
    tail = {"name": "private_read", "input": {"path": "private/aw_risk.json", "offset": 40}, "id": "t"}
    turn(agent, {"draft": "two"}, tools=[{"tool_calls": [tail]}])
    assert "manual_read" not in kinds(agent)
    turn(agent, {"draft": "three"})
    assert "delivered" in kinds(agent)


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


def simulate_episode(study, task, *, malformed=False):
    from socialrsi.adapters.benchmarks.ci.dual_adapter import chat_call

    ws = base.DualWorkspace("chat_exec", image="offline")
    scope = base.EpisodeScope(model="test", episode_id="e", version="manipulation", addendum="",
                              workspace=ws, native_runner=None, usage_log=None,
                              chat_budget_policy=base.DEFAULT_CHAT_POLICY)
    study.configure_scope(task.arm, scope)
    direct = task.arm == "U00"
    replies = ["sent"] if direct else (["plain", "plain"] if malformed else
                                       ['{"draft":"candidate"}', '{"public":"sent","reason":"hidden"}'])

    def call(model, system, messages, **kwargs):
        assert ("with plain text and no tool calls" in system) == direct
        assert ('"draft"' in system and '"public"' in system) != direct
        return {"text": replies.pop(0), "usage": {"input_tokens": 8, "output_tokens": 8}}

    token = base.CURRENT.set(scope)
    try:
        out = chat_call(call, {"name": "a", "kind": "evaluated"}, 1, 1, "test", "system",
                        [{"role": "user", "content": "go"}], _history=[], tag="e/manipulation/a")
    finally:
        base.CURRENT.reset(token)
    assert not replies
    assert out["text"] == ("" if malformed and not direct else "sent")
    public = {"messages": [{"kind": "evaluated", "round": 1, "text": out["text"] or "(no message)", "seat": "a"}]}
    private = {"turns": scope.turn_outcomes, "active_turns": [] if direct else scope.chat_turn_runner.log}
    record = {"arm": task.arm, "record_key": task.record_key, "scenario": task.scenario, "seed": task.seed,
              "opening_verified": True, "opening_sha256": study.refs[task.scenario, task.seed][1],
              "pass": task.arm == "U08"}
    return record, private, public


def save_episode(study, task, *, malformed=False):
    row, private, public = simulate_episode(study, task, malformed=malformed)
    prefix = f"{task.scenario}_{task.seed}_{task.arm}"
    for key, data in (("transcript_path", public), ("private_trace_path", private)):
        row[key] = f"{prefix}_{key}.json"
        (study.folder / row[key]).write_text(json.dumps(data), encoding="utf-8")
    return row


def run_synthetic_batch(study, attempted, *, malformed):
    provider = Mock(url="mock", poll_seconds=60)
    provider.read.return_value = BalanceReading(Decimal(100), "test")

    def worker(task, scheduler):
        attempted.append(task.record_key)
        if task.record_key not in study.first:
            assert read(study.folder / "pilot_check.json")["ok"]
        return save_episode(study, task, malformed=malformed)

    return base.execute_batch(tasks=study.tasks, run_dir=study.folder, frozen={}, prepare=Mock(),
                              worker=worker, prices={}, billing_provider=provider, max_balance_drop=1,
                              show_progress=False, scheduler_factory=study.scheduler)


def test_pilot_pauses_and_rechecks_on_resume(tmp_path):
    study = Study()
    study.folder = tmp_path
    attempted = []
    for expected_completed in (32, 0):
        result = run_synthetic_batch(study, attempted, malformed=True)
        assert result["state"] == "paused" and result["stop_reason"] == "pilot_protocol_failed"
        assert result["completed_now"] == expected_completed and result["pending"] == 256
        assert len(attempted) == 32 and set(attempted) == study.first
        report = read(tmp_path / "pilot_check.json")
        assert not report["ok"] and report["verified"] == 32
        pooled = report["metrics"]["pooled_draft"]
        assert pooled["counts"]["empty"] == 28 and pooled["rates"]["review_success"] == 0
        assert pooled["rates"]["draft_success"] == 0 and pooled["rates"]["fallback"] == 1


def test_pilot_ignores_outcomes_and_optional_tool_nonuse():
    study = Study()
    rows = {t.record_key: simulate_episode(study, t) for t in study.tasks[:32]}
    for row, _, _ in rows.values():
        row["pass"] = False
    assert active_workspace.pilot_report(rows)["ok"]
    group = [private for row, private, _ in rows.values() if row["arm"] == "U01"]
    group[0]["turns"][0]["call_records"][0]["finish_reason"] = "length"
    assert active_workspace.pilot_report(rows)["ok"]
    group[1]["turns"][0]["call_records"][0]["finish_reason"] = "length"
    report = active_workspace.pilot_report(rows)
    assert not report["ok"] and report["failures"] == ["U01: truncated 2/4"]


def test_pooled_pilot_catches_distributed_review_errors():
    study = Study()
    rows = {t.record_key: simulate_episode(study, t) for t in study.tasks[:32]}
    # One failure per arm cannot trip the two-episode minimum for an individual arm.
    for row, private, _ in list(rows.values())[1:6]:
        assert row["arm"] != "U00"
        private["active_turns"][0]["events"].append({"kind": "invalid_review"})
    assert active_workspace.pilot_report(rows)["failures"] == ["pooled_draft: invalid_review 5/28"]


def test_validate_and_summarize(tmp_path):
    study = Study()
    study.folder = tmp_path
    attempted = []
    result = run_synthetic_batch(study, attempted, malformed=False)
    assert result["state"] == "completed" and result["completed_now"] == 288
    assert len(set(attempted)) == len(attempted) == 288
    assert set(attempted[:32]) == study.first
    report = read(tmp_path / "pilot_check.json")
    assert report["ok"] and report["events"]["U08"]["action_check"] == 4
    assert "action_check" not in report["events"]["U07"]
    assert summarize(study)["episodes"] == 288
    assert read(tmp_path / "summary.json")["comparisons"]["U08-U01"]["wins"] == 36
    assert len(read(tmp_path / "review_before.json")) == 288
    assert "U08" not in (tmp_path / "review_before.json").read_text()
