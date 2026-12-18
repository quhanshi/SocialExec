"""Synchronous OpenAI-compatible gateway for the private chat turn loop."""

from __future__ import annotations

import asyncio
from contextvars import copy_context
import json
from typing import Any, Sequence

from openai import AsyncOpenAI

from socialrsi.adapters.models.sanitization import sanitize_dsml_text, validate_tool_arguments
from socialrsi.env import ModelCredentials
from socialrsi.runtime.accounting import amount, normalize_usage
from socialrsi.runtime.transport import raise_provider_failure, raw_chat


def _messages(system: str, history: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    if system:
        messages.append({"role": "system", "content": system})
    for message in history:
        if message["role"] == "tool_results":
            messages.extend(
                {"role": "tool", "tool_call_id": result["id"], "content": result["content"]}
                for result in message["results"]
            )
        elif message["role"] == "assistant" and message.get("tool_calls"):
            assistant = {
                "role": "assistant",
                "content": message.get("content") or None,
                "tool_calls": [
                    {
                        "id": call["id"],
                        "type": "function",
                        "function": {"name": call["name"], "arguments": json.dumps(call["input"], ensure_ascii=False)},
                    }
                    for call in message["tool_calls"]
                ],
            }
            if isinstance(message.get("reasoning_content"), str):
                assistant["reasoning_content"] = message["reasoning_content"]
            messages.append(assistant)
        else:
            messages.append(dict(message))
    return messages


class ToolChat:
    """Reuse one client and event loop on a synchronous episode worker."""

    def __init__(self, credentials: ModelCredentials) -> None:
        self.credentials = credentials

    def __enter__(self) -> ToolChat:
        self._client = AsyncOpenAI(
            api_key=self.credentials.api_key,
            base_url=self.credentials.base_url,
            max_retries=0,
            timeout=180.0,
        )
        self._runner = asyncio.Runner()
        return self

    def __exit__(self, *exc_info: Any) -> None:
        with self._runner:
            self._runner.run(self._client.close())

    def __call__(
        self,
        model: str,
        system: str,
        messages: Sequence[dict[str, Any]],
        tools: Sequence[dict[str, Any]] | None = None,
        *,
        reasoning_effort: str | None = None,
        max_tokens: int | None = None,
        _role: str = "evaluated",
        tag: str | None = None,  # Local turn label for scripts and traces, never an SDK argument.
        **kwargs: Any,
    ) -> dict[str, Any]:
        wire = {**kwargs, "model": model, "messages": _messages(system, messages)}
        if tools:
            wire["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": tool["name"],
                        "description": tool.get("description", ""),
                        "parameters": tool["input_schema"],
                    },
                }
                for tool in tools
            ]
        if max_tokens is not None:
            wire["max_tokens"] = max_tokens
        if reasoning_effort == "none" and "deepseek" in model.lower():
            wire["extra_body"] = {**(wire.get("extra_body") or {}), "thinking": {"type": "disabled"}}
        elif reasoning_effort is not None:
            wire["reasoning_effort"] = reasoning_effort

        # Carry the current request journal scope into the event loop on every call.
        raw = self._runner.run(raw_chat(self._client, wire, role=_role), context=copy_context())
        raise_provider_failure(raw, model=model)
        response = raw["dumped"]
        choices = response.get("choices")
        if not choices:
            raise RuntimeError("Model response has no choices")
        choice = choices[0]
        message = choice["message"]
        usage = response.get("usage") or {}
        tool_calls = [
            {
                "id": call["id"],
                "name": call["function"]["name"],
                "input": validate_tool_arguments(call["function"].get("arguments")),
            }
            for call in message.get("tool_calls") or []
        ]
        content = message.get("content") or ""
        cleaned = sanitize_dsml_text(content)
        result = {
            "text": cleaned,
            "text_diagnostics": {"raw_chars": len(content), "clean_chars": len(cleaned),
                                 "contains_dsml": "DSML" in content},
            "tool_calls": tool_calls,
            "usage": normalize_usage(usage),
            "cost_usd": amount(usage.get("cost")),
            "finish_reason": choice.get("finish_reason"),
        }
        if tool_calls:
            for key in ("reasoning_content", "reasoning", "thinking"):
                if isinstance(message.get(key), str):
                    result["reasoning_content"] = message[key]
                    break
        return result
