"""Offline tests for foundation contracts. No provider or Docker calls."""
import asyncio
import json
from types import SimpleNamespace
from decimal import Decimal
from socialrsi.runtime.billing import BalanceReading


class ConstantBalance:
    url="https://mock.invalid/v1/usage"
    timeout=1
    poll_seconds=60
    def read(self):
        return BalanceReading(Decimal("100"),"USD")

import pytest

from socialrsi.runtime.accounting import UsageJournal, price_call, record_request, usage_report
from socialrsi.runtime.controller import execute_batch, query_progress, request_pause
from socialrsi.runtime.storage import append_jsonl_atomic, repair_jsonl_tail, read_jsonl, run_lock
from socialrsi.runtime.transport import classify_failure, raw_chat


def test_pricing_distinguishes_provider_estimate_unknown():
    prices = {"m": (0.2, 0.5)}
    assert price_call("m", {"cost": 0.0}, prices)[:2] == (0.0, "provider_reported")
    assert price_call("m", {"cost": 0.1}, prices)[:2] == (0.1, "provider_reported")
    cost, kind, tokens = price_call("m", {"input_tokens": 1000000, "output_tokens": 1000000}, prices)
    assert cost == pytest.approx(0.7)
    assert kind == "configured_estimate"
    assert price_call("alias", {"input_tokens": 10, "output_tokens": 20}, prices)[:2] == (None,"unknown")
    assert classify_failure(429, "insufficient_quota") == "fatal"


def test_legacy_cost_is_not_actual(tmp_path):
    append_jsonl_atomic(tmp_path/"ci_usage.jsonl", {"cost_usd": 999})
    report = usage_report(tmp_path)
    assert report["mode"] == "legacy_unverified"
    assert report["legacy_logged_usd"] == 999
    assert report["provider_reported_usd"] is None


def test_tail_and_lock(tmp_path):
    path = tmp_path/"events.jsonl"
    append_jsonl_atomic(path, {"a":1})
    with path.open("ab") as f:
        f.write(b'{"broken"')
    assert list(read_jsonl(path)) == [{"a":1}]
    with run_lock(tmp_path):
        with pytest.raises(RuntimeError):
            with run_lock(tmp_path):
                pass
        repair_jsonl_tail(path)
        append_jsonl_atomic(path, {"a":2})
    with run_lock(tmp_path):
        assert list(read_jsonl(path)) == [{"a":1},{"a":2}]


def test_live_pause_resume_includes_cost_of_failed_attempt(tmp_path):
    tasks = [SimpleNamespace(record_key=str(i),model="m",arm="a") for i in range(3)]
    frozen = {"episodes":3,"tasks":[{"record_key":t.record_key} for t in tasks],"tuple":(1,2)}
    calls = []
    def worker(task, scheduler):
        calls.append(task.record_key)
        record_request(model="m", role="evaluated", usage={"cost":0.25})
        if len(calls) == 1:
            assert query_progress(tmp_path)["total"] == 3
            assert request_pause(tmp_path)["requested"]
        return {"record_key":task.record_key,"error":None,"total_ci_cost_usd":9999}
    opts = dict(tasks=tasks,run_dir=tmp_path,frozen=frozen,prepare=lambda _:None,worker=worker,
                prices={},billing_provider=ConstantBalance(),max_balance_drop=10,initial_concurrency=1,max_concurrency=1,show_progress=False)
    first = execute_batch(**opts)
    assert first["state"] == "paused" and first["completed_now"] == 1
    second = execute_batch(**opts)
    assert second["state"] == "completed" and second["completed_now"] == 2
    assert calls == ["0","1","2"]
    assert usage_report(tmp_path)["provider_reported_usd"] == pytest.approx(.75)
    assert query_progress(tmp_path)["remaining"] == 0


@pytest.mark.parametrize(("file", "expected"), [
    ("requests.jsonl", "request journal"),
    ("balance.json", "balance ledger"),
    ("episodes.jsonl", "Episode journal"),
    ("frozen_manifest.json", "original frozen manifest"),
])
def test_resume_does_not_restart_a_partially_copied_run(tmp_path, file, expected):
    task = SimpleNamespace(record_key="a", model="m", arm="a")
    calls = []

    def worker(t, scheduler):
        calls.append(t.record_key)
        record_request(model="m", role="evaluated", usage={"input_tokens":3, "output_tokens":5})
        return {"record_key": t.record_key, "error": None}

    opts = dict(tasks=[task], run_dir=tmp_path, frozen={"episodes": 1, "tasks": [{"record_key": "a"}]},
                prepare=lambda _: None, worker=worker, prices={}, billing_provider=ConstantBalance(),
                max_balance_drop=10, initial_concurrency=1, max_concurrency=1, show_progress=False)
    assert execute_batch(**opts)["state"] == "completed"
    (tmp_path / file).rename(tmp_path / "original")
    if file == "episodes.jsonl":
        assert query_progress(tmp_path)["state"] == "incomplete"
    with pytest.raises(ValueError, match=expected):
        execute_batch(**opts)
    assert calls == ["a"]


def test_failed_episode_request_still_accounted(tmp_path):
    task = SimpleNamespace(record_key="a",model="m",arm="a")
    attempts = []
    def worker(t, scheduler):
        attempts.append(t.record_key)
        record_request(model="m",role="evaluated",usage={"cost":0.1})
        if len(attempts) == 1:
            raise RuntimeError("transient")
        return {"record_key":"a","error":None}
    result = execute_batch(tasks=[task], run_dir=tmp_path, frozen={"episodes":1,"tasks":[{"record_key":"a"}]},
        prepare=lambda _:None,worker=worker,prices={},billing_provider=ConstantBalance(),max_balance_drop=10,
        initial_concurrency=1,max_concurrency=1,show_progress=False)
    assert result["completed_now"] == 1
    assert result["usage"]["provider_reported_usd"] == pytest.approx(.2)
    assert len(list(read_jsonl(tmp_path/"attempt_errors.jsonl"))) == 1


