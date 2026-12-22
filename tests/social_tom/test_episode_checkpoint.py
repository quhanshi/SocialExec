"""Interrupt paid-equivalent scripted decisions. No gateway credentials or requests."""
import json
import re
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from socialrsi.agents.social_tom.policy import install_command
from socialrsi.experiments import ct, hanabi, rhs, social_tom_suite as suite
from socialrsi.experiments.social_tom_checkpoint import EpisodeCheckpoint
from socialrsi.runtime.accounting import ACTIVE_REQUEST, UsageJournal, guard_paid_request
from socialrsi.runtime.billing import BudgetStop
from socialrsi.runtime.storage import save_snapshot
from socialrsi.workspace.shell_backend import ShellExecResult


def run(folder, episode, adapter, call, *, stop_at=None, after_calls=0, **controls):
    frozen = folder / "frozen_manifest.json"
    if not frozen.exists():
        save_snapshot(frozen, {"tasks": [episode.manifest_entry()]})
    journal = UsageJournal(folder, {})
    def admission():
        scope = ACTIVE_REQUEST.get()
        if scope.decision[0] == stop_at and scope.attempt_usage["requests"] >= after_calls:
            return "balance_query_failed"
    journal.admission = admission

    def metered(*args, **kwargs):
        guard_paid_request()
        response = call(*args, **kwargs)
        journal.record(ACTIVE_REQUEST.get(), model=episode.model, role="evaluated", usage=response["usage"])
        return response

    with journal.scope(record_key=episode.record_key, attempt=1, evaluated_model=episode.model):
        return suite.play_social_tom_episode(
            episode=episode, adapter_factory=lambda _: adapter(), call_model=metered,
            partner_controller_factory=lambda *args: None, run_dir=folder, resume_on_budget_stop=True, **controls)


def response(payload, calls=None):
    return {"text": "" if calls else json.dumps(payload), "tool_calls": calls or [],
            "finish_reason": "tool_calls" if calls else "stop", "usage": {"input_tokens": 20, "output_tokens": 10}}


def compare(tmp_path, ep, adapter, model, stop, *, repeat_stop=None):
    full, interrupted = tmp_path / "original", tmp_path / "resumed"
    base, original = run(full, ep, adapter, model)
    assert base["effective_decisions"] >= stop and not base["parse_failed"]
    assert not (full / "checkpoints").exists()
    for idx in [stop] + ([repeat_stop] if repeat_stop else []):
        with pytest.raises(BudgetStop):
            run(interrupted, ep, adapter, model, stop_at=idx)
        snap, = (interrupted / "checkpoints").glob("*.json")
        assert len(json.loads(snap.read_bytes())["data"]["turns"]) == idx - 1
    record, trace = run(interrupted, ep, adapter, model)
    assert record["resumed_decisions"] == (repeat_stop or stop) - 1
    assert record["checkpoint_attempt_id"]
    assert original["events"] == trace["events"]
    assert original["score_raw"] == trace["score_raw"]
    assert len(original["turns"]) == len(trace["turns"])
    for key in ("primary_score", "input_tokens", "output_tokens", "model_calls", "tool_calls", "effective_decisions"):
        assert base[key] == record[key]
    stats = []
    for directory in (full, interrupted):
        rows = list(map(json.loads, (directory / "requests.jsonl").read_bytes().splitlines()))
        stats.append([(r["turn_idx"], r["round_no"], r["usage"]) for r in rows])
    assert stats[0] == stats[1] and len(stats[1]) == record["model_calls"]
    return trace


@pytest.mark.parametrize("partner", ["hle_simple", "internal"])
def test_resume_hanabi_with_native_partner(tmp_path, partner):
    if hanabi.hle_image_id() is None:
        pytest.skip("Native HLE image required")
    ep, = hanabi.plan(SimpleNamespace(arms=["S0"], split="smoke", seats=["P1"], partners=[partner]))
    compare(tmp_path, ep, hanabi.HanabiAdapter, hanabi.make_scripted_hanabi_model(), 2)


