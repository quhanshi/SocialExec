"""Exercise the real scheduler and journal with local responses, never a live client."""
from collections import Counter
from contextlib import nullcontext
from hashlib import sha256
from types import SimpleNamespace

import pytest

from reports.SocialExec_20261220.p68 import plan, report, run
from socialrsi.runtime import controller
from socialrsi.runtime.accounting import record_request
from socialrsi.runtime.storage import append_jsonl_atomic, read_jsonl, save_snapshot


@pytest.fixture(scope="module")
def tasks():
    return plan.schedule()


def test_panel(tasks):
    pilot = tasks[:75]
    assert len({t.record_key for t in tasks}) == len(tasks) == 300
    assert Counter(t.benchmark for t in pilot) == {"ct": 50, "rhs": 10, "hanabi": 15}
    assert Counter(t.benchmark for t in tasks) == {"ct": 200, "rhs": 50, "hanabi": 50}
    assert {t.pair_key for t in pilot}.isdisjoint(t.pair_key for t in tasks[75:])
    assert {t.item_id for t in pilot if t.benchmark == "ct"} == {
        "ct_b40", "ct_b08", "ct_b49", "ct_b12", "ct_b31"}
    assert {t.item_id for t in pilot if t.benchmark == "rhs"} == {"rhs_s06"}
    assert {t.other_roles for t in pilot if t.benchmark == "hanabi"} == {"piers", "iggi", "internal"}
    assert {t.arm_alias for t in tasks} == {"CodeAct", "CodeActMemory", "H", "T", "KR", "Structured", "Sherlock"}
    for key in report.references(tasks):
        group = [t for t in tasks if t.pair_key == key]
        assert len(group) == 5 and len({t.arm for t in group}) == 5
        assert len({t.opening_sha256 for t in group}) == 1
        assert {t.arm_alias for t in group} == {*plan.COMMON, plan.SPECIAL[group[0].benchmark]}
    assert run.directory(True) != run.directory(False)
    assert {t.run_mode for t in plan.schedule(offline=True)} == {"offline_scripted"}


def fake_manifest(tasks):
    return controller.frozen_with_transport(dict(
        experiment_id=plan.EXPERIMENT, tasks=[t.manifest_entry() for t in tasks],
        keys=[t.record_key for t in tasks], episodes=len(tasks), docker_image_id="test",
        extra=dict(p67_export=plan.EXPORT, pilot_keys=[t.record_key for t in tasks[:75]])))


def fake_episode(*, episode, run_dir, **kwargs):
    t = episode
    game = t.benchmark
    if game == "ct":
        events = [dict(kind="ct_action", action_idx=1),
                  dict(kind="ct_terminal", actions_count=1, evaluated_final_utility=10)]
        score = 9
    elif game == "rhs":
        score = 50 if t.evaluated_seat == "seeker" else -50
        events = [dict(kind="rhs_round", round=i, seeker_action=0, hider_action=0) for i in range(1, 51)]
        events.append(dict(kind="rhs_terminal", cumulative_payoff=score))
    else:
        score = 1
        events = [dict(kind="hanabi_move", life_lost=False, move={"action_type": "PLAY"}, turn=1,
                       life_tokens=3, fireworks={"R": 1}),
                  dict(kind="hanabi_terminal", life_exhausted=False, fireworks={"R": 1})]
    trace = dict(**t.manifest_entry(), score_raw=dict(primary_score=score), events=events,
                 metadata=dict(evaluated_initial_utility=0), turns=[])
    path = "transcripts/" + sha256(t.record_key.encode()).hexdigest()[:20] + ".json"
    save_snapshot(run_dir / path, trace)
    record_request(role="evaluated", model=t.model, status=200,
                   usage=dict(input_tokens=10, output_tokens=5, cost=0.001))
    return dict(**t.manifest_entry(), trace=path, primary_score=score, parse_failed=False,
                no_action_opportunity=False, termination_reason="test", effective_decisions=1,
                model_calls=1, tool_calls=0), trace


@pytest.fixture
def simulated(monkeypatch, tmp_path, tasks):
    # Exercise live-mode routing, overriding every provider and worker boundary.
    profile = SimpleNamespace(api_key="test", model=tasks[0].model)
    monkeypatch.setenv("SOCIALEXEC_STREAM", "0")
    monkeypatch.setattr(run, "directory", lambda _: tmp_path)
    monkeypatch.setattr(run, "schedule", lambda **_: tasks)
    monkeypatch.setattr(run, "manifest", fake_manifest)
    monkeypatch.setattr(run.suite, "load_gateway_credentials_checked", lambda _: (profile, [profile]))
    monkeypatch.setattr(run, "load_billing", lambda *a, **k: run.suite.OfflineSmokeBilling())
    monkeypatch.setattr(run, "load_prices", lambda _: {})
    monkeypatch.setattr(run.suite, "ToolChat", lambda _: nullcontext(None))
    monkeypatch.setattr(run.suite, "play_social_tom_episode", fake_episode)
    return tmp_path


