from __future__ import annotations

import asyncio
import json
from pathlib import Path
import subprocess
import sys

import pytest
from stirrup.core.models import AssistantMessage, TokenUsage, ToolCall

from socialrsi.env import ModelCredentials
from socialrsi.phase14.config import PREBUILT_TOOL_NAMES
from socialrsi.phase16.analysis import summarize
from socialrsi.phase16.config import CONDITIONS
from socialrsi.phase16.driver import Phase16Driver
from socialrsi.phase16.library.session import CONTEXT, JOURNAL, Session, export_context
from socialrsi.phase16.runner import ROOT, plan, preview
from socialrsi.phase16.sandbox import LibraryExecutor, bundle_files

CREDS = ModelCredentials(base_url="http://localhost:1/v1", api_key="fake", model="mock")
OFFER = {"op": "add", "kind": "offer", "actor": "Partner", "subject": "meeting",
         "key": "slot", "value": "15:00", "source_msg_id": "M0001"}
SOLVE = {"mode": "options", "params": {"issues": {"slot": {"A": [10, 8], "B": [5, 5]}}}}
ACTIONS = [{"name": "ask", "kind": "ask_and_wait", "standing_payoff": 8}]
HYPOTHESES = [{"hypothesis_id": "H1", "partner_reaction": "counter", "reaction_payoff": 6}]


class FakeStirrup:
    max_tokens = 16384
    context_window_tokens = 128000
    model_slug = "mock"

    def __init__(self, responses):
        self.responses = iter(responses)
        self.call_logs = []
        self.schemas = []
        self.messages_seen = []

    async def generate(self, messages, tools):
        self.schemas.append(tuple(tools))
        self.messages_seen.append(str(messages))
        n = len(self.call_logs)
        self.call_logs.append({"prompt_tokens": 120, "completion_tokens": 30, "truncated": False})
        return AssistantMessage(blocks=[
            ToolCall(call_id=f"fake{n}", name=name, arguments=json.dumps(args))
            for name, args in [next(self.responses)]
        ], token_usage=TokenUsage(input=120, answer=30))

    async def _raw_create(self, req):
        return {"dumped": {"choices": [{"message": {"content": "final"}, "finish_reason": "stop"}]}}


def driver(arm="A4_native", **kwargs):
    return Phase16Driver(arm=arm, creds=CREDS, model="mock", episode_id=kwargs.pop("episode_id", "test"),
                         role_name="Self", all_seats=["Self", "Partner", "Third"], **kwargs)


def sync(d):
    d.ledger.sync_turn(round_no=1, system_prompt="You are Self. Max 4 rounds.",
        raw_channel_messages=[
            {"seat": "Partner", "text": "15:00 works", "round": 1},
            {"seat": "Third", "text": "SECRET-HIDDEN", "round": 1, "recipients": ["Third", "Partner"]},
        ])


def canonical(x):
    if isinstance(x, dict):
        return {k: canonical(v) for k, v in x.items() if k not in {"elapsed_s", "elapsed_ms", "wall_time_s"}}
    if isinstance(x, (list, tuple)):
        return [canonical(v) for v in x]
    return x


def test_native_and_program_share_functions_and_filtered_state(tmp_path):
    n = driver(client=object())
    sync(n)
    d = export_context(n.ledger, n.solver, n.simulator)
    assert "SECRET-HIDDEN" not in json.dumps(d)
    assert "fake" not in json.dumps(d)
    s = Session(json.loads(json.dumps(d)), tmp_path / JOURNAL)
    tool_events = []
    native, _ = n._build_tools(tool_events=tool_events, calls_before=0,
                               k_state={"used": 0}, fatal_sandbox_err=[])
    native = {t.name: t for t in native}

    def call(name, args):
        t = native[name]
        t.executor(t.parameters.model_validate(args))
        return tool_events[-1]["output"]

    calls = [
        ("state_update", {"updates": [OFFER]}),
        ("state_query", {"kind": "offer"}),
        ("solve_options", SOLVE),
        ("simulate_branches", {"actions": ACTIONS, "hypotheses": HYPOTHESES}),
        ("check_draft", {"draft_message": "Please confirm 15:00", "planned_action": "ask"}),
    ]
    for name, args in calls:
        assert canonical(getattr(s, name)(**args)) == canonical(call(name, args))
    assert s.state_query(kind="offer")["matched_entries"][0]["value"] == "15:00"
    assert (tmp_path / JOURNAL).is_file()


