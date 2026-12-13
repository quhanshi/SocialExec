"""Offline contract tests for the Phase 14 text control."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from typing import Any

import pytest

from socialrsi.env import ModelCredentials
from socialrsi.phase14.config import ALL_PHASE14_ARMS, FROZEN_BUDGET, Phase14ArmSpec, load_skill_for_family
from socialrsi.phase14.driver import Phase14TurnDriver

# Frozen historical Stage 1 text-control fixture (G0_text was retired from default Phase 14 config
# and is activated only when explicitly supplied via spec_override / manifest text_control_arm).
FROZEN_TEXT_CONTROL_ARM = "G0_text"
FROZEN_TEXT_CONTROL_NOTE = (
    "TEXT CONTROL INTERFACE (NO WORKSPACE, NO PYTHON, NO PREBUILT TOOLS): "
    "Use one private draft step, then call `submit_message` with your single public reply."
)
FROZEN_TEXT_CONTROL_SPEC = Phase14ArmSpec(
    arm=FROZEN_TEXT_CONTROL_ARM,  # type: ignore[arg-type]
    persist_notes=False,
    can_exec_python=False,
    has_prebuilt_tools=False,
    auto_delta_summary=False,
    tool_names=("submit_message",),
    interface_note=FROZEN_TEXT_CONTROL_NOTE,
)


class _OfflineClient:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = iter(responses)
        self.requests: list[dict[str, Any]] = []
        self.call_logs: list[dict[str, Any]] = []

    async def _raw_create(self, request: dict[str, Any]) -> dict[str, Any]:
        self.requests.append(request)
        return next(self.responses)


def _response(
    content: str = "", *, tool: str | None = None, tokens: int = 30, finish_reason: str = "stop"
) -> dict[str, Any]:
    message: dict[str, Any] = {"content": content, "reasoning_content": "PRIVATE REASONING"}
    if tool:
        message["tool_calls"] = [{"function": {"name": tool, "arguments": json.dumps({"message": "Official reply."})}}]
    return {
        "ok": True,
        "dumped": {
            "choices": [{"message": message, "finish_reason": finish_reason}],
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": tokens,
                "completion_tokens_details": {"reasoning_tokens": 2},
                "cost": 0.002,
            },
        },
    }


def _driver(client: _OfflineClient, **budget_overrides: Any) -> Phase14TurnDriver:
    return Phase14TurnDriver(
        creds=ModelCredentials(api_key="dummy", base_url="http://localhost:1/v1", model="mock"),
        model=FROZEN_BUDGET.default_model,
        arm=FROZEN_TEXT_CONTROL_ARM,  # type: ignore[arg-type]
        episode_id="ep",
        role_name="SeatA",
        client=client,
        budget=replace(FROZEN_BUDGET, **budget_overrides),
        spec_override=FROZEN_TEXT_CONTROL_SPEC,
        text_control=True,
    )


def _run(driver: Phase14TurnDriver, *, round_no: int = 1):
    return asyncio.run(driver.run_turn(outer_round=round_no, system_prompt="Frozen skill", user_prompt="Visible history"))


def test_text_control_permissions_and_private_draft_then_native_submission() -> None:
    assert ALL_PHASE14_ARMS == ("B_notes", "D_exec", "E_tools", "F_full")
    spec = FROZEN_TEXT_CONTROL_SPEC
    assert spec.tool_names == ("submit_message",)
    assert not any([spec.persist_notes, spec.can_exec_python, spec.has_prebuilt_tools, spec.auto_delta_summary])
    assert (FROZEN_BUDGET.max_inner_llm_calls_per_turn, FROZEN_BUDGET.max_optional_tool_calls_k_per_turn) == (7, 6)
    assert (FROZEN_BUDGET.max_tokens_per_call, FROZEN_BUDGET.max_cumulative_completion_tokens_per_turn) == (16384, 32768)
    _, skill_text, _ = load_skill_for_family("negotiation")
    addendum = f"{skill_text}\n\n## Tool & Workspace Permissions\n{spec.interface_note}"
    assert addendum.startswith(skill_text)

    client = _OfflineClient([
        _response("Candidate reply."), _response(tool="submit_message"),
        _response("Second candidate."), _response(tool="submit_message"),
        _response("Native final."),
    ])
    driver = _driver(client)
    trace = _run(driver)
    draft_req, submit_req = client.requests
    assert "tools" not in draft_req
    assert [tool["function"]["name"] for tool in submit_req["tools"]] == ["submit_message"]
    assert {"role": "assistant", "content": "Candidate reply."} in submit_req["messages"]
    assert "PRIVATE REASONING" not in json.dumps(submit_req)
    assert trace.message_submitted == "Official reply."
    assert trace.optional_tool_calls_used == 0
    assert trace.auto_delta_text is None and trace.auto_delta_meta is None
    assert trace.workspace_files_end == {}
    assert len(trace.tool_events) == 1
    assert trace.tool_events[0]["called_at_llm_step"] == 2
    assert [call["stage"] for call in trace.llm_calls] == ["text_review", "submit_message"]
    assert trace.inner_llm_calls == 2
    report = trace.to_record_dict()
    assert report["text_review_calls"] == 1
    assert report["text_review_prompt_tokens"] == 100
    assert report["text_review_completion_tokens"] == 30
    assert report["text_review_reasoning_tokens"] == 2
    assert "Candidate reply." not in json.dumps(report)

    _run(driver, round_no=2)
    assert "Candidate reply." not in json.dumps(client.requests[2:4])
    final = asyncio.run(driver.direct_final_answer(system_prompt="Frozen skill", user_content="Final", max_tokens=10000))
    assert final["text"] == "Native final."
    assert "tools" not in client.requests[-1]
    assert client.requests[-1]["max_tokens"] == FROZEN_BUDGET.max_tokens_final
    assert all(request["reasoning_effort"] == "low" for request in client.requests)


def test_text_control_applies_remaining_completion_budget_to_every_request() -> None:
    client = _OfflineClient([
        _response("Draft", tokens=16384),
        _response("Failed attempt", tokens=16380),
        _response(tool="submit_message", tokens=4),
    ])
    trace = _run(_driver(client))
    assert [req["max_tokens"] for req in client.requests] == [16384, 16384, 4]
    assert sum(call["completion_tokens"] for call in trace.llm_calls) == FROZEN_BUDGET.max_cumulative_completion_tokens_per_turn
    assert trace.message_submitted == "Official reply."


def test_text_control_uses_only_capped_fallback_after_truncated_and_invalid_submissions() -> None:
    client = _OfflineClient([
        _response("Draft"), _response(tool="submit_message", finish_reason="length"),
        _response(tool="workspace_write"), *[_response("Private retry") for _ in range(3)],
        _response("Public fallback"),
    ])
    trace = _run(_driver(client))
    assert trace.inner_llm_calls == FROZEN_BUDGET.max_inner_llm_calls_per_turn
    assert trace.fallback_used and trace.fallback_reason == "truncation"
    assert trace.message_submitted == "Public fallback"
    assert trace.tool_events == []
    assert trace.llm_calls[-1]["stage"] == "fallback"
    assert "tools" not in client.requests[-1] and client.requests[-1]["max_tokens"] == 1200
    assert "Private retry" not in json.dumps(trace.to_record_dict())


def test_text_control_with_no_budget_remaining_does_not_post_draft_or_make_extra_request() -> None:
    client = _OfflineClient([_response("Private draft", tokens=16384), _response("Private text", tokens=16384)])
    trace = _run(_driver(client))
    assert len(client.requests) == 2 and trace.fallback_used
    assert trace.message_submitted == "(no message)"
    assert trace.tool_events == []


def test_text_control_propagates_provider_errors() -> None:
    client = _OfflineClient([_response("Draft"), {"ok": False, "status_code": 429, "error": "rate limit"}])
    driver = _driver(client)
    with pytest.raises(RuntimeError, match="HTTP 429"):
        _run(driver)
    assert len(client.requests) == 2 and len(client.call_logs) == 1
    assert driver.turns == []