def test_resume_rhs_privately_retains_forecast_and_multiple_stops(tmp_path):
    ep, = rhs.plan(SimpleNamespace(arms=["S5"], split="smoke", roles=["hider"], opponents=["ToM2"]))

    def model(model, system, messages, **kw):
        idx = ACTIVE_REQUEST.get().decision[0]
        assert (f"marker-{idx-1}!" in str(messages)) == (idx > 1)
        return response({"action": idx % 2, "_next": f"marker-{idx}!"})

    compare(tmp_path, ep, rhs.RepeatedHideSeekAdapter, model, 4, repeat_stop=31)


@pytest.mark.parametrize("arm", ["A", "SocialExec"])
@pytest.mark.parametrize("game", ["rhs", "hanabi"])
def test_r15_full_replay_restores_shared_history_and_challenge(tmp_path, arm, game):
    from socialrsi.agents.social_tom import ReviewOptions

    if game == "hanabi":
        if hanabi.hle_image_id() is None:
            pytest.skip("Native HLE image required")
        ep, = hanabi.plan(SimpleNamespace(arms=[arm], split="smoke", seats=["P1"], partners=["internal"]))
        adapter = hanabi.HanabiAdapter
        scripted = hanabi.make_scripted_hanabi_model()
    else:
        ep, = rhs.plan(SimpleNamespace(arms=[arm], split="smoke", roles=["seeker"], opponents=["WSLS"]))
        adapter = rhs.RepeatedHideSeekAdapter
    requests = []

    def collect(model, system, messages, tools=None, **kw):
        n = ACTIVE_REQUEST.get().decision[0]
        assert ("Earlier seat observations" in messages[0]["content"]) == (n > 1)
        requests.append((n, json.dumps(messages, sort_keys=True), bool(tools), kw["max_tokens"]))
        if game == "hanabi":
            return scripted(model, system, messages, tools=None, **kw)
        return response({"action": n % 2})

    def exercise(name, stop_at=None):
        return run(tmp_path / name, ep, adapter, collect, stop_at=stop_at,
                   control_revision=15, review_options=ReviewOptions(mode="challenge"))

    original, trace = exercise("full")
    expected = requests.copy()
    requests.clear()
    with pytest.raises(BudgetStop):
        exercise("resume", stop_at=4)
    resumed, replay = exercise("resume")
    assert resumed["resumed_decisions"] == 3
    assert requests == expected and len(requests) == 2 * original["effective_decisions"]
    assert resumed["primary_score"] == original["primary_score"]
    assert trace["events"] == replay["events"]
    assert all(t["audit"]["decision_review"]["status"] == "accepted" for t in replay["turns"])


