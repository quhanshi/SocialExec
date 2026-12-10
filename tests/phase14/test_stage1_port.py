from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import replace
import json

import pytest

from socialrsi.env import ModelCredentials
from socialrsi.phase14.config import FROZEN_BUDGET, Phase14ArmSpec
from socialrsi.phase14.driver import Phase14TurnDriver
from socialrsi.phase14.runner import (
    STAGE1_NAME,
    _Stage1RequestBudget,
    _load_utf8_episode,
    build_preview_and_budget,
    expand_stage_tasks,
    load_phase14_manifest,
)
from socialrsi.phase14.scheduler import FatalQuotaOrAuthError, RateLimitSignal


def test_stage1_uses_frozen_arm_and_does_not_replace_phase14_default():
    manifest = load_phase14_manifest()
    assert len(expand_stage_tasks(manifest)) == 88
    sample = deepcopy(manifest["stages"]["smoke16"])
    sample["items"] = [dict(sample["items"][0], shuffled_arms=["Test_text", "B_notes"])]
    manifest.update(
        stages={STAGE1_NAME: sample},
        derived_from="test-fixture",
        max_run_usd=5,
    )
    with pytest.raises(ValueError, match="Unconfigured Phase 14 arms"):
        expand_stage_tasks(manifest, STAGE1_NAME)
    manifest.update(text_control_arm="Test_text", text_control_interface_note="Only submit_message is available.")
    preview = build_preview_and_budget(manifest, STAGE1_NAME, arms_filter=["Test_text"])
    assert preview["episode_count"] == 1
    assert preview["by_arm_counts"] == {"Test_text": 1}
    assert preview["docker_sandbox_status"]["required"] is False
    task, = expand_stage_tasks(manifest, STAGE1_NAME, arms_filter=["Test_text"], model_override="mock",
                               reasoning_effort_override="none")
    assert (task.model, task.reasoning_effort, task.text_control_interface_note) == (
        "mock", None, manifest["text_control_interface_note"],
    )


class TextClient:
    def __init__(self):
        self.call_logs = []
        self.requests = []

    async def _raw_create(self, req):
        self.requests.append(req)
        message = {"content": "Draft"}
        if "tools" in req:
            message = {"tool_calls": [{"function": {
                "name": "submit_message", "arguments": json.dumps({"message": "Final"}),
            }}]}
        return {"ok": True, "dumped": {
            "choices": [{"message": message, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 2, "completion_tokens": 3},
        }}


def test_text_control_is_text_review_then_native_submit(tmp_path):
    spec = Phase14ArmSpec("Test_text", False, False, False, False, ("submit_message",), "fixture")
    fake = TextClient()
    drv = Phase14TurnDriver(
        creds=ModelCredentials("http://localhost:1/v1", "mock", "mock"),
        model="mock", arm="Test_text", episode_id="test", role_name="Self", all_seats=["Self", "Peer"],
        client=fake, spec_override=spec, text_control=True,
        budget=replace(FROZEN_BUDGET, max_inner_llm_calls_per_turn=2),
    )
    trace = asyncio.run(drv.run_turn(outer_round=1, system_prompt="System", user_prompt="Context"))
    assert trace.message_submitted == "Final"
    assert trace.to_record_dict()["text_review_completion_tokens"] == 3
    assert trace.optional_tool_calls_used == 0
    assert "tools" not in fake.requests[0]
    assert [t["function"]["name"] for t in fake.requests[1]["tools"]] == ["submit_message"]
    assert [c["stage"] for c in trace.llm_calls] == ["text_review", "submit_message"]
    with pytest.raises(RateLimitSignal):
        drv._require_provider_response({"ok": False, "status_code": 429})


def test_stage1_budget_includes_saved_spend_and_utf8_episode_loader(tmp_path):
    meter = _Stage1RequestBudget(1.0, 0.5)
    meter.reserve(0.2)
    meter.settle(0.2, 0.1)
    assert meter.spent == pytest.approx(0.6)
    with pytest.raises(FatalQuotaOrAuthError):
        meter.reserve(0.5)
    (tmp_path / "episode.yaml").write_text("title: 议价\nrecord: 情景.json\n", encoding="utf-8-sig")
    (tmp_path / "情景.json").write_text('{"消息": "谈判"}', encoding="utf-8-sig")
    meta, record, folder = _load_utf8_episode(tmp_path)
    assert (meta["title"], record["消息"], folder) == ("议价", "谈判", tmp_path)
