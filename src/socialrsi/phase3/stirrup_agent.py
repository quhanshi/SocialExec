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


def _extract_first_json_dict(text: str) -> dict[str, Any] | None:
    if not text or not text.strip():
        return None
    clean = re.sub(r"<think>.*?</think>", "", text, flags=re.IGNORECASE | re.DOTALL).strip()
    if clean.startswith("```"):
        lines = [ln for ln in clean.splitlines() if not ln.strip().startswith("```")]
        clean = "\n".join(lines).strip()
    for candidate in (clean,):
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    s = clean.find("{")
    e = clean.rfind("}")
    if 0 <= s < e:
        try:
            obj = json.loads(clean[s : e + 1])
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return None


def _structured_text_messages(
    messages: list[ChatMessage],
    tools: dict[str, Tool],
) -> list[dict[str, Any]]:
    """Project Stirrup ChatMessages cleanly into standard text chat messages for structured-text tool mode."""
    tool_specs = []
    for t in tools.values():
        schema = t.parameters.model_json_schema() if t.parameters is not None else {}
        props = list((schema.get("properties") or {}).keys())
        tool_specs.append(f"- `{t.name}`(args={props}): {t.description}")
    tool_guide = (
        "\n\nTOOL INVOCATION PROTOCOL (STRICT JSON ONLY):\n"
        "On each turn you MUST output ONE JSON object choosing either a tool call:\n"
        '  {"tool": "run_bash", "arguments": {"command": "<bash command>"}}\n'
        "OR finishing this social turn with your single channel reply:\n"
        '  {"tool": "submit_message", "arguments": {"judgment": "<short>", "evidence": "<short>", "action_intent": "<short>", "message": "<final channel reply <=120 words>"}}\n'
        "Available tools:\n" + "\n".join(tool_specs)
    )
    out: list[dict[str, Any]] = []
    for idx, m in enumerate(messages):
        if isinstance(m, SystemMessage):
            txt = m.content if isinstance(m.content, str) else str(m.content)
            out.append({"role": "system", "content": txt + (tool_guide if tools else "")})
        elif isinstance(m, UserMessage):
            txt = m.content if isinstance(m.content, str) else str(m.content)
            out.append({"role": "user", "content": txt})
        elif isinstance(m, AssistantMessage):
            txt = joined_text(m.blocks) or ""
            if not txt:
                calls = [b for b in m.blocks if isinstance(b, ToolCall)]
                if calls:
                    txt = json.dumps({"tool": calls[0].name, "arguments": json.loads(calls[0].arguments or "{}")})
            out.append({"role": "assistant", "content": txt})
        elif isinstance(m, ToolMessage):
            txt = m.content if isinstance(m.content, str) else str(m.content)
            out.append({"role": "user", "content": f"[TOOL RESULT `{m.name}` | ok={m.success}]:\n{txt}"})
    return out


