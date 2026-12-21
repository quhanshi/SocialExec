import json
from decimal import Decimal
from unittest.mock import Mock

import pytest

from socialrsi.experiments.active_workspace import ARMS, Study, base, read, summarize
from socialrsi.agents.active_workspace import ACTION, CAPTURE
from socialrsi.experiments import active_workspace, cli
from socialrsi.experiments.workspace_budget import MAX_TOKENS_PER_CALL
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
                   budget_policy=active_workspace.CHAT_POLICY, seat_name="a", visible_messages=visible,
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
        note = {"id": "x", "intent": "verify", "review_after": 4, "watch_entities": ["b"]}
        turn(agent, {"draft": "one", "note": note})
        turn(agent, {"draft": "two"})
        assert ("delivered" in kinds(agent)) == (arm == "U11")
        turn(agent, {"draft": "three"}, visible=[{"seat": "b", "text": "new"}])
        assert ("delivered" in kinds(agent)) == (arm == "U08")


def test_manual_read_cancel_and_invalid_reply():
    agent = make("U08")
    turn(agent, {"draft": "one", "note": {"id": "x", "intent": "verify", "review_after": 2}})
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
        data = {"draft": "public", "program": {"script_path": "own.py", "inputs": ["draft"], "trigger": "before_send"}}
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
        turn(agent, {"draft": "one", "note": {"id": "x", "intent": "verify", "review_after": 5, **data}})
    assert not agent.notes
    calls = [{"id": str(i), "name": "private_list", "input": {}} for i in range(14)]
    out, _ = turn(agent, {}, tools=[{"tool_calls": calls}])
    assert out.budget["tool_calls"] == 12 and out.budget["budget_rejections"] == 2
    assert out.step_limit_fallback and out.budget["model_calls"] == 3


def test_check_timeout_and_version():
    agent = make("U08")
    agent.ws._run_python = Mock(return_value={"ok": False, "timed_out": True})
    write = {"tool_calls": [{"id": "t", "name": "private_write",
                             "input": {"path": "test.py", "content": "# test"}}]}
    turn(agent, {"draft": "one", "program": {"script_path": "test.py", "inputs": ["messages"], "trigger": "inputs_changed"}},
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
        turn(agent, {"draft": str(i), "program": {"script_path": "own.py", "inputs": ["draft"], "trigger": "before_send"}})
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
                              chat_budget_policy=active_workspace.CHAT_POLICY)
    study.configure_scope(task.arm, scope)
    direct = task.arm == "U00"
    replies = ["sent"] if direct else (["plain", "plain"] if malformed else
                                       ['{"draft":"candidate"}', '{"public":"sent","reason":"hidden"}'])

    def call(model, system, messages, **kwargs):
        assert ("with plain text and no tool calls" in system) == direct
        assert kwargs["max_tokens"] == MAX_TOKENS_PER_CALL
        if not direct:
            if kwargs.get("tools"):
                assert '"draft"' in system and '"public"' not in system
                assert "private_register_check" in {t["name"] for t in kwargs["tools"]}
            else:
                assert '"public"' in system and '"draft"' not in system
                assert "Private drafting phase" not in str(messages)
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
    provider = Mock(url="mock", poll_seconds=60, api_key=None)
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


def test_v4_budget_is_shared_by_all_entry_points(monkeypatch):
    study = Study()
    assert study.preview()["run_id"] == "aw_chat_screen288_v4_1214"
    assert study.preview()["model"] == "deepseek-v4.1-flash-1214"
    assert Study(legacy=True).preview()["run_id"] == "aw_chat_screen288_v4"
    assert study.preview()["max_tokens_per_call"] == MAX_TOKENS_PER_CALL
    assert base.DEFAULT_CHAT_POLICY.max_tokens_per_call == MAX_TOKENS_PER_CALL
    assert base.DEFAULT_SANDBOX_POLICY.max_tokens_per_call == MAX_TOKENS_PER_CALL
    assert active_workspace.CHAT_POLICY.max_total_tokens_per_turn == 65536
    preview, check, execute = Mock(), Mock(), Mock(return_value={"state": "paused"})
    monkeypatch.setattr(base, "preview", preview)
    monkeypatch.setattr(base, "check_openings_offline", check)
    monkeypatch.setattr(base, "execute", execute)
    monkeypatch.setattr(study, "freeze", Mock())
    study.check()
    cli.main(["active-workspace", "run", "--max-balance-drop", "1"])
    for entry in (preview, check, execute):
        assert entry.call_args.kwargs["chat_budget_policy"] == active_workspace.CHAT_POLICY