def test_monitor_pilot_extend_and_repeat(simulated, monkeypatch, tasks):
    root = simulated
    monitors = []
    real_monitor = controller.RuntimeMonitor

    def monitor(name, selected, enabled):
        monitors.append((len(selected), enabled))
        return real_monitor(name, selected, enabled=False)

    monkeypatch.setattr(controller, "RuntimeMonitor", monitor)
    assert run.main(["pilot", "--max-balance-drop", "8"]) == 0
    pilot_summary = (root / "summary/pilot.csv").read_bytes()
    pilot_journal = (root / "episodes.jsonl").read_bytes()
    first = report.completed(root, tasks)
    assert len(first) == 75 and run.describe(root, tasks, first)["state"] == "pilot_complete"
    assert len(plan.p67.read(root / "frozen_manifest.json")["tasks"]) == 300
    assert len(list(read_jsonl(root / "requests.jsonl"))) == 75
    assert run.main(["full", "--max-balance-drop", "30", "--concurrency", "8"]) == 0
    assert monitors == [(75, True), (300, True)]
    assert (root / "summary/pilot.csv").read_bytes() == pilot_summary
    assert (root / "episodes.jsonl").read_bytes().startswith(pilot_journal)
    assert [r["completed_count"] for r in read_jsonl(root / "scheduling.jsonl")] == [75, 225]
    assert Counter(r["record_key"] for r in read_jsonl(root / "requests.jsonl")) == Counter(t.record_key for t in tasks)
    assert len(report.completed(root, tasks)) == 300
    results = plan.p67.table(root / "summary/results.csv")
    assert len(results) == 300 and all(float(r["delta_text"]) == float(r["score"]) - float(r["text"]) for r in results)
    assert all(r["requests"] == "1" and float(r["accounted_usd"]) == 0.001 for r in results)
    assert sum(int(r["scored"]) for r in plan.p67.table(root / "summary/remainder.csv")) == 225
    monkeypatch.setattr(run, "manifest", lambda _: pytest.fail("no Docker, billing or dispatch on a no-op"))
    assert run.main(["pilot"]) == run.main(["full"]) == 0
    assert len(list(read_jsonl(root / "requests.jsonl"))) == 300
    assert len(monitors) == 2


def test_resume_only_error_and_reject_changes(simulated, monkeypatch, tasks):
    root = simulated
    bad = tasks[0].record_key

    def fail_one(*, episode, **kwargs):
        if episode.record_key == bad:
            raise RuntimeError("simulated failure")
        return fake_episode(episode=episode, **kwargs)

    args = ["pilot", "--max-balance-drop", "1", "--no-monitor"]
    monkeypatch.setattr(run.suite, "play_social_tom_episode", fail_one)
    assert run.main(args) == 1
    assert len(report.completed(root, tasks)) == 74
    assert run.query_progress(root)["unresolved_error_keys"] == 1
    monkeypatch.setattr(run.suite, "play_social_tom_episode", fake_episode)
    assert run.main(args) == 0
    assert [r["completed_count"] for r in read_jsonl(root / "scheduling.jsonl")] == [74, 1]
    assert len(list(read_jsonl(root / "requests.jsonl"))) == 75
    monkeypatch.setattr(run, "manifest", lambda t: dict(fake_manifest(t), changed=True))
    with pytest.raises(SystemExit):
        run.main(["full", "--max-balance-drop", "2"])
    assert len(list(read_jsonl(root / "requests.jsonl"))) == 75
    row = report.completed(root, tasks)[bad]
    append_jsonl_atomic(root / "episodes.jsonl", row)
    with pytest.raises(ValueError, match="Repeated"):
        report.completed(root, tasks)
    save_snapshot(root / row["trace"], {})
    with pytest.raises(ValueError, match="changed transcript"):
        report.completed(root, tasks)


def test_safe_preview_and_limits(simulated, monkeypatch):
    monkeypatch.setattr(run, "manifest", lambda _: pytest.fail("unexpected Docker client"))
    for cmd in ("preview", "status"):
        assert run.main([cmd]) == 0
    for invalid in ([], ["--max-balance-drop", "0"], ["--max-balance-drop", "NaN"],
                    ["--offline", "--max-balance-drop", "1"], ["--concurrency", "0"]):
        with pytest.raises(SystemExit):
            run.main(["pilot", *invalid])
    assert not (simulated / "requests.jsonl").exists()


