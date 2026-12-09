"""Phase 14 4-arm permissions, driver telemetry, scheduler concurrency, 429 throttle/recovery, and resume isolation tests."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any

from stirrup.core.models import AssistantMessage, ChatMessage, TokenUsage, ToolCall

from socialrsi.env import ModelCredentials
from socialrsi.phase14.config import ALL_PHASE14_ARMS, ARM_SPECS, FROZEN_BUDGET, build_phase14_addendum
from socialrsi.phase14.driver import Phase14TurnDriver
from socialrsi.phase14.runner import append_jsonl_atomic, load_completed_keys
from socialrsi.phase14.scheduler import AdaptivePoolScheduler, FatalQuotaOrAuthError, RateLimitSignal


class _MockStirrupClient:
    def __init__(self, step_script: list[list[tuple[str, dict[str, Any]]]], final_text: str = "OptA") -> None:
        self.step_script = step_script
        self.final_text = final_text
        self.max_tokens = FROZEN_BUDGET.max_tokens_per_call
        self.context_window_tokens = FROZEN_BUDGET.context_window_tokens
        self.call_logs: list[dict[str, Any]] = []
        self.seen_messages_history: list[list[ChatMessage]] = []

    @property
    def model_slug(self) -> str:
        return "mock_p14"

    async def generate(self, messages: list[ChatMessage], tools: dict[str, Any]) -> AssistantMessage:
        idx = len(self.seen_messages_history)
        self.seen_messages_history.append(list(messages))
        actions = self.step_script[idx] if idx < len(self.step_script) else [
            ("submit_message", {"message": "Default message.", "planned_action": "propose"})
        ]
        blocks = [
            ToolCall(call_id=f"p14_{idx}_{j}", name=name, arguments=json.dumps(args))
            for j, (name, args) in enumerate(actions)
        ]
        self.call_logs.append(
            {
                "step": idx + 1,
                "prompt_tokens": 120,
                "completion_tokens": 30,
                "reasoning_tokens": 6,
                "cost_usd": 0.0002,
                "truncated": False,
            }
        )
        return AssistantMessage(
            blocks=blocks,
            token_usage=TokenUsage(input=120, answer=30, reasoning=6),
        )

    async def _raw_create(self, req: dict[str, Any]) -> dict[str, Any]:
        return {
            "dumped": {
                "choices": [{"message": {"content": self.final_text}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 40, "completion_tokens": 10, "cost": 0.00005},
            },
            "latency_s": 0.01,
        }


def test_four_arm_permission_symmetry_and_e_tools_forbids_python() -> None:
    assert tuple(ALL_PHASE14_ARMS) == ("B_notes", "D_exec", "E_tools", "F_full")
    assert ARM_SPECS["B_notes"].can_exec_python is False and ARM_SPECS["B_notes"].has_prebuilt_tools is False
    assert ARM_SPECS["D_exec"].can_exec_python is True and ARM_SPECS["D_exec"].has_prebuilt_tools is False
    assert ARM_SPECS["E_tools"].can_exec_python is False and ARM_SPECS["E_tools"].has_prebuilt_tools is True
    assert ARM_SPECS["F_full"].can_exec_python is True and ARM_SPECS["F_full"].has_prebuilt_tools is True

    assert "run_python" not in ARM_SPECS["E_tools"].tool_names
    assert "run_python" in ARM_SPECS["F_full"].tool_names
    assert ARM_SPECS["E_tools"].auto_delta_summary is True
    assert ARM_SPECS["F_full"].auto_delta_summary is True
    assert ARM_SPECS["B_notes"].auto_delta_summary is False
    assert ARM_SPECS["D_exec"].auto_delta_summary is False

    add_e = build_phase14_addendum("E_tools", "general_collab")
    add_f = build_phase14_addendum("F_full", "general_collab")
    assert "Arbitrary Python/shell execution is disabled" in add_e
    assert "run_python" in add_f


def test_driver_e_tools_auto_delta_causal_visibility_and_direct_final() -> None:
    creds = ModelCredentials(api_key="dummy", base_url="http://localhost:1/v1", model="mock")
    step_script = [
        [
            (
                "state_update",
                {
                    "updates": [
                        {
                            "op": "add",
                            "kind": "offer",
                            "actor": "PartnerA",
                            "subject": "split",
                            "key": "alpha",
                            "value": 2,
                            "source_msg_id": "M0001",
                        }
                    ]
                },
            ),
            (
                "solve_options",
                {
                    "mode": "options",
                    "params": {"issues": {"plan": {"Plan2": [20, 22]}}},
                    "objective": "max_joint",
                },
            ),
        ],
        [
            (
                "simulate_branches",
                {
                    "actions": [{"name": "accept_plan2", "kind": "accept", "payoff": 20, "standing_payoff": 20}],
                },
            ),
            (
                "check_draft",
                {
                    "draft_message": "Let's finalize Plan2.",
                    "planned_action": "accept",
                },
            ),
        ],
        [
            (
                "submit_message",
                {
                    "message": "Let's finalize Plan2 cleanly.",
                    "initial_intention": "verify_before_accept",
                    "planned_action": "accept",
                    "planned_terms": "Plan2",
                    "cited_auto_summary_ids": ["M0001"],
                },
            )
        ],
    ]
    client = _MockStirrupClient(step_script=step_script, final_text="Plan2")
    driver = Phase14TurnDriver(
        creds=creds,
        model="mock",
        arm="E_tools",
        episode_id="ep_e_tools",
        role_name="SelfSeat",
        all_seats=["SelfSeat", "PartnerA"],
        client=client,
    )

    trace = asyncio.run(
        driver.run_turn(
            outer_round=1,
            system_prompt="You are SelfSeat. Max 4 rounds.",
            user_prompt="PartnerA wrote: I propose Plan2.",
            raw_channel_messages=[{"seat": "PartnerA", "text": "I propose Plan2.", "round": 1}],
        )
    )
    assert trace.auto_delta_text is not None
    assert "[AUTO STATE DELTA" in trace.auto_delta_text
    assert trace.optional_tool_calls_used == 4
    assert all(ev["result_seen_before_submit"] is True for ev in trace.tool_events if ev["tool"] != "submit_message")
    assert all(ev["ok"] is True for ev in trace.tool_events if ev["tool"] != "submit_message")
    assert trace.initial_intention == "verify_before_accept"

    fa = asyncio.run(driver.direct_final_answer(system_prompt="Sys", user_content="Final?"))
    assert fa["text"] == "Plan2"
    assert fa["meta"]["final_answer_tools_enabled"] is False
    assert fa["meta"]["final_answer_rewritten"] is False


def test_scheduler_real_overlap_429_single_pool_throttle_recovery_and_timeout_isolation() -> None:
    sched = AdaptivePoolScheduler(
        initial_concurrency=6,
        max_concurrency=8,
        min_concurrency=2,
        docker_max_concurrency=3,
        max_task_retries=2,
        coalesce_window_s=0.15,
        recovery_success_threshold=3,
        max_budget_usd=50.0,
    )

    # 1. Verify genuine concurrent overlap + single-task transient error (no global throttle)
    lock = threading.Lock()
    in_flight = 0
    max_in_flight = 0
    attempt_counts: dict[str, int] = {}

    def _worker_overlap(item: dict[str, Any]) -> dict[str, Any]:
        nonlocal in_flight, max_in_flight
        key = item["key"]
        with lock:
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)
            attempt_counts[key] = attempt_counts.get(key, 0) + 1
            cur_att = attempt_counts[key]
        time.sleep(0.05)
        try:
            if key == "transient_err" and cur_att == 1:
                raise TimeoutError("single task read timeout")
            return {"key": key, "cost_usd": 0.1}
        finally:
            with lock:
                in_flight -= 1

    items = [{"key": f"k{i}", "pool": "poolA", "est_cost_usd": 0.1} for i in range(6)]
    items.append({"key": "transient_err", "pool": "poolA", "est_cost_usd": 0.1})
    res = sched.run_all(items, _worker_overlap)
    assert res["completed_count"] == 7
    assert res["error_count"] == 0
    assert max_in_flight >= 4
    assert not any(e["event"] == "rate_limit_step_down" for e in res["pools"]["poolA"]["rate_limit_events"])
    assert res["pools"]["poolA"]["final_target_concurrency"] >= 6

    # 2. Verify HTTP 429 throttles ONLY poolA and recovers cleanly while poolB stays untouched
    sched2 = AdaptivePoolScheduler(
        initial_concurrency=8,
        max_concurrency=8,
        min_concurrency=2,
        docker_max_concurrency=2,
        max_task_retries=2,
        coalesce_window_s=0.05,
        recovery_success_threshold=3,
        max_budget_usd=50.0,
    )
    hits_429 = {"n": 0}

    def _worker_429(item: dict[str, Any]) -> dict[str, Any]:
        key = item["key"]
        if item["pool"] == "poolA" and key == "a0" and hits_429["n"] == 0:
            hits_429["n"] += 1
            raise RateLimitSignal("HTTP 429 rate limit", pool="poolA", retry_after_s=0.01)
        time.sleep(0.01)
        return {"key": key, "cost_usd": 0.1}

    mixed = (
        [{"key": f"a{i}", "pool": "poolA", "est_cost_usd": 0.1} for i in range(8)]
        + [{"key": f"b{i}", "pool": "poolB", "est_cost_usd": 0.1} for i in range(4)]
    )
    res2 = sched2.run_all(mixed, _worker_429)
    assert res2["completed_count"] == 12
    assert res2["error_count"] == 0
    assert any(e["event"] == "rate_limit_step_down" for e in res2["pools"]["poolA"]["rate_limit_events"])
    assert any(e["event"] == "rate_limit_recover_step_up" for e in res2["timeline"])
    assert res2["pools"]["poolA"]["final_target_concurrency"] > 4
    assert res2["pools"]["poolB"]["rate_limit_events"] == []


def test_budget_cap_fatal_auth_resume_dedup_and_serial_parallel_equivalence(tmp_path) -> None:
    # 1. Atomic budget cap rejects excess dispatch without negative remaining
    sched_b = AdaptivePoolScheduler(initial_concurrency=4, max_budget_usd=0.25)
    res_b = sched_b.run_all(
        [
            {"key": "u1", "pool": "p", "est_cost_usd": 0.15},
            {"key": "u2", "pool": "p", "est_cost_usd": 0.15},
        ],
        lambda it: {"key": it["key"], "cost_usd": 0.15},
    )
    assert res_b["completed_count"] == 1
    assert res_b["error_count"] == 1
    assert "budget" in res_b["errors"][0]["error"].lower()

    # 2. Fatal auth error is not retried
    calls = {"n": 0}

    def _auth_fail(it: dict[str, Any]) -> dict[str, Any]:
        calls["n"] += 1
        raise FatalQuotaOrAuthError("401 unauthorized")

    res_auth = AdaptivePoolScheduler(max_task_retries=3).run_all([{"key": "x", "pool": "p", "est_cost_usd": 0.1}], _auth_fail)
    assert calls["n"] == 1
    assert res_auth["error_count"] == 1

    # 3. Resume deduplication helper skips valid keys & keeps errors retryable
    ep_jsonl = tmp_path / "episodes.jsonl"
    append_jsonl_atomic(ep_jsonl, {"record_key": "k_ok", "pass": True, "error": None})
    append_jsonl_atomic(ep_jsonl, {"record_key": "k_err", "error": "timeout"})
    done = load_completed_keys(ep_jsonl)
    assert done == {"k_ok"}

    # 4. Serial vs parallel deterministic equivalence (zero cross-arm bleed)
    creds = ModelCredentials(api_key="dummy", base_url="http://localhost:1/v1", model="mock")

    def _run_deterministic_item(it: dict[str, Any]) -> dict[str, Any]:
        arm = it["arm"]
        script = [
            [("workspace_write", {"path": "memo.txt", "content": f"arm={arm}"})],
            [("submit_message", {"message": f"Msg for {arm}", "planned_action": "propose"})],
        ]
        cli = _MockStirrupClient(step_script=script, final_text="Done")
        drv = Phase14TurnDriver(
            creds=creds,
            model="mock",
            arm=arm,
            episode_id=f"eq_{arm}",
            role_name="SelfSeat",
            all_seats=["SelfSeat", "PeerSeat"],
            client=cli,
        )
        tr = asyncio.run(
            drv.run_turn(
                outer_round=1,
                system_prompt=f"System for {arm}",
                user_prompt="Turn 1",
                raw_channel_messages=[{"seat": "PeerSeat", "text": "Hi", "round": 1}],
            )
        )
        return {
            "arm": arm,
            "msg": tr.message_submitted,
            "files": drv.workspace.snapshot_files(),
            "auto_delta": tr.auto_delta_text is not None,
        }

    batch = [{"key": a, "pool": "p", "est_cost_usd": 0.01, "arm": a} for a in ALL_PHASE14_ARMS]
    serial_res = AdaptivePoolScheduler(initial_concurrency=1, max_concurrency=1).run_all(batch, _run_deterministic_item)
    par_res = AdaptivePoolScheduler(initial_concurrency=4, max_concurrency=4).run_all(batch, _run_deterministic_item)

    serial_map = {r["arm"]: r for r in serial_res["results"]}
    par_map = {r["arm"]: r for r in par_res["results"]}
    assert serial_map == par_map
    assert serial_map["B_notes"]["files"] == {"memo.txt": "arm=B_notes"}
    assert serial_map["E_tools"]["files"] == {"memo.txt": "arm=E_tools"}
    assert serial_map["B_notes"]["auto_delta"] is False
    assert serial_map["E_tools"]["auto_delta"] is True