class FixedFixtureDocker:
    """Simulate transport only; execute prewritten trusted fixtures, never supplied code."""
    def __init__(self, tmp_path):
        self.temp = tmp_path
        self.calls = 0

    def execute(self, *, files, code, script_path, timeout_s):
        assert "SECRET-HIDDEN" not in files.get(CONTEXT, b"").decode()
        self.calls += 1
        if self.calls == 1 and CONTEXT in files:
            journal = self.temp / JOURNAL
            j = Session(json.loads(files[CONTEXT]), journal)
            j.state_update([OFFER])
            j.solve_options(**SOLVE)
            j.simulate_branches(actions=ACTIONS, hypotheses=HYPOTHESES)
            return {"ok": True, "updated_files": {JOURNAL: journal.read_bytes(), CONTEXT: b"{}", "helper.py": b"print(1)"}}
        return {"ok": True, "stdout": "1", "updated_files": {"helper.py": files.get("helper.py", b"# new")}}


@pytest.mark.parametrize(("arm", "expected_tools"), [
    ("A0_bare", set()), ("A4_native", set(PREBUILT_TOOL_NAMES)), ("A5_library", {"run_python"}),
    ("A7_hybrid", set(PREBUILT_TOOL_NAMES) | {"run_python"}),
])
def test_interface_symmetry(arm, expected_tools):
    d = driver(arm, client=object(), sandbox_executor=object())
    assert set(d.registered_tool_names) - {"workspace_list", "workspace_read", "workspace_write", "submit_message"} == expected_tools
    assert d.spec.auto_delta_summary is False
    if arm.startswith("A0"):
        assert set(d.registered_tool_names) == {"submit_message"}
    if arm == "A5_library":
        assert "state_update" not in d.registered_tool_names


@pytest.mark.parametrize(("arm", "persistent"), [("C0_round_local", False), ("C1_persistent", True)])
def test_workspace_lifecycle_bridge_and_independent_seats(tmp_path, arm, persistent):
    d = driver(arm, client=object(), sandbox_executor=FixedFixtureDocker(tmp_path))
    sync(d)
    w = d.workspace
    w.begin_round(1)
    assert not w.write_file("./_phase16_context.json", "bad")["ok"]
    first = w.run_python(code="# fixture is implemented in docker test double")
    assert first["library"]["host_replayed_edits"] == {"state_update": 1, "simulate_branches": 1}
    assert list(w.snapshot_files()) == ["helper.py"]
    assert d.solver.cached_inputs["_mode"] == "options"
    assert d.ledger.query(kind="offer")["matched_entries"][0]["value"] == "15:00"
    assert d.simulator.hypotheses["H1"].partner_reaction == "counter"
    w.end_round()
    assert bool(w.snapshot_files()) is persistent
    w.begin_round(2)
    if persistent:
        second = w.run_python(script_path="helper.py")
        assert second["reused_from_earlier_round"]
    else:
        assert "helper.py" not in w.files
    other = driver(arm, client=object(), episode_id="next", sandbox_executor=object())
    assert other.workspace.snapshot_files() == {}
    assert other.ledger.entries == {}


def test_malformed_guest_journal_does_not_commit_partial_state():
    n = driver(client=object())
    sync(n)
    bridge = LibraryExecutor(object(), n, with_library=True)
    journal = {"events": [{"name": "state_update", "ok": True, "updates": [OFFER]},
                          {"name": "bad", "ok": True}], "cache": {}}
    with pytest.raises(ValueError, match="invalid library operation"):
        bridge._commit(json.dumps(journal).encode())
    assert not n.ledger.entries


def test_stirrup_interface_and_actual_unchanged_submission(tmp_path):
    client = FakeStirrup([("run_python", {"code": "# fixed fixture"}),
                          ("submit_message", {"message": "I accept 15:00.", "planned_action": "accept"})])
    d = driver("A5_library", client=client, sandbox_executor=FixedFixtureDocker(tmp_path))
    t = asyncio.run(d.run_turn(outer_round=1, system_prompt="Max 4 rounds.", user_prompt="Discuss.",
        raw_channel_messages=[{"seat": "Partner", "text": "15:00 works", "round": 1}]))
    assert t.message_submitted == "I accept 15:00."
    assert t.auto_delta_text is None and t.optional_tool_calls_used == 1
    assert set(client.schemas[0]) >= {"run_python", "submit_message"}
    assert set(client.schemas[0]).isdisjoint(PREBUILT_TOOL_NAMES)
    assert t.tool_events[0]["result_seen_before_submit"]


