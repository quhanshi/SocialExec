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
from socialrsi.runtime.transport import raw_chat, raise_provider_failure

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
        return await raw_chat(self._client, kwargs, max_retries=self._max_retries)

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
            raise_provider_failure(raw, model=self._model)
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