def test_model_wire_and_cost_journal(tmp_path, tasks, monkeypatch):
    """Exercise the real CT adapter, KR, ToolChat, transport and accounting up to the SDK boundary."""
    from socialrsi.adapters.models import tool_chat

    sent = []

    class Client:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=SimpleNamespace(with_raw_response=self))

        async def create(self, **wire):
            sent.append(wire)
            reply = '{"likely_response":"propose"}' if len(sent) == 1 else '{"action":"withdraw"}'
            body = dict(choices=[dict(message=dict(content=reply), finish_reason="stop")],
                        usage=dict(prompt_tokens=20, completion_tokens=3, cost=0.001))
            return SimpleNamespace(status_code=200, parse=lambda: SimpleNamespace(model_dump=lambda: body))

        async def close(self):
            pass

    task = next(t for t in tasks if t.arm_alias == "KR" and t.evaluated_seat == "P0")
    args = SimpleNamespace(action="pilot", offline=False, max_balance_drop="1", concurrency=1,
                           docker_concurrency=1, no_monitor=True)
    profile = SimpleNamespace(api_key="test", model=task.model, base_url="https://example.invalid/v1")
    monkeypatch.setenv("SOCIALEXEC_STREAM", "0")
    monkeypatch.setattr(run, "manifest", fake_manifest)
    monkeypatch.setattr(run.suite, "load_gateway_credentials_checked", lambda _: (profile, [profile]))
    monkeypatch.setattr(run, "load_billing", lambda *a, **k: run.suite.OfflineSmokeBilling())
    monkeypatch.setattr(run, "load_prices", lambda _: {})
    monkeypatch.setattr(tool_chat, "AsyncOpenAI", Client)
    result = run.dispatch(args, tmp_path, [task], {})
    assert result["completed_now"] == 1
    assert len(sent) == 2
    for call in sent:
        assert (call["model"], call["reasoning_effort"], call["max_tokens"]) == (task.model, "low", 32768)
        assert not call.get("stream") and not call.get("tag")
    rows = list(read_jsonl(tmp_path / "requests.jsonl"))
    assert len(rows) == 2 and all(r["record_key"] == task.record_key and r["turn_idx"] == 1 for r in rows)
    row = report.completed(tmp_path, [task])[task.record_key]
    assert row["model_calls"] == 2 and row["cost_usd"] == pytest.approx(0.002)
    assert row["primary_score"] == -1 and not row["parse_failed"]


def test_pause_drains_and_resumes_without_replay(simulated, monkeypatch, tasks):
    root = simulated

    def pause_during_first(**kwargs):
        if kwargs["episode"].record_key == tasks[0].record_key:
            assert run.main(["pause"]) == 0
        return fake_episode(**kwargs)

    monkeypatch.setattr(run.suite, "play_social_tom_episode", pause_during_first)
    args = ["pilot", "--max-balance-drop", "1", "--no-monitor"]
    assert run.main([*args, "--concurrency", "1"]) == 1
    assert run.query_progress(root)["state"] == "paused"
    assert run.query_progress(root)["stop_reason"] == "operator_pause"
    assert list(report.completed(root, tasks)) == [tasks[0].record_key]
    assert run.main(args) == 0
    assert [r["completed_count"] for r in read_jsonl(root / "scheduling.jsonl")] == [1, 74]
    assert len(list(read_jsonl(root / "requests.jsonl"))) == 75


def test_parse_failure_is_reported_without_replacing_the_trial(simulated, monkeypatch, tasks):
    root = simulated

    def bad_output(*, episode, **kwargs):
        row, trace = fake_episode(episode=episode, **kwargs)
        if episode.record_key == tasks[0].record_key:
            row.update(parse_failed=True, primary_score=None, termination_reason="parse_failed")
            trace["score_raw"]["primary_score"] = None
            trace["events"][-1]["parse_failed"] = True
            save_snapshot(root / row["trace"], trace)
        return row, trace

    monkeypatch.setattr(run.suite, "play_social_tom_episode", bad_output)
    args = ["pilot", "--max-balance-drop", "1", "--no-monitor"]
    assert run.main(args) == run.main(args) == 0
    summary = plan.p67.table(root / "summary/pilot.csv")
    assert sum(int(r["completed"]) for r in summary) == 75
    assert sum(int(r["scored"]) for r in summary) == 74
    assert sum(int(r["parse_failed"]) for r in summary) == 1
    assert len(list(read_jsonl(root / "requests.jsonl"))) == 75