@pytest.mark.parametrize("arm", ["SocialExec", "SocialExecV2", "SocialExecV3", "SocialExecV4", "SocialExecV4.2", "SocialExecV4.3", "SocialExecV4.4"])
def test_resume_unified_check_reuses_only_the_last_completed_snapshot(tmp_path, monkeypatch, arm):
    ep, = rhs.plan(SimpleNamespace(arms=[arm], split="smoke", roles=["seeker"], opponents=["WSLS"]))
    factory = suite.build_social_tom_agent

    class Guest:
        def run(self, command, files, inputs, library):
            n = ACTIVE_REQUEST.get().decision[0]
            if n == 1:
                files["auto.py"] = b"# count past rounds\n"
            else:
                assert command == "python auto.py"
                assert files[".notes.json"] == json.dumps({"fact": str(n - 1)}).encode()
                assert len(json.loads(inputs["trials.json"])["views"]) == n - 1
            files[".notes.json"] = json.dumps({"fact": str(n)}).encode()
            if arm in ("SocialExecV2","SocialExecV3","SocialExecV4","SocialExecV4.2","SocialExecV4.3","SocialExecV4.4"):
                from socialrsi.workspace import feedback
                from socialrsi.workspace.paths import digest
                event = dict(round=n, value=1, version=digest(files["auto.py"]))
                if arm=="SocialExecV3":
                    event["candidates"] = {"alt":{"value":0}}
                if arm in ("SocialExecV4","SocialExecV4.2","SocialExecV4.3","SocialExecV4.4"):
                    event.update(primary="rule", primary_function=True, candidates={
                        "rule":{"value":1, "past":[1]*(n-1)}, "alt":{"value":0,"past":[0]*(n-1)}})
                files[feedback.MARKER] = json.dumps(event).encode()
            return ShellExecResult(command, f"round={n}!", "", 0, False, False, .02), files

    def build(**kwargs):
        agent = factory(**kwargs)
        agent.workspace.backend = Guest()
        return agent

    monkeypatch.setattr(suite, "build_social_tom_agent", build)

    def model(model, system, messages, **kw):
        n = ACTIVE_REQUEST.get().decision[0]
        if n == 1 and not any(m["role"] == "assistant" for m in messages):
            return response(None, [{"id": "save", "name": "bash", "input": {"command": "touch auto.py"}}])
        assert f"round={n}!" in str(messages)
        if arm in ("SocialExecV2", "SocialExecV3", "SocialExecV4", "SocialExecV4.2") and n > 1:
            assert f"Last resolved forecast t{n-1} " in messages[0]["content"]
            assert f"/{n-1} consecutive_misses=" in messages[0]["content"]
        if arm in ("SocialExecV4.3","SocialExecV4.4") and n > 1:
            assert f"t{n-1} active rule predicted 1" in messages[0]["content"]
            assert f"/{n-1}." in messages[0]["content"]
        return response({"action": 0})

    trace = compare(tmp_path, ep, rhs.RepeatedHideSeekAdapter, model, 3, repeat_stop=21)
    assert trace["resumed_decisions"] == 20
    assert sum(t["audit"]["bash_summary"]["scheduled_checks"] for t in trace["turns"]) == 49
    if arm in ("SocialExecV3","SocialExecV4","SocialExecV4.2","SocialExecV4.3","SocialExecV4.4"):
        assert trace["turns"][-1]["audit"]["forecast_feedback"]["candidate_scores"]["alt"]["resolved"] == 49
    if arm in ("SocialExecV4","SocialExecV4.2","SocialExecV4.3","SocialExecV4.4"):
        assert trace["turns"][-1]["audit"]["forecast_feedback"]["primary"] == "rule"


def test_resume_before_scheduled_review_rebuilds_trials_files_and_counters(tmp_path, monkeypatch):
    ep, = rhs.plan(SimpleNamespace(arms=["S8"], split="smoke", roles=["seeker"], opponents=["WSLS"]))
    command = {"python": "return {'action': c['round'] % 2}"}
    source, install = install_command(command, with_trials=True)
    factory = suite.build_social_tom_agent
    actual = []

    class Guest:
        def run(self, cmd, files, inputs, library):
            idx = ACTIVE_REQUEST.get().decision[0]
            actual.append(idx)
            assert len(json.loads(inputs["trials.json"])["views"]) == idx - 1
            if idx == 1:
                assert cmd == install
                files["policy.py"] = source
                files["check"] = b"\x00\xff"
                files.directories.add("notes")
                files.executables.add("check")
            else:
                assert cmd == "python policy.py" and files["check"] == b"\x00\xff"
                assert "notes" in files.directories and "check" in files.executables
                assert json.loads(files["_runs/last.out"]) == {"action": (idx-1)%2}
            text = json.dumps({"action": idx % 2})
            return ShellExecResult(cmd, text, "", 0, False, False, .02), files

    def build(**kwargs):
        agent = factory(**kwargs)
        agent.workspace.backend = Guest()
        return agent

    monkeypatch.setattr(suite, "build_social_tom_agent", build)

    def model(model, system, messages, **kw):
        if ACTIVE_REQUEST.get().decision[0] == 1:
            return response(None, [{"id": "ins", "name": "policy", "input": command}])
        assert "Scheduled review after 8" in str(messages)
        return response({"action": 1})

    trace = compare(tmp_path, ep, rhs.RepeatedHideSeekAdapter, model, 10)
    assert actual == list(range(1, 51)) + list(range(1, 11)) + list(range(10, 51))
    assert trace["resumed_model_calls"] == 1
    assert trace["turns"][9]["audit"]["bash_audit"][0]["submission"] == "review"


def offer(model, system, messages, **kw):
    text = messages[-1]["content"]
    pool = json.loads(re.search(r"Total chip pool:.*?(\[[0-9,\s]+\])", text).group(1))
    if "Actions elapsed so far: 0" not in text:
        return response({"action": "accept"})
    return response({"action": "propose", "offer": pool})


