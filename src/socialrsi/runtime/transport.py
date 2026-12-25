"""Shared OpenAI-compatible async transport and error classification."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import os
import random
import time

import httpx
import openai

from socialrsi.env import wire_model
from socialrsi.runtime.reasoning import diagnostic_text, response_reasoning
from socialrsi.runtime.accounting import record_request, pulse, streaming_enabled, guard_paid_request
from socialrsi.runtime.streaming import collect_async, StreamInterruptedError


class RateLimitSignal(RuntimeError):
    def __init__(self, message, *, pool="default", retry_after_s=None):
        super().__init__(message)
        self.pool, self.retry_after_s = pool, retry_after_s


class FatalQuotaOrAuthError(RuntimeError):
    """Explicit credentials/balance failure. Never silently switch models."""


def retry_stream_disconnect_enabled() -> bool:
    """Allow at most one new request for an accepted stream with unknown usage."""
    return os.environ.get("SOCIALEXEC_RETRY_STREAM_DISCONNECT") == "1"


def retry_after_seconds(headers):
    if headers is None:
        return None
    try:
        ms = headers.get("retry-after-ms")
        if ms is not None:
            return max(0.0, float(ms)/1000)
        val = headers.get("retry-after")
        if val is not None:
            try:
                return max(0.0, float(val))
            except ValueError:
                return max(0.0, (parsedate_to_datetime(val)-datetime.now(timezone.utc)).total_seconds())
    except (ValueError, TypeError, OverflowError, OSError):
        return None
    return None


def classify_failure(status, message=""):
    text = str(message).lower()
    if status in (401,402,403) or any(x in text for x in (
        "insufficient_quota", "insufficient quota", "insufficient balance",
        "insufficient_balance", "invalid api key", "invalid_api_key",
        "budgetexceeded", "budget_exceeded", "budget exceeded", "http 401", "http 402", "http 403")):
        return "fatal"
    if status == 429 or any(x in text for x in ("429","rate limit","rate_limit","too many requests","rpm limit","tpm limit","concurrency limit")):
        return "limit"
    if status is None or status in (408,409) or status >= 500:
        return "retry"
    return "terminal"


def raise_provider_failure(raw, *, model="default"):
    if raw.get("ok", True):
        return
    status = raw.get("status_code")
    kind = raw.get("kind") or classify_failure(status, raw.get("error",""))
    msg = f"Model request failed (HTTP {status})" if status is not None else "Model request failed (no HTTP status)"
    if kind == "fatal":
        raise FatalQuotaOrAuthError(msg)
    if kind == "limit":
        raise RateLimitSignal(msg, pool=model, retry_after_s=raw.get("retry_after_s"))
    if kind == "stream_interrupted":
        raise StreamInterruptedError(raw.get("error") or "Interrupted stream")
    raise RuntimeError(msg)


def normalize_proxy_env():
    # Preserve the historical HTTP-proxy normalization.
    for key in ("HTTP_PROXY","HTTPS_PROXY","ALL_PROXY","http_proxy","https_proxy","all_proxy"):
        val = os.environ.get(key) or ""
        for prefix in ("socks5h://","socks5://","socks4://"):
            if val.startswith(prefix):
                os.environ[key] = "http://" + val[len(prefix):]
                break


async def raw_chat(client, kwargs, *, max_retries=4, backoff_base=1.2,
                   backoff_cap=20.0, jitter=0.5, track=True, role="evaluated"):
    """Historical raw-create shape plus classification and response headers."""
    started = time.perf_counter()
    model = kwargs.get("model","unknown")
    # An accepted stream can already be billed. Only opt in to one fresh request
    # for a network disconnect, never for malformed or incomplete model output.
    retry_disconnect = retry_stream_disconnect_enabled()
    for attempt in range(1, max_retries+2):
        guard_paid_request()
        t0 = time.perf_counter()
        status, headers, exc, kind = None, {}, None, None
        stream = streaming_enabled() and not kwargs.get("stream")
        pulse("request_start",role=role,streaming=stream)
        try:
            wire = {**kwargs,"stream":True,"stream_options":{"include_usage":True}} if stream else kwargs
            actual = wire_model(getattr(client, "base_url", ""), model)
            if actual != model:
                wire = {**wire, "model": actual}
            resp = await client.chat.completions.with_raw_response.create(**wire)
            status, headers = resp.status_code, getattr(resp, "headers", {})
            dumped = await collect_async(resp.parse(),model) if stream else resp.parse().model_dump()
        except StreamInterruptedError as err:
            exc, kind = err, "stream_interrupted"
        except openai.APIStatusError as err:
            exc, status, headers = err, err.status_code, err.response.headers
            kind = classify_failure(status, str(err))
        except (openai.APIConnectionError, openai.APITimeoutError, httpx.HTTPError) as err:
            exc, kind = err, "retry"
        except (TypeError, ValueError) as err:
            exc, kind = err, "terminal"
        else:
            row = record_request(model=model, role=role, usage=dumped.get("usage"),
                                 reasoning_content=response_reasoning(dumped, api_key=getattr(client, "api_key", None)),
                                 status=status, request_id=dumped.get("id") or headers.get("x-request-id"),
                                 elapsed_s=time.perf_counter()-t0) if track else None
            if row is not None and row["cost_usd"] is not None:
                if not isinstance(dumped.get("usage"), dict):
                    dumped["usage"] = {}
                dumped["usage"]["cost"] = row["cost_usd"]
            pulse("request_end")
            return dict(ok=True, dumped=dumped, latency_s=time.perf_counter()-started,
                        attempts=attempt, status_code=status, error=None, headers=headers, kind="ok")
        if stream and status == 200:
            kind = "stream_interrupted"
        if track:
            record_request(model=model, role=role, status=status, success=False,
                           usage=getattr(exc,"usage",None),
                           reasoning_content=diagnostic_text(getattr(exc, "reasoning_content", None),
                                                             getattr(client, "api_key", None)),
                           request_id=getattr(exc,"request_id",None) or headers.get("x-request-id"), elapsed_s=time.perf_counter()-t0)
        pulse("request_end")
        retry_after = retry_after_seconds(headers)
        cause = exc.__cause__ if isinstance(exc, StreamInterruptedError) else exc
        disconnected = (
            retry_disconnect and kind == "stream_interrupted" and status == 200
            and isinstance(cause, (openai.APIConnectionError, httpx.TransportError))
            and getattr(exc, "usage", None) is None
        )
        if attempt > max_retries or (kind not in ("retry","limit") and not disconnected):
            break
        delay = min(backoff_cap, (1.5**(attempt-1))*backoff_base + random.uniform(0,jitter))
        if disconnected:
            retry_disconnect = False
            delay = max(delay, min(5.0, backoff_cap))
        pulse("backoff",seconds=max(delay,retry_after or 0))
        await asyncio.sleep(max(delay, retry_after or 0))
    error = f"{type(exc).__name__}: {exc}"
    key = getattr(client, "api_key", None)
    if isinstance(key, str) and key:
        error = error.replace(key, "[REDACTED]")
    return dict(ok=False, dumped={}, latency_s=time.perf_counter()-started, attempts=attempt,
                status_code=status, error=error, headers=headers,
                kind=kind, retry_after_s=retry_after)
