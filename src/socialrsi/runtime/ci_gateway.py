"""CI compatibility adapter: measure real response usage without modifying upstream.

Only active request scopes use the metered clients; historical runs retain their
original routing. The authoritative journal is separate from CI's summary logs.
"""
from __future__ import annotations

from contextvars import ContextVar
import os
import threading
import time

import httpx
import openai

from socialrsi.runtime.accounting import ACTIVE_REQUEST, record_request

_CAPTURE = ContextVar("ci_request_capture", default=None)
_CLIENTS = {}
_LOCK = threading.Lock()


def _on_request(request):
    if _CAPTURE.get() is not None:
        request.extensions["socialrsi_started"] = time.perf_counter()


def _on_response(response):
    cap = _CAPTURE.get()
    if cap is None:
        return
    status = response.status_code
    if 200 <= status < 300 and "text/event-stream" in response.headers.get("content-type", ""):
        # Let the upstream streaming parser consume the stream. Account once
        # from its final normalized usage if the gateway omits a charge.
        return
    usage, request_id = None, response.headers.get("x-request-id")
    try:
        response.read()
        body = response.json()
        if isinstance(body, dict):
            usage = body.get("usage")
            request_id = body.get("id") or request_id
    except (ValueError, httpx.HTTPError):
        pass
    row = record_request(model=cap["model"], alias=cap["alias"], role=cap["role"],
                         status=status, success=200 <= status < 300,
                         usage=usage, request_id=request_id,
                         elapsed_s=time.perf_counter()-response.request.extensions.get("socialrsi_started", cap["started"]))
    if row is not None:
        cap["rows"].append(row)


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
        # Actual key is only held in process memory, never stored in logs.
        cache_key = (cfg["base_url"], key)
        with _LOCK:
            if cache_key not in _CLIENTS:
                _CLIENTS[cache_key] = openai.OpenAI(
                    base_url=cfg["base_url"], api_key=key, max_retries=4, timeout=300,
                    http_client=openai.DefaultHttpxClient(event_hooks={"request": [_on_request], "response": [_on_response]}),
                )
            return _CLIENTS[cache_key]

    llm_mod._client = client
    # Shared controller governs dispatch via the request journal. Disable the
    # legacy estimate guard only inside the current request scope.
    original_spent = llm_mod.total_spent
    def total_spent():
        return 0.0 if ACTIVE_REQUEST.get() is not None else original_spent()
    llm_mod.total_spent = total_spent


def metered_ci_call(llm_mod, original, model, provider, *args, **kwargs):
    if ACTIVE_REQUEST.get() is None:
        return original(model, provider, *args, **kwargs)
    cfg = llm_mod.openai_compat_config(model) if provider == "openai_compat" else {}
    actual = cfg.get("model", model)
    scope = ACTIVE_REQUEST.get()
    role = ("judge" if "judge" in model.lower() else
            "partner" if "partner" in model.lower() else
            "evaluated" if scope is not None and actual == scope.evaluated_model else "ci_other")
    cap = dict(model=actual, alias=model, role=role, rows=[], started=time.perf_counter())
    token = _CAPTURE.set(cap)
    try:
        result, extra = original(model, provider, *args, **kwargs)
        successful = [r for r in cap["rows"] if r["ok"]]
        if not successful:
            # Fallback for a streamed response or a transport outside the hook.
            # CI's cost_usd is deliberately NOT a provider charge.
            row = record_request(model=actual, alias=model, role=role,
                                 usage={**(result.get("usage") or {}), **({"cost": extra["openrouter"]["billed_usd"]} if isinstance(extra,dict) and (extra.get("openrouter") or {}).get("billed_usd") is not None else {})}, success=True,
                                 request_id=extra.get("request_id") if isinstance(extra, dict) else None,
                                 elapsed_s=time.perf_counter()-cap["started"])
            if row:
                cap["rows"].append(row)
                successful.append(row)
        # Keep compatibility with upstream numeric fields. Unknown is zero ONLY
        # in its non-authoritative subtotal; requests.jsonl preserves unknown.
        result["cost_usd"] = sum(r["cost_usd"] or 0 for r in cap["rows"])
        return result, {**extra, "cost_origins": [r["cost_origin"] for r in cap["rows"]],
                        "actual_model": actual}
    except Exception:
        if not cap["rows"]:
            record_request(model=actual, alias=model, role=role, success=False,
                           elapsed_s=time.perf_counter()-cap["started"])
        raise
    finally:
        _CAPTURE.reset(token)


def configure_ci_env(*, credentials, usage_log, compat, judge_alias, budget_usd):
    """Publish benchmark-specific routes without copying provider setup into phases."""
    import json
    from pathlib import Path

    Path(usage_log).parent.mkdir(parents=True, exist_ok=True)
    os.environ.update({
        "SOCIALRSI_API_KEY": credentials.api_key,
        "HARNESS_USAGE_LOG": str(usage_log),
        "HARNESS_BUDGET_USD": str(budget_usd),
        "HARNESS_THINKING_HEADROOM": "16000",
        "HARNESS_EMPTY_RETRY_TOKENS": "16384",
        "HARNESS_JUDGE_MODEL": judge_alias,
        "HARNESS_SECOND_RATER": judge_alias,
        "HARNESS_TIEBREAK_RATER": judge_alias,
        "HARNESS_OPENAI_COMPAT": json.dumps(compat),
    })
