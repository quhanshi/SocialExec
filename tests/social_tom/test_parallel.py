"""Queue integration with real CLI planning and controllers, without live calls."""
from contextlib import nullcontext
from decimal import Decimal
import json
import threading
import time

import pytest

from socialrsi.experiments import parallel, social_tom_suite as suite
from socialrsi.runtime.accounting import guard_paid_request, record_request
from socialrsi.runtime.billing import BalanceReading, BudgetStop
from socialrsi.runtime.storage import read_jsonl


class Account:
    url = "https://offline.invalid/usage"
    poll_seconds = 60
    remaining = 100
    reads = 0
    unit = "USD"

    def read(self):
        self.reads += 1
        return BalanceReading(Decimal(self.remaining), self.unit)


@pytest.fixture
def offline(tmp_path, monkeypatch):
    account = Account()
    for module in (parallel, suite):
        monkeypatch.setattr(module, "load_gateway_credentials_checked", lambda tasks: (None, tasks))
        monkeypatch.setattr(module, "load_billing", lambda *a, **k: account)
    monkeypatch.setattr(suite, "resolve_role_credentials", lambda *a: pytest.fail("profile re-read after preflight"))
    monkeypatch.setattr(suite, "ToolChat", lambda _: nullcontext(None))
    monkeypatch.setattr(suite, "summarize_social_tom_run", lambda *a, **k: {})
    monkeypatch.setattr(parallel.hanabi, "hle_image_id", lambda *a: "isolated-hle")
    monkeypatch.setattr(suite, "play_social_tom_episode", lambda **k: pytest.fail("Unexpected call"))
    argv = ["--queue-dir", str(tmp_path / "queue"), "--max-balance-drop", "5",
            "--concurrency", "2", "--max-concurrency", "2", "--docker-concurrency", "1"]
    for name, module in parallel.BENCHMARKS.items():
        monkeypatch.setattr(module, "check_deps", lambda: {"ready": True})
        # Keep four episodes per benchmark independent of the evolving screen partner pool.
        partners = " --partners hle_simple conservative_safe" if name == "hanabi" else ""
        argv.extend(["--job", f'{name} --runs-root "{tmp_path}" --run-id {name} --limit 1 --arms A '
                              f'--concurrency 2 --max-concurrency 2{partners}'])
    return parallel.parse_args(argv), account


def test_queue_status_shows_active_progress_and_transport_failures(tmp_path):
    job = tmp_path / "a"
    job.mkdir()
    (tmp_path / "queue.json").write_text(json.dumps({"jobs": [{"run_dir": str(job), "benchmark": "rhs"}]}))
    (tmp_path / "balance.json").write_text('{"drawdown":"2.50","remaining":"private"}')
    progress = dict(state="running", updated_at=time.time(), total=4, active=2, completed=0,
                    retries=0, errors=0, active_status={
                        "a": dict(phase="STREAM", elapsed_s=130, idle_s=0),
                        "b": dict(phase="EPISODE::PRIVATE:POLICY", elapsed_s=7, idle_s=1.2),
                    }, usage=dict(requests=77, successful_requests=75, input_tokens=121,
                                  output_tokens=410, reasoning_tokens=330))
    for legacy in (True, False):
        if not legacy:
            progress["usage"].update(failed_requests=2, unknown_usage=2, accepted_failed_unknown_usage=1)
        (job / "progress.json").write_text(json.dumps(progress))
        result = parallel.queue_status(tmp_path)
        info, = result["jobs"]
        assert info["failed_requests"] == 2 and info["retries"] == info["errors"] == 0
        assert info["active_phases"] == {"STREAM": 1, "POLICY": 1}
        assert info["accepted_failed_unknown_usage"] == (None if legacy else 1)
        assert info["longest_active_s"] == 130 and info["max_idle_s"] == 1.2
        assert result["totals"]["output_tokens"] == 410 and result["totals"]["reasoning_tokens"] == 330
        assert "private" not in json.dumps(result).lower()


def test_queue_status_requires_all_planned_rows_after_completion(tmp_path):
    job = tmp_path / "rhs"
    job.mkdir()
    (tmp_path / "queue.json").write_text(json.dumps({"jobs": [{"run_dir": str(job), "benchmark": "rhs"}]}))
    (tmp_path / "balance.json").write_text("{}")
    (job / "progress.json").write_text(json.dumps(dict(state="completed", completed=2, total=2)))
    (job / "frozen_manifest.json").write_text(json.dumps({"keys": ["a", "b"]}))
    (job / "episodes.jsonl").write_text('{"record_key":"a"}\n{"record_key":"c"}\n')
    info, = parallel.queue_status(tmp_path)["jobs"]
    assert (info["state"], info["completed"]) == ("incomplete", 1)


def test_preview_and_validation(offline, tmp_path):
    options, account = offline
    options.dry_run = True
    result = parallel.run(options)
    assert result["api_calls"] == account.reads == 0
    assert [job["episodes"] for job in result["jobs"]] == [4, 4, 4]
    assert not list(tmp_path.iterdir())
    options.job.append(options.job[0])
    with pytest.raises(ValueError, match="distinct"):
        parallel.run(options)