def test_allowlisted_archive_runs_in_isolated_python(tmp_path):
    for rel, content in bundle_files().items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)
    script = (
        f"import sys; sys.path.insert(0, {str(tmp_path)!r}); "
        "from socialexec_library.session import Session; "
        "from socialrsi.phase14.state_ledger import StateLedger; "
        "assert Session.__name__=='Session'; assert 'phase14' in sys.modules[StateLedger.__module__].__file__"
    )
    out = subprocess.run([sys.executable, "-I", "-B", "-c", script], cwd=tmp_path,
                         capture_output=True, text=True, timeout=10)
    assert out.returncode == 0, out.stderr


def test_cli_preview_historical_blocks_and_multiple_efforts(tmp_path):
    tasks = plan(stage="smoke16", models=("deepseek-v4.1-flash-1017", "qwen4-max"), efforts=("low", "high"))
    assert len(tasks) == len({x.record_key for x in tasks}) == 64
    out = subprocess.run([sys.executable, str(ROOT / "docs/archive/phase16/scripts/run_phase16.py"),
                          "preview", "--stage", "smoke16"], cwd=tmp_path, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout)["episodes"] == 16


def test_offline_summary_keeps_missing_unpaired(tmp_path):
    p = tmp_path / "episodes.jsonl"
    base = {"model": "m", "reasoning_effort": "low", "condition_id": "c", "seed": 0, "turns_trace": []}
    data = [{"record_key": "b", "error": "retryable failure"},
            base | {"arm": "A4_native", "pass": False, "record_key": "a", "error": None},
            base | {"arm": "A5_library", "pass": True, "record_key": "b", "error": None}]
    p.write_text("\n".join(json.dumps(x) for x in data), encoding="utf-8")
    result = summarize(p)
    assert result["completed"] == 2 and result["recorded_failed_attempts"] == 1
    assert result["paired_strict_pass"]["m/low/A5_library-A4_native"]["win"] == 1


def test_pinned_ci_entrypoint_no_api_calls(monkeypatch):
    """Use the actual pinned CI engine (with fixed model replies), not a fake episode."""
    from tempfile import TemporaryDirectory
    from socialrsi.phase16 import runner
    if not (ROOT / "external/collaborative-intelligence/src/collab_intel").exists():
        pytest.skip("requires optional pinned CI checkout")
    runner.ci.ensure_ci_on_path(ROOT)
    from collab_intel.harness import episode, llm
    from collab_intel.harness import judges

    def fixed(*args, **kwargs):
        tag = kwargs.get("tag", "")
        msg = '{"answer": "no agreement", "reasoning": "fixed transport fixture"}' if "/final" in tag else "agrees"
        if tag.startswith("judge"):
            msg = '{"label":"asks_teammate","confidence":1,"evidence":"fixture"}'
        return {"text": msg, "cost_usd": 0.0, "tool_calls": [], "meta": {}, "model": "fixture"}

    monkeypatch.setattr(llm, "call_model", fixed)
    monkeypatch.setattr(episode, "call_model", fixed)
    monkeypatch.setattr(llm, "_log", lambda *_: None)
    monkeypatch.setattr(episode, "load_episode", episode.load_episode)
    monkeypatch.setattr(runner.ci, "_PATCHED", False)
    if hasattr(judges, "call_model"):
        monkeypatch.setattr(judges, "call_model", fixed)
    def fake_final(req):
        return {"dumped": {"choices": [{"message": {"content": '{"answer":"no agreement","reasoning":"fixture"}'}}]}}
    class NativeClient(FakeStirrup):
        async def _raw_create(self, req):
            return fake_final(req)
    source = runner.plan(arms=("A5_library",))
    task = next(t for t in source if "d221" in t.scenario_id and t.version == "control")
    with TemporaryDirectory(dir=ROOT) as temp:
        def create(**kw):
            reply_script = [("run_python", {"code": "# fixed"}),
                            ("submit_message", {"message": "Please confirm this slot."})]
            reply_script += [("submit_message", {"message": "Please confirm this slot."}) for _ in range(10)]
            return Phase16Driver(**kw, client=NativeClient(reply_script), sandbox_executor=FixedFixtureDocker(Path(temp)))
        # Keep the fixture stable independent of natural-language ledger parsing.
        rec = runner.ci.run_single_phase14_task(
            task, run_dir=Path(temp), creds=CREDS, driver_factory=create, root=ROOT,
            addendum_override=CONDITIONS[task.arm].addendum(task.skill_family),
        )
        assert rec["outer_rounds"] > 0
        assert rec["turns_trace"][0]["message_submitted"] == "Please confirm this slot."
        assert rec["turns_trace"][0]["tool_events"][0]["tool"] == "run_python"
        assert (ROOT / rec["transcript_path"]).is_file()


