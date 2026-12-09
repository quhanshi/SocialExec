"""Phase 13 2x2 permission symmetry, parallel-K accounting, zero injection, and anti-leakage tests."""

from __future__ import annotations

import asyncio
import json
from typing import Any
import unittest

from stirrup.core.models import AssistantMessage, ChatMessage, TextBlock, TokenUsage, ToolCall

from socialrsi.env import ModelCredentials
from socialrsi.phase13.config import (
    ALL_PHASE13_ARMS,
    ARM_SPECS,
    FROZEN_BUDGET,
    build_phase13_addendum,
    load_frozen_skill,
)
from socialrsi.phase13.driver import Phase13TurnDriver
from socialrsi.phase13.workspace import Phase13Workspace


class _FakeExecutor:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def execute(self, *, files: dict[str, bytes], code: str | None = None, script_path: str | None = None, timeout_s: float | None = None) -> dict[str, Any]:
        self.calls.append({"files": sorted(files.keys()), "code": code, "script_path": script_path})
        return {
            "ok": True,
            "exit_code": 0,
            "timed_out": False,
            "truncated": False,
            "elapsed_s": 0.01,
            "stdout": "computed_joint=42\n",
            "stderr": "",
            "sandbox_error": False,
            "error_message": None,
            "updated_files": dict(files),
        }


