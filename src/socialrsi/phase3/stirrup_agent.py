"""Stirrup v0.2.2 integration with OpenAI-compatible gateway and IsolatedDockerSandbox."""

from __future__ import annotations

import asyncio
import importlib.metadata
import json
import random
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx
import openai
from pydantic import BaseModel, Field
from stirrup import Agent, Tool, ToolResult, ToolUseCountMetadata
from stirrup.clients.utils import to_openai_messages, to_openai_tools
from stirrup.core.models import (
    AssistantBlock,
    AssistantMessage,
    ChatMessage,
    LLMClient as StirrupLLMClient,
    ReasoningBlock,
    SystemMessage,
    TextBlock,
    TokenUsage,
    ToolCall,
    ToolMessage,
    UserMessage,
    joined_text,
)
from stirrup.utils.logging import AgentLoggerBase

from socialrsi.env import ModelCredentials
from socialrsi.phase3.docker_bash import IsolatedDockerSandbox

STIRRUP_PACKAGE_VERSION = importlib.metadata.version("stirrup")


class BashParams(BaseModel):
    """Parameters for running a command inside the isolated episode Bash container."""

    command: str = Field(description="Bash shell command to execute inside /work (network disabled).")


class SubmitMessageParams(BaseModel):
    """Parameters for submitting the single official channel message for this negotiation turn."""

    message: str = Field(
        description="The exact single message (<=120 words) to post to the team/partner channel."
    )
    judgment: str = Field(
        default="",
        description="Brief private diagnosis of partner stance/constraint (e.g. 'bluff', 'credible_deadline', 'info_missing', 'cooperative', 'uncertain').",
    )
    evidence: str = Field(
        default="",
        description="Key observable numbers/lines supporting the judgment.",
    )
    action_intent: str = Field(
        default="",
        description="High-level strategic intent (e.g. 'ask_priorities', 'hold_optimal', 'accept_credible', 'propose_split').",
    )


class QuietStirrupLogger(AgentLoggerBase):
    """Minimal silent logger satisfying Stirrup AgentLoggerBase without noisy stdout spam."""

    def __init__(self) -> None:
        self.name = "stirrup"
        self.model = None
        self.max_turns = None
        self.depth = 0
        self.finish_params = None
        self.run_metadata = None
        self.output_dir = None

    def __enter__(self) -> "QuietStirrupLogger":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: object) -> None:
        return None

    def on_step(self, step: int, tool_calls: int = 0, input_tokens: int = 0, output_tokens: int = 0) -> None:
        return None

    def assistant_message(self, turn: int, max_turns: int, assistant_message: AssistantMessage) -> None:
        return None

    def user_message(self, user_message: UserMessage) -> None:
        return None

    def task_message(self, task: str | list[Any]) -> None:
        return None

    def tool_result(self, tool_message: ToolMessage) -> None:
        return None

    def context_summarization_start(self, pct_used: float, cutoff: float) -> None:
        return None

    def context_summarization_complete(self, summary: str, bridge: str) -> None:
        return None

    def debug(self, message: str, *args: object) -> None:
        return None

    def info(self, message: str, *args: object) -> None:
        return None

    def warning(self, message: str, *args: object) -> None:
        return None

    def error(self, message: str, *args: object) -> None:
        return None


# Stable historical names; provider integration is maintained in the foundation.
from socialrsi.runtime.stirrup import GatewayStirrupClient, _extract_first_json_dict, _structured_text_messages

@dataclass
class StirrupTurnTrace:
    outer_round: int
    message_submitted: str
    judgment: str
    evidence: str
    action_intent: str
    bash_calls: list[dict[str, Any]] = field(default_factory=list)
    llm_calls: list[dict[str, Any]] = field(default_factory=list)
    fallback_used: bool = False
    fallback_reason: str | None = None
    inner_llm_calls: int = 0
    bash_count: int = 0
    bash_errors: int = 0
    bash_timeouts: int = 0
    truncations: int = 0