def test_reserve_draft_and_review_after_four_tool_rounds():
    agent = make("U08")
    tool = {"id": "t", "name": "private_list", "input": {}}
    replies = [{"tool_calls": [tool]} for _ in range(4)]
    out, prompts = turn(agent, {"draft": "candidate"}, tools=replies)
    assert out.response["text"] == "sent"
    assert out.budget["model_calls"] == 6 and out.budget["tool_calls"] == 4
    assert [c["stage"] for c in out.call_records] == ["active_draft"] * 4 + [
        "active_draft_finalize", "active_review"]
    assert "Tools are closed" in prompts[-2] and "candidate" in prompts[-1]
    assert not out.step_limit_fallback and agent.log[-1]["reviewed"]


def test_no_tool_phases_do_not_inherit_schemas_or_execute_calls():
    agent = make("U08")
    seen = []
    def call(model, system, messages, tools, **kw):
        seen.append(tools)
        assert kw["max_tokens"] == MAX_TOKENS_PER_CALL
        if len(seen) <= 4:
            assert "private_register_check" in {t["name"] for t in tools}
            out = {"tool_calls": [{"id": "t", "name": "private_list", "input": {}}]}
        else:
            assert tools is None and all(m["role"] == "user" for m in messages)
            if len(seen) == 5:
                out = {"text": '{"draft":"safe"}'}
            else:
                assert '"draft"' not in system and "private_register_check" not in str(messages)
                assert '"program"' not in str(messages) and '"candidate":"safe"' in str(messages)
                out = {"text": '{"public":"bad"}', "tool_calls": [{"name": "private_write"}]}
        return {**out, "usage": {"input_tokens": 10, "output_tokens": 10}}
    result = agent(call_model=call, model="test", system="test", messages=[], tools=base.tools_for("chat_exec"),
                   allowed_tool_names=agent.ws.allowed(), dispatch_tool=lambda *_: '{"ok":true}',
                   budget_policy=active_workspace.CHAT_POLICY, visible_messages=[], seat_name="a",
                   round_no=1, on_step=Mock(), on_tool_event=Mock(), call_kwargs={})
    assert result.response["text"] == "safe" and len(seen) == 6
    assert result.budget["tool_calls"] == 4 and not agent.log[-1]["reviewed"]


def write_call(path, data):
    return {"id": "w", "name": "private_write",
            "input": {"path": path, "content": json.dumps(data) if isinstance(data, dict) else data}}


@pytest.mark.parametrize("arm", ["U01", "U08", "U09", "U10", "U11"])
def test_manual_structured_write_indexed_once_and_recalled_only_with_r(arm):
    agent = make(arm)
    note = {"id": "risk", "intent": "verify before commitment", "review_after": 1}
    write = write_call("aw_KEY.json", note)
    out, _ = turn(agent, {"draft": "candidate", "note": note}, tools=[{"tool_calls": [write]}])
    assert out.budget["tool_calls"] == 1 and kinds(agent).count("note_saved") == 1
    assert "note_unchanged" in kinds(agent)
    assert agent.notes["risk"]["file"] == "aw_KEY.json"
    assert json.loads(out.tool_events[0]["output"])["note_registration"] == "saved"
    _, prompts = turn(agent, {"draft": "later"})
    assert (note["intent"] in prompts[0]) == ("R" in ARMS[arm])


