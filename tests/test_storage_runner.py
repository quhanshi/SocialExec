"""Tests for checkpoint storage, resume idempotency, and self-reminder wiring."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from socialrsi.config import BenchmarkSpec, ExperimentConfig, ReasoningCondition
from socialrsi.llm_client import LLMCallResult
from socialrsi.runner import execute_experiment
from socialrsi.storage import ResultStore, make_record_key


class FakeLLMClient:
    """Mock client counting issued calls and simulating transient errors."""

    def __init__(self, fail_once_substr: str | None = None) -> None:
        self.calls: list[list[dict[str, str]]] = []
        self.fail_once_substr = fail_once_substr
        self._failed_already = False

    async def chat_completion(self, messages: list[dict[str, str]], **kwargs: Any) -> LLMCallResult:
        self.calls.append(messages)
        user_text = messages[-1]["content"]
        if self.fail_once_substr and self.fail_once_substr in user_text and not self._failed_already:
            self._failed_already = True
            return LLMCallResult(
                ok=False,
                requested_model="deepseek-v4.1-flash-1017",
                error_type="RateLimitError",
                error_message="429 simulated",
                status_code=429,
                request_params=kwargs,
            )
        if "unparseable_trigger" in user_text:
            content = "I am unsure."
        elif "ANSWER: Yes" in user_text:
            content = "Reasoning...\nANSWER: Yes"
        else:
            content = "Therefore, the answer is: (A)"
        return LLMCallResult(
            ok=True,
            requested_model="deepseek-v4.1-flash-1017",
            returned_model="deepseek-v4.1-flash-1017",
            content=content,
            reasoning_content="internal",
            finish_reason="stop",
            prompt_tokens=50,
            completion_tokens=20,
            total_tokens=70,
            reasoning_tokens=15,
            latency_s=0.1,
            attempts=1,
            request_params=kwargs,
        )


def test_result_store_sync_checkpoint_and_retry(tmp_path: Path):
    store_path = tmp_path / "sync_store.jsonl"
    store = ResultStore(store_path)

    ok_key = make_record_key(
        benchmark="simpletom",
        prompt_mode="baseline",
        condition_name="default_thinking",
        task="mental_state",
        sample_id="s1_aware",
    )
    err_key = make_record_key(
        benchmark="simpletom",
        prompt_mode="baseline",
        condition_name="default_thinking",
        task="behavior",
        sample_id="s1_action",
    )

    store.append_sync({"record_key": ok_key, "llm": {"ok": True}})
    store.append_sync({"record_key": err_key, "llm": {"ok": False}})

    reloaded = ResultStore(store_path)
    assert len(reloaded.all_records()) == 2
    assert reloaded.should_skip(ok_key, retry_errors=True) is True
    assert reloaded.should_skip(err_key, retry_errors=True) is False
    assert reloaded.should_skip(err_key, retry_errors=False) is True


@pytest.mark.asyncio
async def test_runner_checkpoint_resume_and_self_reminder(tmp_path: Path):
    repo_root = Path(__file__).resolve().parents[1]
    raw_path = tmp_path / "unit_test_run.jsonl"

    cfg = ExperimentConfig(
        run_name="unit_test_run",
        concurrency=2,
        retry_errors=True,
        conditions=[ReasoningCondition(name="default_thinking", max_tokens=512)],
        benchmarks=[
            BenchmarkSpec(
                benchmark="simpletom",
                prompt_mode="baseline",
                tasks=["mental_state", "behavior"],
                limit=2,
                seed=42,
            ),
            BenchmarkSpec(
                benchmark="simpletom",
                prompt_mode="self_reminder",
                tasks=["behavior"],
                limit=2,
                seed=42,
            ),
        ],
    )

    client1 = FakeLLMClient(fail_once_substr="What will")
    stats1 = await execute_experiment(
        cfg, root=repo_root, resume=False, client_override=client1, raw_path_override=raw_path
    )
    assert stats1["api_calls_issued"] == 6
    assert stats1["api_failures"] == 1

    # Resume should retry ONLY the 1 failed call, skipping 5 completed records
    client2 = FakeLLMClient()
    stats2 = await execute_experiment(
        cfg, root=repo_root, resume=True, client_override=client2, raw_path_override=raw_path
    )
    assert stats2["api_calls_issued"] == 1
    assert stats2["skipped_cached"] == 5

    # Third run with --resume should issue 0 API calls
    client3 = FakeLLMClient()
    stats3 = await execute_experiment(
        cfg, root=repo_root, resume=True, client_override=client3, raw_path_override=raw_path
    )
    assert stats3["api_calls_issued"] == 0
    assert stats3["skipped_cached"] == 6

    store = ResultStore(raw_path)
    recs = store.all_records()
    assert len(recs) == 6
    self_rem_recs = [r for r in recs if r["prompt_mode"] == "self_reminder"]
    assert all(r["metadata"]["reminder_status"] == "self_predicted" for r in self_rem_recs)