class _ScriptedStirrupClient:
    """Offline Stirrup LLMClient mock tracking exact seen tool outputs across inner steps."""

    def __init__(self, step_script: list[list[tuple[str, dict[str, Any]]]], final_text: str = "no agreement") -> None:
        self.step_script = step_script
        self.final_text = final_text
        self.max_tokens = FROZEN_BUDGET.max_tokens_per_turn
        self.context_window_tokens = FROZEN_BUDGET.context_window_tokens
        self.call_logs: list[dict[str, Any]] = []
        self.seen_messages_history: list[list[ChatMessage]] = []

    @property
    def model_slug(self) -> str:
        return "mock"

    async def generate(self, messages: list[ChatMessage], tools: dict[str, Any]) -> AssistantMessage:
        idx = len(self.seen_messages_history)
        self.seen_messages_history.append(list(messages))
        actions = self.step_script[idx] if idx < len(self.step_script) else [("submit_message", {"message": "Default reply"})]
        blocks = [
            ToolCall(call_id=f"c_{idx}_{j}", name=name, arguments=json.dumps(args))
            for j, (name, args) in enumerate(actions)
        ]
        self.call_logs.append(
            {
                "step": idx + 1,
                "tools": [a[0] for a in actions],
                "prompt_tokens": 100,
                "completion_tokens": 20,
                "reasoning_tokens": 5,
                "cost_usd": 0.0001,
                "truncated": False,
            }
        )
        return AssistantMessage(
            blocks=blocks,
            token_usage=TokenUsage(input=100, answer=20, reasoning=5),
        )

    async def _raw_create(self, req: dict[str, Any]) -> dict[str, Any]:
        return {
            "ok": True,
            "latency_s": 0.01,
            "dumped": {
                "choices": [{"finish_reason": "stop", "message": {"content": self.final_text}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 5, "cost": 0.00005, "completion_tokens_details": {}},
            },
        }


class Phase13ArmsAndDriverTests(unittest.TestCase):
    def test_identical_skill_and_permission_only_differences(self) -> None:
        base_skill, sha = load_frozen_skill()
        addenda = {arm: build_phase13_addendum(arm) for arm in ALL_PHASE13_ARMS}
        for arm, add in addenda.items():
            self.assertTrue(add.startswith(base_skill), f"Arm {arm} altered base SKILL body")
            self.assertNotIn("breakeven", add.lower())
            self.assertNotIn("analyze_options", add)

        self.assertEqual(ARM_SPECS["A_review"].tool_names, ("workspace_list", "workspace_read", "workspace_write", "submit_message"))
        self.assertEqual(ARM_SPECS["B_notes"].tool_names, ("workspace_list", "workspace_read", "workspace_write", "submit_message"))
        self.assertEqual(ARM_SPECS["C_exec_turn"].tool_names, ("workspace_list", "workspace_read", "workspace_write", "run_python", "submit_message"))
        self.assertEqual(ARM_SPECS["D_exec_persist"].tool_names, ("workspace_list", "workspace_read", "workspace_write", "run_python", "submit_message"))

    def test_turn_end_wipe_vs_persistence_and_no_prompt_injection(self) -> None:
        creds = ModelCredentials(api_key="dummy", base_url="http://localhost", model="dummy")
        for arm in ALL_PHASE13_ARMS:
            script_r1 = [
                [("workspace_write", {"path": "notes.txt", "content": "round1 memo"})],
                [("submit_message", {"message": "What are your priorities?", "initial_intention": "ask", "planned_action": "ask"})],
            ]
            client = _ScriptedStirrupClient(script_r1)
            fake_exec = _FakeExecutor() if arm in {"C_exec_turn", "D_exec_persist"} else None
            ws = Phase13Workspace(arm=arm, episode_id="ep1", role_name="Alice", executor=fake_exec)
            drv = Phase13TurnDriver(creds=creds, model="dummy", arm=arm, episode_id="ep1", role_name="Alice", workspace=ws, client=client)

            t1 = asyncio.run(drv.run_negotiation_turn(outer_round=1, system_prompt="SYS", user_prompt="RAW_PROMPT_R1"))
            self.assertEqual(t1.initial_intention, "ask")
            self.assertEqual(len(t1.workspace_after_before_wipe), 1)
            # Round 1 user prompt is passed verbatim without auto-injected state block
            first_user = [m.content for m in client.seen_messages_history[0] if m.role == "user"][0]
            self.assertEqual(first_user, "RAW_PROMPT_R1")

            if ARM_SPECS[arm].persist_across_turns:
                self.assertEqual(len(t1.workspace_files_end), 1)
                self.assertIn("notes.txt", ws.files)
            else:
                self.assertEqual(len(t1.workspace_files_end), 0)
                self.assertEqual(ws.files, {})

            # Round 2 sees no injected prior tool history in prompt
            client.step_script = [[("workspace_list", {})], [("submit_message", {"message": "Done."})]]
            client.seen_messages_history.clear()
            t2 = asyncio.run(drv.run_negotiation_turn(outer_round=2, system_prompt="SYS", user_prompt="RAW_PROMPT_R2"))
            r2_user_msgs = [m.content for m in client.seen_messages_history[0] if m.role == "user"]
            self.assertEqual(r2_user_msgs, ["RAW_PROMPT_R2"])
            self.assertNotIn("round1 memo", str(r2_user_msgs))

            # Final answer runs with zero tools and zero rewrite
            fa = asyncio.run(drv.direct_final_answer(system_prompt="SYS", user_content="FINAL_PROMPT"))
            self.assertFalse(fa["meta"]["final_answer_tools_enabled"])
            self.assertFalse(fa["meta"]["final_answer_rewritten"])
            self.assertEqual(fa["text"], "no agreement")

    def test_parallel_tool_calls_count_individually_toward_k_and_visibility(self) -> None:
        creds = ModelCredentials(api_key="dummy", base_url="http://localhost", model="dummy")
        # Step 1 fires 4 parallel calls; Step 2 fires 3 parallel calls -> 7th exceeds K=6 while submit still succeeds
        script = [
            [
                ("workspace_write", {"path": "a.txt", "content": "1"}),
                ("workspace_write", {"path": "b.txt", "content": "2"}),
                ("workspace_list", {}),
                ("run_python", {"code": "print(42)"}),
            ],
            [
                ("workspace_read", {"path": "a.txt"}),
                ("workspace_read", {"path": "b.txt"}),
                ("workspace_list", {}),  # 7th optional call -> must be rejected by K=6 budget
            ],
            [
                ("submit_message", {"message": "Verified 42."}),
            ],
        ]
        client = _ScriptedStirrupClient(script)
        ws = Phase13Workspace(arm="C_exec_turn", episode_id="ep_k", role_name="Ari", executor=_FakeExecutor())
        drv = Phase13TurnDriver(creds=creds, model="dummy", arm="C_exec_turn", episode_id="ep_k", role_name="Ari", workspace=ws, client=client)

        tr = asyncio.run(drv.run_negotiation_turn(outer_round=1, system_prompt="SYS", user_prompt="PROMPT"))
        self.assertEqual(tr.optional_tool_calls_used, FROZEN_BUDGET.max_optional_tool_calls_k)
        self.assertEqual(tr.message_submitted, "Verified 42.")
        exhausted = [ev for ev in tr.tool_events if ev.get("budget_exhausted")]
        self.assertEqual(len(exhausted), 1)
        self.assertTrue(all(ev["result_seen_before_submit"] for ev in tr.tool_events if ev["tool"] != "submit_message"))
        self.assertEqual(tr.initial_intention, "unknown")

    def test_parallel_submit_marks_tool_result_unseen_before_submit(self) -> None:
        creds = ModelCredentials(api_key="dummy", base_url="http://localhost", model="dummy")
        script = [
            [
                ("workspace_write", {"path": "x.txt", "content": "hello"}),
                ("submit_message", {"message": "Immediate send."}),
            ]
        ]
        client = _ScriptedStirrupClient(script)
        ws = Phase13Workspace(arm="B_notes", episode_id="ep_par", role_name="Ari")
        drv = Phase13TurnDriver(creds=creds, model="dummy", arm="B_notes", episode_id="ep_par", role_name="Ari", workspace=ws, client=client)

        tr = asyncio.run(drv.run_negotiation_turn(outer_round=1, system_prompt="SYS", user_prompt="PROMPT"))
        write_ev = [ev for ev in tr.tool_events if ev["tool"] == "workspace_write"][0]
        self.assertFalse(write_ev["result_seen_before_submit"])