class GatewayStirrupClient(StirrupLLMClient):
    """Stirrup-compatible LLM client backed by our OpenAI-compatible gateway with full telemetry."""

    def __init__(
        self,
        *,
        creds: ModelCredentials,
        model: str,
        max_tokens: int = 16384,
        context_window_tokens: int = 128_000,
        reasoning_effort: str | None = None,
        extra_body: dict[str, Any] | None = None,
        tool_protocol: Literal["native", "structured_text"] = "native",
        timeout_s: float = 180.0,
        max_retries: int = 4,
        raise_on_error: bool = False,
    ) -> None:
        self._creds = creds
        self._model = model
        self._max_tokens = max_tokens
        self._context_window_tokens = context_window_tokens
        self._reasoning_effort = reasoning_effort
        self._extra_body = extra_body
        self.tool_protocol = tool_protocol
        self._max_retries = max_retries
        self._raise_on_error = raise_on_error
        self._client = openai.AsyncOpenAI(
            api_key=creds.api_key,
            base_url=creds.base_url,
            timeout=timeout_s,
            max_retries=0,
        )
        self.call_logs: list[dict[str, Any]] = []

    @property
    def model_slug(self) -> str:
        return self._model

    @property
    def context_window_tokens(self) -> int:
        return self._context_window_tokens

    async def aclose(self) -> None:
        await self._client.close()

    async def _raw_create(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        last_exc: Exception | None = None
        last_status: int | None = None
        t0 = time.perf_counter()
        attempts = 0
        for attempt in range(1, self._max_retries + 2):
            attempts = attempt
            try:
                raw_resp = await self._client.chat.completions.with_raw_response.create(**kwargs)
                parsed = raw_resp.parse()
                latency_s = time.perf_counter() - t0
                dumped = parsed.model_dump()
                return {
                    "ok": True,
                    "dumped": dumped,
                    "latency_s": latency_s,
                    "attempts": attempt,
                    "status_code": raw_resp.status_code,
                    "error": None,
                }
            except openai.APIStatusError as exc:
                last_exc = exc
                last_status = exc.status_code
                retryable = exc.status_code in (408, 409, 429, 500, 502, 503, 504)
                if not retryable or attempt > self._max_retries:
                    break
            except (openai.APIConnectionError, openai.APITimeoutError, httpx.HTTPError, TypeError) as exc:
                last_exc = exc
                if isinstance(exc, TypeError) or attempt > self._max_retries:
                    break
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if attempt > self._max_retries:
                    break
            backoff = min(20.0, (1.5 ** (attempt - 1)) * 1.2 + random.uniform(0.0, 0.5))
            await asyncio.sleep(backoff)

        return {
            "ok": False,
            "dumped": {},
            "latency_s": time.perf_counter() - t0,
            "attempts": attempts,
            "status_code": last_status,
            "error": f"{type(last_exc).__name__}: {last_exc}" if last_exc else "UnknownError",
        }

    async def generate(self, messages: list[ChatMessage], tools: dict[str, Tool]) -> AssistantMessage:
        use_native = self.tool_protocol == "native" and bool(tools)
        wire_messages = (
            to_openai_messages(messages)
            if self.tool_protocol == "native"
            else _structured_text_messages(messages, tools)
        )
        req_kwargs: dict[str, Any] = {
            "model": self._model,
            "messages": wire_messages,
            "max_tokens": self._max_tokens,
        }
        if use_native:
            req_kwargs["tools"] = to_openai_tools(tools)
            req_kwargs["tool_choice"] = "auto"
        if self._reasoning_effort is not None:
            req_kwargs["reasoning_effort"] = self._reasoning_effort
        if self._extra_body is not None:
            req_kwargs["extra_body"] = self._extra_body

        raw = await self._raw_create(req_kwargs)
        if self._raise_on_error and not raw.get("ok", True):
            # Keep the reusable client independent of the Phase 14 scheduler.
            status = raw.get("status_code")
            raise RuntimeError(f"Model request failed ({'HTTP ' + str(status) if status is not None else 'no HTTP status'}).")
        dumped = raw["dumped"]
        choices = dumped.get("choices") or []
        choice = choices[0] if choices else {}
        msg = choice.get("message") or {}
        usage = dumped.get("usage") or {}
        finish_reason = choice.get("finish_reason")
        prompt_tok = int(usage.get("prompt_tokens") or 0)
        compl_tok = int(usage.get("completion_tokens") or 0)
        ctd = usage.get("completion_tokens_details") or {}
        reason_tok = int(ctd.get("reasoning_tokens") or 0)
        answer_tok = max(0, compl_tok - reason_tok)
        cost_usd = float(usage.get("cost") or 0.0)
        reasoning_text = msg.get("reasoning_content") or msg.get("reasoning")
        content_text = msg.get("content") or ""

        blocks: list[AssistantBlock] = []
        if reasoning_text:
            blocks.append(ReasoningBlock(content=str(reasoning_text)))

        parsed_tool_calls: list[ToolCall] = []
        if self.tool_protocol == "native":
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function") or {}
                parsed_tool_calls.append(
                    ToolCall.from_provider(
                        provider_id=tc.get("id") or f"tc_{uuid.uuid4().hex[:10]}",
                        name=str(fn.get("name") or ""),
                        arguments=str(fn.get("arguments") or "{}"),
                    )
                )
            if content_text:
                blocks.append(TextBlock(text=content_text))
            blocks.extend(parsed_tool_calls)
        else:
            obj = _extract_first_json_dict(content_text)
            if obj and isinstance(obj.get("tool"), str) and obj["tool"] in tools:
                tname = str(obj["tool"])
                targs = obj.get("arguments")
                if not isinstance(targs, dict):
                    targs = {k: v for k, v in obj.items() if k != "tool"}
                tc_obj = ToolCall.from_provider(
                    provider_id=f"st_{uuid.uuid4().hex[:10]}",
                    name=tname,
                    arguments=json.dumps(targs, ensure_ascii=False),
                )
                parsed_tool_calls.append(tc_obj)
                if content_text:
                    blocks.append(TextBlock(text=content_text))
                blocks.append(tc_obj)
            else:
                if content_text:
                    blocks.append(TextBlock(text=content_text))

        self.call_logs.append(
            {
                "ok": raw["ok"],
                "model": self._model,
                "returned_model": dumped.get("model"),
                "tool_protocol": self.tool_protocol,
                "finish_reason": finish_reason,
                "truncated": finish_reason in ("length", "max_tokens"),
                "prompt_tokens": prompt_tok,
                "completion_tokens": compl_tok,
                "reasoning_tokens": reason_tok,
                "answer_tokens": answer_tok,
                "cost_usd": cost_usd,
                "latency_s": round(raw["latency_s"], 4),
                "attempts": raw["attempts"],
                "error": raw["error"],
                "tool_calls": [{"name": c.name, "arguments": c.arguments[:500]} for c in parsed_tool_calls],
                "content_preview": content_text[:400],
            }
        )

        return AssistantMessage(
            blocks=blocks,
            token_usage=TokenUsage(input=prompt_tok, answer=answer_tok, reasoning=reason_tok),
        )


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