@pytest.mark.parametrize("stage", ["result_synced", "request_missing", "request_synced", "log_missing"])
def test_durable_write_failure_never_retries_paid_decision(tmp_path, monkeypatch, stage):
    from socialrsi.runtime import accounting, controller

    calls = []
    def worker(task, scheduler):
        accounting.guard_paid_request()
        calls.append(task.record_key)
        record_request(model="m", role="evaluated", usage={"input_tokens":10,"output_tokens":5})
        if stage == "log_missing":
            raise RuntimeError("transient")
        return {"record_key":task.record_key,"error":None}

    tasks = [SimpleNamespace(record_key=str(i), model="m") for i in range(2)]
    args = dict(tasks=tasks, run_dir=tmp_path, frozen={"episodes":2,"tasks":[{"record_key":t.record_key} for t in tasks]},
                prepare=lambda _:None,worker=worker,prices={},billing_provider=ConstantBalance(),max_balance_drop=10,
                initial_concurrency=1,max_concurrency=1,show_progress=False)
    failed = False
    name, reason = {
        "result_synced": ("episodes.jsonl", "result_write_failed"),
        "request_synced": ("requests.jsonl", "request_journal_write_failed"),
        "request_missing": ("requests.jsonl", "request_journal_write_failed"),
        "log_missing": ("attempt_errors.jsonl", "attempt_log_write_failed"),
    }[stage]

    def append(path, row):
        nonlocal failed
        if not failed and path.name == name:
            failed = True
            if stage.endswith("_synced"):
                append_jsonl_atomic(path, row)
            raise OSError("storage failed")
        append_jsonl_atomic(path, row)

    monkeypatch.setattr(accounting, "append_jsonl_atomic", append)
    monkeypatch.setattr(controller, "append_jsonl_atomic", append)
    result = execute_batch(**args)
    assert result["state"] == "paused" and result["stop_reason"] == reason
    assert calls == ["0"] and result["usage"]["requests"] == 1
    if stage == "result_synced":
        assert execute_batch(**args)["state"] == "completed"
        assert calls == ["0", "1"]
        assert [r["record_key"] for r in read_jsonl(tmp_path / name)] == calls
    elif stage == "request_missing":
        with pytest.raises(ValueError, match="Request journal behind durable progress"):
            execute_batch(**args)
        assert calls == ["0"]
    elif stage == "request_synced":
        assert len(list(read_jsonl(tmp_path / name))) == 1


def test_token_budget_stops_further_dispatch_even_with_unknown_charge(tmp_path):
    tasks = [SimpleNamespace(record_key=str(i), model="m") for i in range(2)]
    def worker(task, scheduler):
        record_request(model="m", role="judge", usage={"input_tokens":10,"output_tokens":5})
        return {"record_key":task.record_key,"error":None}
    result = execute_batch(tasks=tasks, run_dir=tmp_path, frozen={"episodes":2,"tasks":[{"record_key":t.record_key} for t in tasks]},
        prepare=lambda _:None,worker=worker,prices={},billing_provider=ConstantBalance(),max_balance_drop=10,max_tokens=15,
        initial_concurrency=1,max_concurrency=1,show_progress=False)
    assert result["state"] == "paused"
    assert result["stop_reason"] == "token_budget_reached"
    assert result["pending"] == 1


def test_raw_transport_journals_provider_usage(tmp_path):
    class Parsed:
        def model_dump(self):
            return {"id":"request-1","usage":{"cost":0.012,"prompt_tokens":50,"completion_tokens":10}}
    class Resp:
        status_code=200
        headers={}
        def parse(self):
            return Parsed()
    async def create(**kwargs):
        return Resp()
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        with_raw_response=SimpleNamespace(create=create))))
    journal = UsageJournal(tmp_path,{})
    with journal.scope(record_key="e",attempt=1,evaluated_model="m"):
        result = asyncio.run(raw_chat(client,{"model":"m"},max_retries=0))
    assert result["ok"]
    assert usage_report(tmp_path)["provider_reported_usd"] == pytest.approx(.012)


def test_reprice_legacy_and_task_status(tmp_path):
    from socialrsi.runtime.accounting import reprice_legacy
    from socialrsi.runtime.controller import query_task
    from socialrsi.runtime.storage import save_snapshot

    save_snapshot(tmp_path / "frozen_manifest.json", {
        "tasks": [{"record_key": "a", "model": "m", "arm": "a", "reasoning_effort": "high"}]})
    append_jsonl_atomic(tmp_path / "ci_usage.jsonl",
                       {"record_key":"a","model":"judge-alias","cost_usd":100,
                        "usage":{"input_tokens":1000000,"output_tokens":1000000}})
    report = reprice_legacy(tmp_path, {"m":(.2,.5)}, {"judge-alias":"m"})
    assert report["estimated_usd"] == pytest.approx(.7)
    assert report["legacy_logged_usd"] == 100
    assert usage_report(tmp_path)["provider_reported_usd"] is None
    assert query_task(tmp_path, "a")["state"] == "pending"
    append_jsonl_atomic(tmp_path / "episodes.jsonl", {"record_key":"a","error":None,"pass":False})
    assert query_task(tmp_path, "a")["state"] == "completed"
    assert query_progress(tmp_path)["by_condition"]["m/high/a"]["completed"] == 1
