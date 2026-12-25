"""CI compatibility gateway: measure real response usage without modifying upstream.

Only active request scopes use the metered clients; historical runs retain their
original routing. The authoritative journal is separate from CI's summary logs.
"""
from __future__ import annotations

from contextvars import ContextVar
import json
import os
from pathlib import Path
import threading
import time
from types import SimpleNamespace

import httpx
import openai
from openai.types.chat import ChatCompletion

from socialrsi.runtime.accounting import ACTIVE_REQUEST, guard_paid_request, pulse, record_request, streaming_enabled
from socialrsi.runtime.billing import budget_cause
from socialrsi.runtime.reasoning import diagnostic_text, reasoning_content, response_reasoning
from socialrsi.runtime.streaming import StreamInterruptedError, collect_sync

_CAPTURE = ContextVar("ci_request_capture", default=None)
_CLIENTS = {}
_LOCK = threading.Lock()


def _on_request(request):
    guard_paid_request()
    if _CAPTURE.get() is not None:
        request.extensions["socialrsi_started"] = time.perf_counter()
        cap = _CAPTURE.get()
        pulse("request_start", role=cap["role"], streaming=bool(cap.get("streaming_request")))


def _on_response(response):
    cap = _CAPTURE.get()
    if cap is None:
        return
    status = response.status_code
    if 200 <= status < 300 and (
        cap.get("streaming_request") or "text/event-stream" in response.headers.get("content-type", "")
    ):
        cap["stream_accepted"] = True
        return
    body, usage, request_id = None, None, response.headers.get("x-request-id")
    try:
        response.read()
        body = response.json()
        if isinstance(body, dict):
            usage = body.get("usage")
            request_id = body.get("id") or request_id
    except (ValueError, httpx.HTTPError):
        pass
    row = record_request(
        model=cap["model"],
        alias=cap["alias"],
        role=cap["role"],
        status=status,
        success=200 <= status < 300,
        usage=usage,
        reasoning_content=response_reasoning(body, api_key=cap.get("api_key")) if 200 <= status < 300 else None,
        request_id=request_id,
        elapsed_s=time.perf_counter() - response.request.extensions.get("socialrsi_started", cap["started"]),
    )
    if row is not None:
        cap["rows"].append(row)


class StreamingClient:
    """Scoped SDK proxy; the official CI parser still sees a ChatCompletion."""

    def __init__(self, client):
        self.client = client
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def __getattr__(self, name):
        return getattr(self.client, name)

    def with_options(self, **kwargs):
        return StreamingClient(self.client.with_options(**kwargs))

    def create(self, **kwargs):
        cap = _CAPTURE.get()
        if cap is None:
            return self.client.chat.completions.create(**kwargs)
        if kwargs.get("stream"):
            raise ValueError("Scoped CI client expects reconstructed completions")
        guard_paid_request()
        cap["streaming_request"] = True
        cap["stream_accepted"] = False
        started = time.perf_counter()
        start_rows = len(cap["rows"])
        try:
            stream = self.client.chat.completions.create(
                **{**kwargs, "stream": True, "stream_options": {"include_usage": True}}
            )
            cap["stream_accepted"] = True
            result = collect_sync(stream, kwargs.get("model", cap["model"]))
            try:
                response = ChatCompletion.model_validate(result)
            except Exception as exc:
                raise StreamInterruptedError(
                    "Reconstructed stream has invalid response schema", result.get("usage"), result.get("id"),
                    response_reasoning(result, api_key=cap.get("api_key"))
                ) from exc
            row = record_request(
                model=cap["model"],
                alias=cap["alias"],
                role=cap["role"],
                status=200,
                usage=result.get("usage"),
                reasoning_content=response_reasoning(result, api_key=cap.get("api_key")),
                request_id=result.get("id"),
                elapsed_s=time.perf_counter() - started,
            )
            if row is not None:
                cap["rows"].append(row)
            return response
        except Exception as exc:
            blocked = budget_cause(exc)
            if blocked is not None:
                raise blocked
            accepted = cap.get("stream_accepted", False)
            if accepted:
                row = record_request(
                    model=cap["model"],
                    alias=cap["alias"],
                    role=cap["role"],
                    status=200,
                    success=False,
                    usage=getattr(exc, "usage", None),
                    reasoning_content=diagnostic_text(getattr(exc, "reasoning_content", None), cap.get("api_key")),
                    request_id=getattr(exc, "request_id", None),
                    elapsed_s=time.perf_counter() - started,
                )
                if row is not None:
                    cap["rows"].append(row)
                if not isinstance(exc, StreamInterruptedError):
                    raise StreamInterruptedError(f"Accepted stream failed ({type(exc).__name__})") from exc
            elif len(cap["rows"]) == start_rows:
                row = record_request(
                    model=cap["model"],
                    alias=cap["alias"],
                    role=cap["role"],
                    status=getattr(exc, "status_code", None),
                    success=False,
                    elapsed_s=time.perf_counter() - started,
                )
                if row is not None:
                    cap["rows"].append(row)
            raise
        finally:
            cap["streaming_request"] = False
            pulse("request_end")