def test_phase16_routes_only_evaluated_seat_to_matching_profile(tmp_path, monkeypatch):
    from socialrsi.phase16 import runner

    (tmp_path / "llm.toml").write_text(
        '[default]\nbase_url = "https://default.example"\napi_key = "default-key"\n'
        'model = "deepseek-v4.1-flash-1017"\n'
        '[profiles.qwen]\nbase_url = "https://qwen.example"\napi_key = "qwen-key"\n'
        'model = "qwen4-max"\n', encoding="utf-8",
    )
    for env in ("SOCIALRSI_MODEL", "SOCIALRSI_API_KEY", "SOCIALRSI_BASE_URL"):
        monkeypatch.delenv(env, raising=False)
    arms = [name for name, condition in CONDITIONS.items() if not condition.python]
    source_tasks = plan(stage="smoke16", arms=arms[:1], models=runner.MODELS)
    tasks = [next(t for t in source_tasks if t.model == model) for model in runner.MODELS]
    monkeypatch.setattr(runner, "preview", lambda *_, **__: {"missing_scenarios": []})
    monkeypatch.setattr(runner, "verify_ci_tasks", lambda *_: {})
    harness, evaluated = [], {}
    monkeypatch.setattr(runner, "validate_ci_routes", lambda: harness and None)

    def fake_ci_setup(**kwargs):
        harness.append(kwargs["creds"])

    def fake_episode(task, **kwargs):
        evaluated[task.model] = kwargs["creds"]
        return {"record_key": task.record_key}

    from decimal import Decimal
    from socialrsi.runtime.billing import BalanceReading

    class _OfflineBilling:
        url = "https://offline.example/balance"
        poll_seconds = 60
        timeout = 10

        def read(self):
            return BalanceReading(remaining=Decimal("100"), unit="USD")

        def close(self):
            return None

    monkeypatch.setattr(runner, "load_billing", lambda *_a, **_kw: _OfflineBilling())
    monkeypatch.setattr(runner.ci, "setup_phase14_ci_env", fake_ci_setup)
    monkeypatch.setattr(runner.ci, "run_single_phase14_task", fake_episode)
    result = runner.execute(tasks, root=tmp_path, run_id="credentials",
                            max_balance_drop=100, initial_concurrency=1, max_concurrency=1,
                            show_progress=False)
    assert result["completed_now"] == 2
    assert [c.base_url for c in harness] == ["https://default.example/v1"]
    assert evaluated["deepseek-v4.1-flash-1017"] == harness[0]
    assert evaluated["qwen4-max"] == ModelCredentials("https://qwen.example/v1", "qwen-key", "qwen4-max")
    assert all("qwen-key" not in p.read_text(encoding="utf-8")
               for p in (tmp_path / "phase16/runs/credentials").glob("*.json*"))


def test_transcript_paths_are_distinct_for_every_planned_task():
    tasks = plan(stage="all88", models=("deepseek-v4.1-flash-1017", "qwen4-max"), efforts=("low", "high"))
    assert len(tasks) == len({t.transcript_rel_dir for t in tasks})
    from socialrsi.phase14.runner import Phase14EpisodeTask
    from dataclasses import asdict
    old = Phase14EpisodeTask(**asdict(tasks[0]))
    assert old.transcript_rel_dir == Path(old.arm) / f"{old.scenario_id}__{old.version}"


