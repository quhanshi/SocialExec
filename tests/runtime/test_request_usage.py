"""Offline reconciliation of transport attempts with incomplete usage records."""
import pytest

from socialrsi.runtime.accounting import UsageJournal, record_request, usage_report
from socialrsi.runtime.storage import append_jsonl_atomic


def test_focal_journal_and_status_distinguish_round_from_decision(tmp_path):
    from socialrsi.runtime.accounting import decision_scope
    from socialrsi.runtime.monitor import RuntimeMonitor
    from socialrsi.runtime.storage import read_jsonl

    monitor = RuntimeMonitor("test", [])
    journal = UsageJournal(tmp_path, {})
    journal.observer = monitor.event
    with journal.scope(record_key="case", attempt=1, evaluated_model="m"):
        with decision_scope(2, 4):
            record_request(model="m", role="seat", success=False, status=200)
            record_request(model="m", role="seat", status=200,
                           usage={"input_tokens": 7, "output_tokens": 5, "reasoning_tokens": 3, "cost": .1})
            live = monitor.active_status(["case"])["case"]
            assert live["cost"] is None and live["accounted_usd"] == .1
            assert live["decision"] == dict(turn_idx=2, round_no=4, requests=2, input_tokens=7, output_tokens=5)
            assert live["tokens"] == live["output_tokens"] == 5 and live["input_tokens"] == 7
        record_request(model="m", role="partner", usage={"input_tokens": 9, "output_tokens": 3})
        with decision_scope(3, 6):
            now = monitor.active_status(["case"])["case"]
            assert now["decision"]["requests"] == 0
            assert live["decision"]["requests"] == 2 and now["input_tokens"] == 16
    first, second, partner = read_jsonl(tmp_path / "requests.jsonl")
    assert first["turn_idx"] == second["turn_idx"] == 2
    assert first["round_no"] == second["round_no"] == 4
    assert "turn_idx" not in partner and "round_no" not in partner


def test_live_episode_cost_is_per_attempt_and_keeps_missing_price(tmp_path):
    from socialrsi.experiments.social_tom_suite import _with_request_cost

    journal = UsageJournal(tmp_path, {})
    rec = {"model_calls": 1, "cost_usd": 0.0}
    assert _with_request_cost(rec)["cost_usd"] is None
    with journal.scope(record_key="a", attempt=1, evaluated_model="m"):
        record_request(model="m", role="seat", status=200, usage={"input_tokens": 4, "output_tokens": 5})
        assert _with_request_cost(rec)["cost_usd"] is None
    with journal.scope(record_key="a", attempt=2, evaluated_model="m"):
        record_request(model="m", role="seat", status=200, usage={"cost": 0.0})
        assert _with_request_cost(rec)["cost_usd"] == 0.0
        assert _with_request_cost({"model_calls": 2})["cost_usd"] is None
        record_request(model="m", role="seat", status=200, usage={"cost": .1}, success=False)
        assert _with_request_cost(rec)["cost_usd"] == pytest.approx(.1)
    assert journal.snapshot()["cost_usd"] is None


def test_retries_unknown_usage_and_reported_zero_survive_resume(tmp_path):
    prices = {"m": (1.0, 2.0)}
    journal = UsageJournal(tmp_path, prices)
    with journal.scope(record_key="a", attempt=1, evaluated_model="m"):
        record_request(model="m", role="seat", status=200, success=False, elapsed_s=2)
        record_request(model="m", role="seat", status=200, elapsed_s=4,
                       usage={"prompt_tokens": 10, "completion_tokens": 5})
        record_request(model="m", role="seat", status=429, success=False, elapsed_s=0)
    with journal.scope(record_key="b", attempt=1, evaluated_model="m"):
        record_request(model="m", role="other", status=200, usage={"cost": 0.0})
        record_request(model="m", role="other", status=200, success=False, elapsed_s=1,
                       usage={"input_tokens": 3, "output_tokens": 4, "cost": 0.01})
    # Older transport rows can lack both a status and usage.
    append_jsonl_atomic(tmp_path / "requests.jsonl", {"role": "seat", "model": "m", "ok": False})
    report = usage_report(tmp_path, arm_by_key={"a": "A", "b": "S0", "c": "S1"})
    resumed = UsageJournal(tmp_path, prices).snapshot()
    assert resumed == report["by_model"]["m"] == {k: report[k] for k in resumed}
    assert (report["requests"], report["successful_requests"], report["failed_requests"]) == (6, 2, 4)
    assert (report["unknown_usage"], report["failed_unknown_usage"]) == (4, 3)
    assert (report["accepted_unknown_usage"], report["accepted_failed_unknown_usage"]) == (2, 1)
    assert (report["sum_request_latency_s"], report["missing_latency"]) == (7, 2)
    assert report["rate_limits"] == report["rejected_unreported"] == 1
    assert report["unpriced_requests"] == 2 and report["cost_usd"] is None
    assert report["accounted_usd"] == pytest.approx(0.01 + 20 / 1e6)
    assert (report["input_tokens"], report["output_tokens"]) == (13, 9)
    assert report["by_arm"]["S0"] == report["by_role"]["other"]
    assert report["by_arm"]["S0"]["cost_usd"] == 0.01
    assert report["by_arm"]["A"]["estimated_usd"] == pytest.approx(20 / 1e6)
    assert report["by_arm"]["A"]["cost_usd"] is None
    assert report["by_arm"]["unknown"]["failed_requests"] == 1
    assert report["by_arm"]["S1"]["requests"] == 0
    assert "by_arm" not in usage_report(tmp_path)


def test_legacy_ci_usage_cannot_verify_physical_requests(tmp_path):
    append_jsonl_atomic(tmp_path / "ci_usage.jsonl", {"cost_usd": 1.0})
    report = usage_report(tmp_path)
    assert report["legacy_logged_usd"] == 1.0
    assert report["failed_requests"] is report["accepted_unknown_usage"] is report["cost_usd"] is None


def test_cache_tokens_only_count_explicit_reports_without_double_counting(tmp_path):
    journal = UsageJournal(tmp_path, {})
    with journal.scope(record_key="a", attempt=1, evaluated_model="m"):
        for details in [
            {"prompt_cache_hit_tokens": 7},
            {"prompt_tokens_details": {"cached_tokens": 3}, "prompt_cache_hit_tokens": 3},
            {"input_tokens_details": {"cached_tokens": 0}},
            {"prompt_tokens_details": {"cached_tokens": 15}},
            {},
        ]:
            record_request(model="m", role="seat", status=200,
                           usage={"prompt_tokens": 10, "completion_tokens": 4, **details})
    report = usage_report(tmp_path, arm_by_key={"a": "A", "b": "B"})
    assert report["requests"] == 5 and report["cache_reported_requests"] == 3
    assert report["cached_input_tokens"] == 10
    assert report["cache_reported_input_tokens"] == 30
    assert (report["input_tokens"], report["output_tokens"]) == (50, 20)
    assert report["by_arm"]["B"]["cached_input_tokens"] is None
    assert UsageJournal(tmp_path, {}).snapshot() == report["by_arm"]["A"]
