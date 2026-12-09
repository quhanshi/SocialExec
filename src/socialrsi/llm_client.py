"""Async OpenAI-compatible LLM client with retry, usage tracking, and safe logging."""

from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
import openai
from openai import AsyncOpenAI

from socialrsi.env import ModelCredentials, load_credentials

SAFE_HEADER_PREFIXES = (
    "x-request-id",
    "x-ratelimit",
    "ratelimit",
    "retry-after",
    "openai-",
    "x-cost",
    "x-usage",
    "cf-ray",
    "date",
    "content-type",
)


def sanitize_headers(headers: Any) -> dict[str, str]:
    """Extract only non-secret diagnostic headers from an HTTP response."""
    if not headers:
        return {}
    out: dict[str, str] = {}
    for k, v in headers.items():
        lk = str(k).lower()
        if any(bad in lk for bad in ("auth", "key", "token", "secret", "cookie")):
            continue
        if lk.startswith(SAFE_HEADER_PREFIXES):
            out[str(k)] = str(v)
    return out


@dataclass
class LLMCallResult:
    """Normalized record of a single LLM API call."""

    ok: bool
    requested_model: str
    returned_model: str | None = None
    content: str | None = None
    reasoning_content: str | None = None
    finish_reason: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    reasoning_tokens: int | None = None
    raw_usage: dict[str, Any] | None = None
    latency_s: float = 0.0
    attempts: int = 0
    error_type: str | None = None
    error_message: str | None = None
    status_code: int | None = None
    request_params: dict[str, Any] = field(default_factory=dict)
    response_headers: dict[str, str] = field(default_factory=dict)
    raw_message_extra: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "requested_model": self.requested_model,
            "returned_model": self.returned_model,
            "content": self.content,
            "reasoning_content": self.reasoning_content,
            "finish_reason": self.finish_reason,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "raw_usage": self.raw_usage,
            "latency_s": round(self.latency_s, 4),
            "attempts": self.attempts,
            "error_type": self.error_type,
            "error_message": self.error_message,
            "status_code": self.status_code,
            "request_params": self.request_params,
            "response_headers": self.response_headers,
            "raw_message_extra": self.raw_message_extra,
        }


def _extract_reasoning_fields(choice_dict: dict[str, Any], usage_dict: dict[str, Any] | None) -> tuple[str | None, int | None, dict[str, Any] | None]:
    msg = choice_dict.get("message") or {}
    reasoning_text: str | None = None
    for key in ("reasoning_content", "reasoning", "thinking"):
        val = msg.get(key)
        if isinstance(val, str) and val:
            reasoning_text = val
            break

    extra_keys = {
        k: v
        for k, v in msg.items()
        if k not in ("role", "content", "refusal", "tool_calls", "function_call", "audio", "annotations")
    }

    reasoning_tokens: int | None = None
    if isinstance(usage_dict, dict):
        details = usage_dict.get("completion_tokens_details")
        if isinstance(details, dict) and details.get("reasoning_tokens") is not None:
            reasoning_tokens = int(details["reasoning_tokens"])
        elif usage_dict.get("reasoning_tokens") is not None:
            reasoning_tokens = int(usage_dict["reasoning_tokens"])

    return reasoning_text, reasoning_tokens, (extra_keys or None)