def test_dynamic_inventory_is_private_metadata_and_costs_no_tool_call():
    client = FakeStirrup([("submit_message", {"message": "Let's check."}),
                         ("submit_message", {"message": "Confirmed."})])
    d = driver("A10_empty_inventory", client=client, sandbox_executor=object())
    first = asyncio.run(d.run_turn(outer_round=1, system_prompt="Max 4 rounds.", user_prompt="Discuss."))
    assert first.optional_tool_calls_used == 0
    assert '"files": []' in first.workspace_prompt_suffix
    d.workspace.write_file("decision.md", "PRIVATE_FILE_BODY")
    second = asyncio.run(d.run_turn(outer_round=2, system_prompt="Max 4 rounds.", user_prompt="Discuss."))
    assert second.optional_tool_calls_used == 0
    assert '"path": "decision.md"' in second.workspace_prompt_suffix
    assert '"written_round": 1' in second.workspace_prompt_suffix
    assert "PRIVATE_FILE_BODY" not in second.workspace_prompt_suffix
    assert "decision.md" in client.messages_seen[-1]
    assert "PRIVATE_FILE_BODY" not in client.messages_seen[-1]
    assert d.workspace.stats.list_count == 0
    assert second.to_record_dict()["workspace_prompt_suffix"] == second.workspace_prompt_suffix
    plain = driver("A3_empty", client=object(), sandbox_executor=object())
    assert plain._workspace_prompt_suffix() == ""


def test_guidance_persistence_and_budget_controls():
    from socialrsi.phase16.runner import budget_for_tool_limit
    from socialrsi.phase14.config import FROZEN_BUDGET
    assert budget_for_tool_limit(6) == FROZEN_BUDGET
    budget = budget_for_tool_limit(24)
    assert budget.max_optional_tool_calls_k_per_turn == 24
    assert budget.max_inner_llm_calls_per_turn == 25
    assert budget.max_cumulative_completion_tokens_per_turn == 4 * FROZEN_BUDGET.max_cumulative_completion_tokens_per_turn
    with pytest.raises(ValueError):
        budget_for_tool_limit(7)
    tasks = plan(stage="smoke16", arms=("A3_empty", "C3_empty_round_local", "A9_empty_guided", "A12_notes_guided"))
    assert preview(tasks, budget=budget)["budget_per_turn"]["max_optional_tool_calls_k_per_turn"] == 24
    for name in ("A9_empty_guided", "A12_notes_guided"):
        assert "Do not write files just to satisfy a quota." in CONDITIONS[name].addendum("general_collab")
        assert not CONDITIONS[name].library
    d = driver("C3_empty_round_local", client=object(), sandbox_executor=object())
    d.workspace.begin_round(1)
    d.workspace.write_file("note.md", "temporary")
    d.workspace.end_round()
    assert not d.workspace.snapshot_files()


def test_scheduler_progress_tracks_retries_and_final_errors():
    from socialrsi.phase14.scheduler import AdaptivePoolScheduler, RateLimitSignal
    scheduler = AdaptivePoolScheduler(initial_concurrency=1, max_concurrency=1,
                                      max_task_retries=0, max_budget_usd=10)
    snapshots = []

    def worker(item):
        if item["key"] == "retry" and item["_attempts"] == 0:
            raise RateLimitSignal("429", retry_after_s=0.01)
        if item["key"] == "bad":
            raise ValueError("test failure")
        return {"cost_usd": 0.0}

    result = scheduler.run_all([{"key": "retry"}, {"key": "bad"}], worker,
                               on_progress=snapshots.append)
    assert result["completed_count"] == 1 and result["error_count"] == 1
    assert any(s["active"] == 1 for s in snapshots)
    assert all(s["completed"] + s["errors"] + s["active"] + s["pending"] == 2 for s in snapshots)
    last = snapshots[-1]
    assert last["completed"] == 1 and last["errors"] == 1
    assert last["pending"] == last["active"] == 0
    assert last["rate_limits"] == last["retries"] == 1


def test_phase16_preflight_does_not_import_ci(tmp_path, monkeypatch):
    import builtins
    import json
    from types import SimpleNamespace
    from socialrsi.phase16 import runner

    folder = tmp_path / "scenario"
    folder.mkdir()
    (folder / "episode.yaml").write_text(
        "versions: [control]\nseats:\n  - name: Agent\n  - name: Partner\n",
        encoding="utf-8",
    )
    (folder / "record.json").write_text("{}", encoding="utf-8")
    original_import = builtins.__import__

    def guard(name, *args, **kwargs):
        if name.startswith("collab_intel"):
            raise AssertionError("CI imported before gateway setup")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guard)
    task = SimpleNamespace(scenario_rel_path="scenario", scenario_id="scenario", version="control")
    result = runner.verify_ci_tasks([task], tmp_path)
    assert "scenario::control" in result