class StirrupNegotiationDriver:
    """Runs one evaluated negotiation episode via Stirrup v0.2.2 + IsolatedDockerSandbox."""

    def __init__(
        self,
        *,
        creds: ModelCredentials,
        model: str,
        sandbox: IsolatedDockerSandbox,
        tool_protocol: Literal["native", "structured_text"] = "native",
        reasoning_effort: str | None = None,
        extra_body: dict[str, Any] | None = None,
        max_tokens: int = 16384,
        max_bash_per_turn: int = 5,
        max_inner_steps: int = 7,
    ) -> None:
        self.creds = creds
        self.model = model
        self.sandbox = sandbox
        self.tool_protocol = tool_protocol
        self.reasoning_effort = reasoning_effort
        self.extra_body = extra_body
        self.max_tokens = max_tokens
        self.max_bash_per_turn = max_bash_per_turn
        self.max_inner_steps = max_inner_steps
        self.turns: list[StirrupTurnTrace] = []
        self.client = GatewayStirrupClient(
            creds=creds,
            model=model,
            max_tokens=max_tokens,
            reasoning_effort=reasoning_effort,
            extra_body=extra_body,
            tool_protocol=tool_protocol,
        )

    async def aclose(self) -> None:
        await self.client.aclose()

    async def run_negotiation_turn(
        self,
        *,
        outer_round: int,
        system_prompt: str,
        user_prompt: str,
    ) -> StirrupTurnTrace:
        bash_trace: list[dict[str, Any]] = []
        calls_before = len(self.client.call_logs)

        def _exec_bash(params: BashParams) -> ToolResult[ToolUseCountMetadata]:
            if len(bash_trace) >= self.max_bash_per_turn:
                rec = {
                    "command": params.command,
                    "exit_code": None,
                    "timed_out": False,
                    "truncated": False,
                    "elapsed_s": 0.0,
                    "sandbox_error": True,
                    "error_message": f"Per-turn bash budget ({self.max_bash_per_turn}) exhausted",
                    "stdout": "",
                    "stderr": "",
                }
                bash_trace.append(rec)
                return ToolResult(
                    content=f"ERROR: per-turn bash budget ({self.max_bash_per_turn}) exhausted. Call submit_message immediately.",
                    success=False,
                    metadata=ToolUseCountMetadata(),
                )
            res = self.sandbox.exec_bash(params.command)
            bash_trace.append(
                {
                    "command": res.command,
                    "exit_code": res.exit_code,
                    "timed_out": res.timed_out,
                    "truncated": res.truncated,
                    "elapsed_s": round(res.elapsed_s, 4),
                    "sandbox_error": res.sandbox_error,
                    "error_message": res.error_message,
                    "stdout": res.stdout,
                    "stderr": res.stderr,
                }
            )
            return ToolResult(
                content=res.format_for_agent(),
                success=not res.sandbox_error,
                metadata=ToolUseCountMetadata(),
            )

        def _submit(params: SubmitMessageParams) -> ToolResult[ToolUseCountMetadata]:
            if not params.message or not params.message.strip():
                return ToolResult(
                    content="ERROR: message must be non-empty.",
                    success=False,
                    metadata=ToolUseCountMetadata(),
                )
            return ToolResult(content="submitted", success=True, metadata=ToolUseCountMetadata())

        bash_tool = Tool[BashParams, ToolUseCountMetadata](
            name="run_bash",
            description=(
                "Execute a Bash command in the persistent isolated Linux /work directory "
                "(network disabled; Python 3.12 available). Use to inspect /work/visible_context.json, "
                "inspect /work/inherited/* scripts, or run verification/payoff calculators."
            ),
            parameters=BashParams,
            executor=_exec_bash,
        )
        submit_tool = Tool[SubmitMessageParams, ToolUseCountMetadata](
            name="submit_message",
            description="Submit your single official negotiation message for this turn and record brief diagnosis.",
            parameters=SubmitMessageParams,
            executor=_submit,
        )

        agent = Agent(
            client=self.client,
            name="p3_negotiator",
            max_turns=self.max_inner_steps,
            system_prompt=system_prompt,
            tools=[bash_tool],
            finish_tool=submit_tool,
            run_sync_in_thread=True,
            block_successive_assistant_messages=True,
            logger=QuietStirrupLogger(),
        )

        finish_params: SubmitMessageParams | None = None
        history: Any = []
        fallback_used = False
        fallback_reason: str | None = None

        async with agent.session(cache_on_interrupt=False) as sess:
            finish_params, history, _ = await sess.run(user_prompt)

        turn_calls = self.client.call_logs[calls_before:]
        submitted_msg = ""
        judgment = ""
        evidence = ""
        action_intent = ""

        if isinstance(finish_params, SubmitMessageParams) and finish_params.message.strip():
            submitted_msg = finish_params.message.strip()
            judgment = finish_params.judgment.strip()
            evidence = finish_params.evidence.strip()
            action_intent = finish_params.action_intent.strip()
        else:
            fallback_used = True
            fallback_reason = "truncation" if any(c.get("truncated") for c in turn_calls) else "budget_exhausted_no_submit"
            # Issue one explicit tool-free fallback call asking directly for plain reply text
            fb_msgs = [
                {"role": "system", "content": system_prompt + "\n\nRespond with ONLY your plain channel message (<=120 words). Do not call tools."},
                {"role": "user", "content": user_prompt + "\n\nSubmit ONLY your final negotiation message text now."},
            ]
            fb_req: dict[str, Any] = {"model": self.model, "messages": fb_msgs, "max_tokens": 1200}
            if self.reasoning_effort is not None:
                fb_req["reasoning_effort"] = self.reasoning_effort
            raw_fb = await self.client._raw_create(fb_req)
            dumped = raw_fb["dumped"]
            choices = dumped.get("choices") or []
            fb_txt = ((choices[0].get("message") or {}).get("content") or "").strip() if choices else ""
            if fb_txt:
                submitted_msg = fb_txt
            elif turn_calls and turn_calls[-1].get("content_preview"):
                submitted_msg = str(turn_calls[-1]["content_preview"]).strip()
            else:
                submitted_msg = "(no message)"
                fallback_reason = "empty_reply"

        trace = StirrupTurnTrace(
            outer_round=outer_round,
            message_submitted=submitted_msg,
            judgment=judgment,
            evidence=evidence,
            action_intent=action_intent,
            bash_calls=bash_trace,
            llm_calls=turn_calls,
            fallback_used=fallback_used,
            fallback_reason=fallback_reason,
            inner_llm_calls=len(turn_calls),
            bash_count=len(bash_trace),
            bash_errors=sum(1 for b in bash_trace if (b["exit_code"] not in (0, None)) or b["sandbox_error"]),
            bash_timeouts=sum(1 for b in bash_trace if b["timed_out"]),
            truncations=sum(1 for c in turn_calls if c.get("truncated")),
        )
        self.turns.append(trace)
        return trace

    async def direct_final_answer(
        self,
        *,
        system_prompt: str,
        user_content: str,
        max_tokens: int = 3500,
    ) -> dict[str, Any]:
        """Run CI runner's post-channel final_answer call cleanly via host gateway (no bash needed)."""
        req: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            "max_tokens": max_tokens,
        }
        if self.reasoning_effort is not None:
            req["reasoning_effort"] = self.reasoning_effort
        raw = await self.client._raw_create(req)
        dumped = raw["dumped"]
        choices = dumped.get("choices") or []
        choice = choices[0] if choices else {}
        msg = choice.get("message") or {}
        usage = dumped.get("usage") or {}
        ctd = usage.get("completion_tokens_details") or {}
        return {
            "text": msg.get("content") or "",
            "cost_usd": float(usage.get("cost") or 0.0),
            "meta": {
                "finish_reason": choice.get("finish_reason"),
                "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                "completion_tokens": int(usage.get("completion_tokens") or 0),
                "reasoning_tokens": int(ctd.get("reasoning_tokens") or 0),
                "latency_s": round(raw["latency_s"], 4),
            },
        }