def test_resume_ct_native_partner_and_reject_drift(tmp_path):
    ep, = ct.plan(SimpleNamespace(arms=["S0"], split="smoke", seats=["P0"], opponents=["ToM0"]))
    compare(tmp_path, ep, ct.ColoredTrailsAdapter, offer, 2)
    path = tmp_path / "resumed"
    snap = EpisodeCheckpoint(path, ep).path
    old = snap.read_bytes()
    detached = tmp_path / "unrelated"
    detached_path = EpisodeCheckpoint(detached, ep).path
    detached_path.parent.mkdir(parents=True)
    detached_path.write_bytes(old)
    with pytest.raises(ValueError, match="paid request journal"):
        run(detached, ep, ct.ColoredTrailsAdapter, lambda *a, **kw: pytest.fail("unaccounted replay"))
    corrupt = json.loads(old)
    corrupt["data"]["actions"][0]["payload"]["offer"][0] += 1
    save_snapshot(snap, corrupt)
    with pytest.raises(ValueError, match="changed"):
        run(path, ep, ct.ColoredTrailsAdapter, lambda *a, **kw: pytest.fail("unexpected model call"))
    snap.write_bytes(old)
    save_snapshot(path / "frozen_manifest.json", {"mutated": True})
    with pytest.raises(ValueError, match="changed"):
        run(path, ep, ct.ColoredTrailsAdapter, lambda *a, **kw: pytest.fail("unexpected model call"))


def test_repaired_ct_counter_is_part_of_restored_state(tmp_path):
    ep, = ct.plan(SimpleNamespace(arms=["S0"], split="smoke", seats=["P0"], opponents=["ToM0"]))

    def repair(model, system, messages, **kw):
        if ACTIVE_REQUEST.get().decision[0] == 1 and not kw["tag"].endswith("/repair"):
            return response({"action": "propose", "offer": [999] * 5})
        return offer(model, system, messages[:1], **kw)

    restored = compare(tmp_path, ep, ct.ColoredTrailsAdapter, repair, 2)
    assert restored["turns"][0]["repair_attempted"]
    assert restored["score_raw"]["auxiliary_metrics"]["invalid_proposal_attempts"] == 1


def test_stop_during_repair_keeps_physical_receipts_but_resets_partial_decision(tmp_path):
    ep, = ct.plan(SimpleNamespace(arms=["S0"], split="smoke", seats=["P0"], opponents=["ToM0"]))
    def repair(model, system, messages, **kw):
        if ACTIVE_REQUEST.get().decision[0] == 2 and not kw["tag"].endswith("/repair"):
            return response({"action": "propose", "offer": [999] * 5})
        return offer(model, system, messages[:1], **kw)
    with pytest.raises(BudgetStop):
        run(tmp_path, ep, ct.ColoredTrailsAdapter, repair, stop_at=2, after_calls=2)
    record, trace = run(tmp_path, ep, ct.ColoredTrailsAdapter, repair)
    assert record["resumed_decisions"] == record["resumed_model_calls"] == 1
    assert record["model_calls"] == 3 and record["output_tokens"] == 30
    assert record["resumed_input_tokens"] == 20 and record["resumed_output_tokens"] == 10
    assert trace["turns"][1]["repair_attempted"] and not record["parse_failed"]
    assert trace["score_raw"]["auxiliary_metrics"]["invalid_proposal_attempts"] == 1
    receipts = list(map(json.loads, (tmp_path / "requests.jsonl").read_bytes().splitlines()))
    assert [r["turn_idx"] for r in receipts] == [1, 2, 2, 2]
    assert sum(r["usage"]["output_tokens"] for r in receipts) == 40
    assert receipts[1]["attempt_id"] != receipts[2]["attempt_id"]
    assert [t["request_attempt_id"] for t in trace["turns"]] == [
        receipts[0]["attempt_id"], receipts[2]["attempt_id"]]