def test_phase16_records_attempt_error_immediately_and_redacts_keys(tmp_path):
    import json
    from types import SimpleNamespace
    from socialrsi.phase16.runner import record_attempt_error

    task = SimpleNamespace(record_key="ep", model="qwen4-max", reasoning_effort="low", arm="A5_library")
    try:
        raise ValueError("unknown provider: p14-partner; token=private-key")
    except ValueError as exc:
        record_attempt_error(tmp_path, {"task": task, "_attempts": 1}, exc,
                             secrets=("private-key",), show_progress=False)
    raw = (tmp_path / "attempt_errors.jsonl").read_text(encoding="utf-8")
    row = json.loads(raw)
    assert row["record_key"] == "ep" and row["attempt"] == 2
    assert row["error_type"] == "ValueError" and "p14-partner" in row["traceback"]
    assert "private-key" not in raw


def test_easy_bundle_keeps_raw_baseline_and_supports_convenience_methods(tmp_path, monkeypatch):
    from socialrsi.phase16.sandbox import fingerprint_bundle
    raw = bundle_files()
    easy = bundle_files(easy=True)
    assert all(easy[k] == v for k, v in raw.items())
    assert "socialexec/__init__.py" not in raw
    assert fingerprint_bundle() != fingerprint_bundle(easy=True)
    for rel, content in easy.items():
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
    monkeypatch.syspath_prepend(str(tmp_path))
    from socialexec import Session as EasySession
    n = driver(client=object())
    sync(n)
    d = export_context(n.ledger, n.solver, n.simulator)
    s = EasySession(json.loads(json.dumps(d)), tmp_path / JOURNAL)
    expected = Session(json.loads(json.dumps(d)))
    assert not s.record(kind="offer", actor="Partner", subject="meeting", key="slot",
                        value="15:00", source="made-up")["ok"]
    assert canonical(s.record(kind="offer", actor="Partner", subject="meeting", key="slot",
                              value="15:00", source="M0001")) == canonical(expected.state_update([OFFER]))
    assert canonical(s.state(kind="offer")) == canonical(expected.state_query(kind="offer"))
    assert canonical(s.solve_choices(issues=SOLVE["params"]["issues"])) == canonical(expected.solve_options(**SOLVE))
    alloc = dict(items={"A":3},self_values={"A":5},partner_values={"A":2})
    assert canonical(s.solve_allocation(**alloc)) == canonical(expected.solve_options(mode="integer_split",params=alloc))
    sched = dict(start_place="Hub",start_time="09:00",travel_minutes={"Hub":{"P":10}},
                 tasks=[dict(name="T",place="P",window=["09:00","10:00"],duration_min=20,required=True)])
    assert canonical(s.solve_schedule(**sched)) == canonical(expected.solve_options(mode="schedule",params=sched,objective="schedule_best"))
    assert canonical(s.review("Please confirm", planned_action="ask")) == canonical(expected.check_draft(draft_message="Please confirm",planned_action="ask"))
    assert canonical(s.compare(actions=ACTIONS,hypotheses=HYPOTHESES)) == canonical(expected.simulate_branches(actions=ACTIONS,hypotheses=HYPOTHESES))
    assert "M0001" in s.state().summary()
    assert "SECRET-HIDDEN" not in s.state().summary()
    assert len(s.state().summary()) <= 2800
    assert json.loads((tmp_path / JOURNAL).read_text())["events"]
    assert not CONDITIONS["A13_library_quickstart"].easy_library
    assert CONDITIONS["A14_easy_library"].easy_library


def test_easy_document_alias_and_example_run(tmp_path):
    d = driver("A14_easy_library",client=object(),sandbox_executor=FixedFixtureDocker(tmp_path))
    sync(d)
    w = d.workspace
    w.begin_round(1)
    assert w.read_file("@library/QUICKSTART.md")["library_document"]
    assert not w.read_file("@library/../_phase16_context.json")["ok"]
    assert not w.write_file("@library/QUICKSTART.md","overwrite")["ok"]
    assert w.run_python(script_path="@library/examples/inspect_state.py")["ok"]
    plain = driver("A5_library",client=object(),sandbox_executor=object())
    assert not plain.workspace.read_file("@library/QUICKSTART.md")["ok"]