def test_combined_slots_single_ledger_and_resume(offline, tmp_path, monkeypatch):
    options, account = offline
    lock = threading.Lock()
    active = peak = 0
    docker_slots = set()
    first_pair = threading.Event()

    def episode(episode, semaphore, **kwargs):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(active, peak)
            if active == 2:
                first_pair.set()
            docker_slots.add(semaphore)
        assert first_pair.wait(5)
        with semaphore:
            guard_paid_request()
            record_request(model=episode.model, role="evaluated", usage={"cost": 0.25})
            time.sleep(0.01)
            account.remaining = 97
        with lock:
            active -= 1
        return {"record_key": episode.record_key}, None

    monkeypatch.setattr(suite, "play_social_tom_episode", episode)
    result = parallel.run(options)
    assert result["state"] == "completed"
    assert peak == 2 and len(docker_slots) == 1
    assert account.reads == 2
    assert result["balance"]["drawdown"] == "3"
    status = parallel.run(parallel.parse_args(["--queue-dir", str(options.queue_dir), "--status"]))
    assert status["balance"]["drawdown"] == "3"
    assert "remaining" not in status["balance"]
    assert all(j["completed"] == j["requests"] == 4 for j in status["jobs"])
    assert account.reads == 2
    assert list(tmp_path.rglob("balance.json")) == [options.queue_dir / "balance.json"]
    for name in parallel.BENCHMARKS:
        assert len(list(read_jsonl(tmp_path / name / "requests.jsonl"))) == 4
        assert len(list(read_jsonl(tmp_path / name / "episodes.jsonl"))) == 4
    account.remaining = 110
    resumed = parallel.run(options)
    assert resumed["balance"]["drawdown"] == "3"
    assert all(row["completed_now"] == 0 for row in resumed["jobs"])
    options.job[0] += " --repeats 1"
    with pytest.raises(ValueError, match="frozen manifests changed"):
        parallel.run(options)
    assert account.reads == 4
    options.queue_dir = tmp_path / "new_queue"
    with pytest.raises(ValueError, match="original shared balance"):
        parallel.run(options)


def test_shared_stop_on_next_request_and_restart(offline, monkeypatch):
    options, account = offline
    account.poll_seconds = 0.01

    def episode(**kwargs):
        guard_paid_request()
        account.remaining = 95
        until = time.monotonic() + 5
        while time.monotonic() < until:
            time.sleep(0.01)
            guard_paid_request()
        pytest.fail("Shared account drawdown did not close admission")

    monkeypatch.setattr(suite, "play_social_tom_episode", episode)
    result = parallel.run(options)
    assert all(row["stop_reason"] == "balance_budget_reached" for row in result["jobs"])
    assert all(row["pending"] == 4 for row in result["jobs"])
    account.remaining = 110
    with pytest.raises(BudgetStop, match="balance_budget_reached"):
        parallel.run(options)


def test_reassign_idle_slots_without_bypassing_rate_limits(offline):
    from socialrsi.runtime.scheduler import AdaptivePoolScheduler

    options, _ = offline
    jobs = parallel.plan_jobs(options)
    for job in jobs:
        job.args.concurrency, job.args.max_concurrency = 8, 24
        job.episodes *= 8
    a, b, c = (job.directory for job in jobs)
    target = parallel._slot_allocator(jobs)
    assert target(a, 24) == 8
    assert target(b, 0) == 0
    assert target(a, 24) == target(c, 24) == 12
    assert target(c, 3) == 3
    assert target(a, 24) == 21
    scheduler = AdaptivePoolScheduler(initial_concurrency=8, max_concurrency=16)
    scheduler.borrow_slots("gateway", 21, 0)
    assert scheduler._get_pool("gateway").target_concurrency == 16
    scheduler._on_rate_limit("gateway", RuntimeError("429"), 1)
    scheduler.borrow_slots("gateway", 21, 2)
    assert scheduler._get_pool("gateway").target_concurrency == 8


def test_healthy_ramp_up_still_accepts_released_queue_slots(offline):
    from socialrsi.runtime.scheduler import AdaptivePoolScheduler

    options, _ = offline
    jobs = parallel.plan_jobs(options)
    for job in jobs:
        job.args.concurrency, job.args.max_concurrency = 8, 24
        job.episodes *= 16
    ct, hanabi, rhs = (job.directory for job in jobs)
    target = parallel._slot_allocator(jobs)
    scheduler = AdaptivePoolScheduler(initial_concurrency=8, max_concurrency=24)
    pool = scheduler._get_pool("gateway")
    for step in range(24):
        scheduler._on_healthy_completion("gateway", step)
    assert pool.target_concurrency == 12

    # CT has finished. RHS can only use four of the 24 shared slots.
    assert target(ct, 0) == 0
    assert target(rhs, 4) == 4
    scheduler.borrow_slots("gateway", target(hanabi, 38), 25)
    assert pool.target_concurrency == 20
    assert scheduler.timeline[-1]["event"] == "borrow_slots"

    # A genuine throttle still requires gradual recovery even after a step up.
    scheduler._on_rate_limit("gateway", RuntimeError("429"), 26)
    for step in range(6):
        scheduler._on_healthy_completion("gateway", 27 + step)
    assert pool.target_concurrency == 11
    assert target(rhs, 0) == 0
    scheduler.borrow_slots("gateway", target(hanabi, 32), 33)
    assert pool.target_concurrency == 11


def test_non_usd_never_starts(offline):
    options, account = offline
    account.unit = "CNY"
    with pytest.raises(ValueError, match="USD"):
        parallel.run(options)


@pytest.mark.parametrize("flag", ["--max-balance-drop 50", "--docker-concurrency 20"])
def test_reject_conflicting_job_limits(offline, flag):
    options, account = offline
    options.job[0] += " " + flag
    with pytest.raises(ValueError, match="queue level"):
        parallel.run(options)
    assert account.reads == 0


def test_manifest_change_after_preflight_stops_dispatch(offline, monkeypatch):
    options, _ = offline
    options.job = options.job[:1]
    original = parallel.ct.build_manifest
    plans = iter(["first", "changed"])

    def changing(episodes):
        return {**original(episodes), "protocol_version": next(plans)}

    monkeypatch.setattr(parallel.ct, "build_manifest", changing)
    with pytest.raises(ValueError, match="changed after queue preflight"):
        parallel.run(options)