@pytest.mark.parametrize("disk_failure", [False, True, "transcript"])
def test_real_scheduler_reopens_only_pending_decisions(tmp_path, monkeypatch, disk_failure):
    """Exercise the live code path with a local billing fixture and scripted chat."""
    ep, = ct.plan(SimpleNamespace(arms=["S0"], split="smoke", seats=["P0"], opponents=["ToM0"]))
    manifest = ct.build_manifest([ep])
    assert "src/socialrsi/experiments/social_tom_checkpoint.py" in manifest["hashes"]
    attempts = []

    def chat(*args, **kw):
        scope = ACTIVE_REQUEST.get()
        guard_paid_request()
        attempts.append(scope.decision[0])
        result = offer(*args, **kw)
        scope.journal.record(scope, model=ep.model, role="evaluated", usage=result["usage"])
        return result

    monkeypatch.setattr(suite, "load_gateway_credentials_checked", lambda _: (None, [ep]))
    monkeypatch.setattr(suite, "resolve_role_credentials", lambda *args: pytest.fail("profile re-read"))
    monkeypatch.setattr(suite, "load_billing", lambda *a, **kw: suite.OfflineSmokeBilling())
    monkeypatch.setattr(suite, "load_prices", lambda _: {})
    monkeypatch.setattr(suite, "ToolChat", lambda _: nullcontext(chat))

    def batch(limit):
        return suite.run_live_or_offline_batch(
            episodes=[ep], manifest=manifest, run_dir=tmp_path,
            adapter_factory=lambda _: ct.ColoredTrailsAdapter(), partner_controller_factory=lambda *args: None,
            max_tokens=limit, max_balance_drop=10, concurrency=1, max_concurrency=1, show_progress=False)

    if disk_failure == "transcript":
        def unwritable(*a, **kw):
            raise OSError("full disk")
        monkeypatch.setattr(suite, "save_snapshot", unwritable)
        failed = batch(90)
        assert failed["batch"]["stop_reason"] == "result_write_failed" and attempts == [1, 2]
        return
    if disk_failure:
        def unavailable(*a, **kw):
            raise PermissionError("cannot write snapshot")
        monkeypatch.setattr("socialrsi.experiments.social_tom_checkpoint.save_snapshot", unavailable)
        failed = batch(30)
        assert failed["batch"]["state"] == "paused" and attempts == [1]
        issue, = map(json.loads, (tmp_path / "attempt_errors.jsonl").read_bytes().splitlines())
        assert issue["error_type"] == "CheckpointWriteError" and "repeat paid work" in issue["error"]
        return
    stopped = batch(30)
    assert stopped["batch"]["stop_reason"] == "token_budget_reached" and attempts == [1]
    journal = tmp_path / "episodes.jsonl"
    assert not journal.exists() or not journal.read_bytes()
    assert batch(30)["batch"]["state"] == "paused" and attempts == [1]
    complete = batch(90)
    assert complete["batch"]["state"] == "completed" and attempts == [1, 2]
    row, = map(json.loads, (tmp_path / "episodes.jsonl").read_bytes().splitlines())
    assert row["resumed_decisions"] == row["resumed_model_calls"] == 1
    assert row["model_calls"] == 2 and row["cost_usd"] is None
    assert complete["summary"]["scorable"] == 1
    arm = complete["summary"]["arms"][ep.arm]
    assert arm["resumed_episodes"] == arm["resumed_decisions"] == arm["resumed_model_calls"] == 1
    assert arm["resumed_input_tokens"] == 20 and arm["journal_input_tokens"] == arm["input_tokens"] == 40
    assert batch(90)["batch"]["state"] == "completed" and attempts == [1, 2]
    calls = list(map(json.loads, (tmp_path / "requests.jsonl").read_bytes().splitlines()))
    assert len(calls) == 2 and calls[0]["attempt_id"] != calls[1]["attempt_id"]
    assert sum(r["usage"]["output_tokens"] for r in calls) == row["output_tokens"]


def test_first_turn_or_other_errors_do_not_create_a_checkpoint(tmp_path):
    ep, = ct.plan(SimpleNamespace(arms=["S0"], split="smoke", seats=["P0"], opponents=["ToM0"]))
    with pytest.raises(BudgetStop):
        run(tmp_path, ep, ct.ColoredTrailsAdapter, offer, stop_at=1)
    def failure(*args, **kwargs):
        if ACTIVE_REQUEST.get().decision[0] > 1:
            raise ValueError("malformed completion")
        return offer(*args, **kwargs)
    with pytest.raises(ValueError, match="malformed completion"):
        run(tmp_path, ep, ct.ColoredTrailsAdapter, failure)
    assert not (tmp_path / "checkpoints").exists()