class LLMClient:
    """Async OpenAI-compatible client with bounded concurrency and retries."""

    def __init__(
        self,
        credentials: ModelCredentials | None = None,
        *,
        concurrency: int = 8,
        timeout_s: float = 120.0,
        max_retries: int = 4,
    ) -> None:
        self.credentials = credentials or load_credentials()
        self.concurrency = concurrency
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self._semaphore = asyncio.Semaphore(concurrency)
        self._http_client = httpx.AsyncClient(timeout=timeout_s)
        self._client = AsyncOpenAI(
            api_key=self.credentials.api_key,
            base_url=self.credentials.base_url,
            timeout=timeout_s,
            max_retries=0,
            http_client=self._http_client,
        )

    async def close(self) -> None:
        await self._client.close()
        await self._http_client.aclose()

    async def __aenter__(self) -> LLMClient:
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self.close()

    async def list_models(self) -> dict[str, Any]:
        """Query GET /models without exposing credentials."""
        url = f"{self.credentials.base_url.rstrip('/')}/models"
        headers = {"Authorization": f"Bearer {self.credentials.api_key}"}
        try:
            resp = await self._http_client.get(url, headers=headers)
            payload: Any
            try:
                payload = resp.json()
            except Exception:
                payload = resp.text[:1000]
            return {
                "url": url,
                "status_code": resp.status_code,
                "headers": sanitize_headers(resp.headers),
                "payload": payload,
            }
        except Exception as exc:
            return {"url": url, "error": repr(exc)}

    async def chat_completion(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        max_tokens: int | None = 2048,
        temperature: float | None = None,
        top_p: float | None = None,
        reasoning_effort: str | None = None,
        response_format: dict[str, Any] | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> LLMCallResult:
        """Execute a chat completion call with retries on transient errors."""
        target_model = model or self.credentials.model
        kwargs: dict[str, Any] = {
            "model": target_model,
            "messages": messages,
        }
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        if temperature is not None:
            kwargs["temperature"] = temperature
        if top_p is not None:
            kwargs["top_p"] = top_p
        if reasoning_effort is not None:
            kwargs["reasoning_effort"] = reasoning_effort
        if response_format is not None:
            kwargs["response_format"] = response_format
        if extra_body is not None:
            kwargs["extra_body"] = extra_body

        safe_req_params = {k: v for k, v in kwargs.items() if k != "messages"}

        async with self._semaphore:
            last_exc: Exception | None = None
            last_status: int | None = None
            t0 = time.perf_counter()
            for attempt in range(1, self.max_retries + 2):
                try:
                    raw_resp = await self._client.chat.completions.with_raw_response.create(**kwargs)
                    resp_headers = sanitize_headers(raw_resp.headers)
                    parsed = raw_resp.parse()
                    latency_s = time.perf_counter() - t0
                    dumped = parsed.model_dump()
                    choices = dumped.get("choices") or []
                    first_choice = choices[0] if choices else {}
                    msg = first_choice.get("message") or {}
                    usage = dumped.get("usage")
                    reasoning_text, reasoning_tokens, msg_extra = _extract_reasoning_fields(
                        first_choice, usage
                    )
                    return LLMCallResult(
                        ok=True,
                        requested_model=target_model,
                        returned_model=dumped.get("model"),
                        content=msg.get("content"),
                        reasoning_content=reasoning_text,
                        finish_reason=first_choice.get("finish_reason"),
                        prompt_tokens=(usage or {}).get("prompt_tokens") if isinstance(usage, dict) else None,
                        completion_tokens=(usage or {}).get("completion_tokens") if isinstance(usage, dict) else None,
                        total_tokens=(usage or {}).get("total_tokens") if isinstance(usage, dict) else None,
                        reasoning_tokens=reasoning_tokens,
                        raw_usage=usage if isinstance(usage, dict) else None,
                        latency_s=latency_s,
                        attempts=attempt,
                        status_code=raw_resp.status_code,
                        request_params=safe_req_params,
                        response_headers=resp_headers,
                        raw_message_extra=msg_extra,
                    )
                except openai.APIStatusError as exc:
                    last_exc = exc
                    last_status = exc.status_code
                    retryable = exc.status_code in (408, 409, 429, 500, 502, 503, 504)
                    if not retryable or attempt > self.max_retries:
                        break
                except (openai.APIConnectionError, openai.APITimeoutError, httpx.HTTPError, TypeError) as exc:
                    last_exc = exc
                    # TypeError (e.g. unexpected SDK kwarg) should not retry
                    if isinstance(exc, TypeError) or attempt > self.max_retries:
                        break
                except Exception as exc:
                    last_exc = exc
                    if attempt > self.max_retries:
                        break

                backoff = min(30.0, (1.5 ** (attempt - 1)) * 1.5 + random.uniform(0.0, 0.75))
                await asyncio.sleep(backoff)

            latency_s = time.perf_counter() - t0
            return LLMCallResult(
                ok=False,
                requested_model=target_model,
                latency_s=latency_s,
                attempts=min(attempt, self.max_retries + 1),
                error_type=type(last_exc).__name__ if last_exc else "UnknownError",
                error_message=str(last_exc)[:1000] if last_exc else None,
                status_code=last_status,
                request_params=safe_req_params,
            )