def test_manual_replacement_invalidates_old_file_and_respects_revocation():
    agent = make("U08")
    first = {"id": "first", "intent": "old", "review_after": 2}
    second = {"id": "second", "intent": "new", "review_after": 2}
    turn(agent, {"draft": "one"}, tools=[{"tool_calls": [write_call("item.json", first)]}])
    turn(agent, {"draft": "two"}, tools=[{"tool_calls": [write_call("item.json", second)]}])
    assert set(agent.notes) == {"second"} and "invalidated" in kinds(agent)
    turn(agent, {"draft": "three", "note": {"id": "second", "status": "resolved"}})
    assert "resolved" in kinds(agent) and "delivered" not in kinds(agent)
    turn(agent, {"draft": "four"})
    assert not agent.notes and "delivered" not in kinds(agent)


def test_non_notes_and_failed_writes_cannot_create_registrations():
    agent = make("U08")
    note = {"id": "x", "intent": "candidate", "review_after": 1}
    calls = [write_call("../aw_failed.json", note), write_call("ordinary.json", {"id": "obj"}),
             write_call("aw_bad.json", {**note, "review_after": False}), write_call("calc.py", "# ok")]
    turn(agent, {"draft": "safe"}, tools=[{"tool_calls": calls}])
    assert not agent.notes and agent.program is None
    assert "note_invalid" in kinds(agent)


@pytest.mark.parametrize("arm", ["U01", "U06", "U07", "U08", "U11"])
def test_register_tool_is_metered_and_respects_switches(arm):
    agent = make(arm)
    agent.ws._run_python = Mock(return_value={"ok": True, "stdout": '{"status":"ok"}'})
    program = {"script_path": "calc.py", "inputs": ["draft"], "trigger": "before_send"}
    calls = [write_call("calc.py", "# synthetic"),
             {"name": "private_register_check", "id": "r", "input": program}]
    out, _ = turn(agent, {"draft": "one", "program": program}, tools=[{"tool_calls": calls}])
    assert out.budget["tool_calls"] == 2 + int(arm == "U08")
    assert kinds(agent).count("registered") == 1 and "registration_unchanged" in kinds(agent)
    assert agent.ws._run_python.call_count == int(arm == "U08")
    if arm == "U08":
        payload = agent.ws._run_python.call_args.args[0]
        assert set(payload) == {"private/calc.py", "input.json"}
        assert json.loads(payload["input.json"]) == {"draft": "one"}


@pytest.mark.parametrize("args", [
    {"script_path": "x.py", "inputs": ["messages"]},
    {"script_path": "x.py", "inputs": ["draft"], "trigger": "inputs_changed"},
    {"script_path": "x.py", "inputs": ["absent"], "trigger": "inputs_changed"},
    {"script_path": "absent.py", "inputs": ["messages"], "trigger": "inputs_changed"},
])
def test_registration_rejects_missing_or_inconsistent_declarations(args):
    agent = make("U08")
    agent.ws._write("x.py", "# synthetic")
    calls = [{"name": "private_register_check", "id": "r", "input": args}]
    turn(agent, {"draft": "one"}, tools=[{"tool_calls": calls}])
    assert agent.program is None and "invalid_registration" in kinds(agent)


@pytest.mark.parametrize("draft,response,valid,changed", [
    ("", '{"public":"rescue"}', False, False),
    ("valid", '{"draft":"wrong phase"}', False, False),
    ("valid", '{"public":"<｜｜DSML｜｜ calls>"}', False, False),
    ("valid", '{"public":"valid"}', True, False),
    ("valid", '{"public":"revised"}', True, True),
])
def test_effective_review_denominator(draft, response, valid, changed):
    agent = make("U01")
    turn(agent, {"draft": draft}, reply={"text": response})
    trace = agent.log[-1]
    counts = active_workspace.review_counts(trace)
    assert trace["changed"] == changed and trace["reviewed"] == valid
    assert counts["effective_reviews"] == int(valid) and counts["changed"] == int(changed)
    assert active_workspace.review_rates(counts)["change_rate"] == (int(changed) if valid else None)