def install_ci_transport(llm_mod):
    """Use the same endpoint/model/SDK parameters; add response accounting hooks."""
    original = llm_mod._client

    def client(provider, model=""):
        if ACTIVE_REQUEST.get() is None or provider != "openai_compat":
            return original(provider, model)
        cfg = llm_mod.openai_compat_config(model)
        env = cfg.get("api_key_env")
        key = os.environ.get(env) if env else "EMPTY"
        if not key:
            raise RuntimeError(f"Missing API credential for {model}")
        cache_key = (cfg["base_url"], key)
        with _LOCK:
            if cache_key not in _CLIENTS:
                _CLIENTS[cache_key] = openai.OpenAI(
                    base_url=cfg["base_url"],
                    api_key=key,
                    max_retries=0,
                    timeout=300,
                    http_client=openai.DefaultHttpxClient(
                        event_hooks={"request": [_on_request], "response": [_on_response]}
                    ),
                )
            cached = _CLIENTS[cache_key]
        return StreamingClient(cached) if streaming_enabled() else cached

    llm_mod._client = client
    original_stream = getattr(llm_mod, "_stream_chat", None)
    if original_stream is not None:
        def stream_chat(client_obj, kwargs):
            if isinstance(client_obj, StreamingClient):
                return client_obj.create(**kwargs)
            return original_stream(client_obj, kwargs)

        llm_mod._stream_chat = stream_chat

    original_spent = llm_mod.total_spent

    def total_spent():
        return 0.0 if ACTIVE_REQUEST.get() is not None else original_spent()

    llm_mod.total_spent = total_spent


def metered_ci_call(llm_mod, original, model, provider, *args, **kwargs):
    if ACTIVE_REQUEST.get() is None:
        return original(model, provider, *args, **kwargs)
    guard_paid_request()
    cfg = llm_mod.openai_compat_config(model) if provider == "openai_compat" else {}
    actual = cfg.get("model", model)
    scope = ACTIVE_REQUEST.get()
    role = (
        "judge"
        if "judge" in model.lower()
        else "partner"
        if "partner" in model.lower()
        else "evaluated"
        if scope is not None and actual == scope.evaluated_model
        else "ci_other"
    )
    cap = dict(model=actual, alias=model, role=role, rows=[], started=time.perf_counter())
    if cfg.get("api_key_env"):
        cap["api_key"] = os.environ.get(cfg["api_key_env"])
    token = _CAPTURE.set(cap)
    try:
        result, extra = original(model, provider, *args, **kwargs)
        successful = [r for r in cap["rows"] if r["ok"]]
        if not successful:
            row = record_request(
                model=actual,
                alias=model,
                role=role,
                usage={
                    **(result.get("usage") or {}),
                    **(
                        {"cost": extra["openrouter"]["billed_usd"]}
                        if isinstance(extra, dict) and (extra.get("openrouter") or {}).get("billed_usd") is not None
                        else {}
                    ),
                },
                success=True,
                reasoning_content=(response_reasoning(result, api_key=cap.get("api_key"))
                                   or reasoning_content(result, api_key=cap.get("api_key"))),
                request_id=extra.get("request_id") if isinstance(extra, dict) else None,
                elapsed_s=time.perf_counter() - cap["started"],
            )
            if row:
                cap["rows"].append(row)
                successful.append(row)
        result["cost_usd"] = sum(r["cost_usd"] or 0 for r in cap["rows"])
        return result, {
            **extra,
            "cost_origins": [r["cost_origin"] for r in cap["rows"]],
            "actual_model": actual,
        }
    except Exception as exc:
        blocked = budget_cause(exc)
        if blocked is not None:
            raise blocked
        if not cap["rows"]:
            record_request(
                model=actual,
                alias=model,
                role=role,
                success=False,
                elapsed_s=time.perf_counter() - cap["started"],
            )
        raise
    finally:
        pulse("request_end")
        _CAPTURE.reset(token)


def configure_ci_env(*, credentials, usage_log, compat, judge_alias, budget_usd):
    """Publish benchmark-specific routes without copying provider setup into phases."""
    Path(usage_log).parent.mkdir(parents=True, exist_ok=True)
    os.environ.update(
        {
            "SOCIALRSI_API_KEY": credentials.api_key,
            "HARNESS_USAGE_LOG": str(usage_log),
            "HARNESS_BUDGET_USD": str(budget_usd),
            "HARNESS_THINKING_HEADROOM": "16000",
            "HARNESS_EMPTY_RETRY_TOKENS": "16384",
            "HARNESS_JUDGE_MODEL": judge_alias,
            "HARNESS_SECOND_RATER": judge_alias,
            "HARNESS_TIEBREAK_RATER": judge_alias,
            "HARNESS_OPENAI_COMPAT": json.dumps(compat),
        }
    )
