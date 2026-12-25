"""Historical synchronous AgentWorld LLM protocol adapter."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any
import requests
from socialrsi.runtime.reasoning import response_reasoning
from socialrsi.env import ModelCredentials

@dataclass
class Phase8LLMClient:
    """Synchronous OpenAI-compatible HTTP client with usage/cost telemetry."""

    creds: ModelCredentials
    model: str
    reasoning_effort: str | None = "low"
    timeout_s: float = 90.0
    call_logs: list[dict[str, Any]] = field(default_factory=list, repr=False)
    _session: requests.Session = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._session = requests.Session()
        # Prevent requests from reading ALL_PROXY=socks5h:// when PySocks is not installed.
        self._session.trust_env = False
        self._session.headers.update(
            {
                "Authorization": f"Bearer {self.creds.api_key}",
                "Content-Type": "application/json",
            }
        )
        raw_http = os.environ.get("HTTP_PROXY") or os.environ.get("ALL_PROXY") or ""
        raw_https = os.environ.get("HTTPS_PROXY") or raw_http
        proxies: dict[str, str] = {}
        for scheme, val in (("http", raw_http), ("https", raw_https)):
            if val:
                if val.startswith("socks5h://"):
                    proxies[scheme] = "http://" + val[len("socks5h://") :]
                elif val.startswith("socks5://"):
                    proxies[scheme] = "http://" + val[len("socks5://") :]
                elif val.startswith("socks4://"):
                    proxies[scheme] = "http://" + val[len("socks4://") :]
                else:
                    proxies[scheme] = val
        if proxies:
            self._session.proxies.update(proxies)

    def chat_tools(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_choice: str = "required",
    ) -> dict[str, Any]:
        url = f"{self.creds.base_url.rstrip('/')}/chat/completions"
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": tool_choice,
            "parallel_tool_calls": False,
        }
        if self.reasoning_effort is not None:
            payload["reasoning_effort"] = self.reasoning_effort

        last_err: Exception | None = None
        for attempt in range(1, 5):
            t0 = time.perf_counter()
            try:
                resp = self._session.post(url, json=payload, timeout=self.timeout_s)
                if resp.status_code == 400 and "parallel_tool_calls" in payload:
                    if "parallel_tool_calls" in resp.text.lower():
                        payload.pop("parallel_tool_calls", None)
                        resp = self._session.post(url, json=payload, timeout=self.timeout_s)
                resp.raise_for_status()
                body = resp.json()
                lat = round(time.perf_counter() - t0, 4)

                usage = body.get("usage") or {}
                details = usage.get("completion_tokens_details") or {}
                r_toks = details.get("reasoning_tokens")
                if r_toks is None:
                    r_toks = usage.get("reasoning_tokens")

                self.call_logs.append(
                    {
                        "ok": True,
                        "requested_model": self.model,
                        "returned_model": body.get("model"),
                        "reasoning_effort": self.reasoning_effort,
                        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                        "completion_tokens": int(usage.get("completion_tokens") or 0),
                        "reasoning_tokens": int(r_toks or 0),
                        "reasoning_content": response_reasoning(body, api_key=self.creds.api_key),
                        "total_tokens": int(usage.get("total_tokens") or 0),
                        "cost_usd": float(usage.get("cost") or 0.0),
                        "latency_s": lat,
                    }
                )
                return body
            except requests.RequestException as exc:
                lat = round(time.perf_counter() - t0, 4)
                last_err = exc
                status = getattr(getattr(exc, "response", None), "status_code", None)
                self.call_logs.append(
                    {
                        "ok": False,
                        "reasoning_content": None,
                        "attempt": attempt,
                        "requested_model": self.model,
                        "status_code": status,
                        "error": f"{type(exc).__name__}: {str(exc)[:180]}",
                        "latency_s": lat,
                    }
                )
                time.sleep(min(15, 3 * attempt))

        raise RuntimeError(f"LLM API failed after 4 attempts: {last_err}")

    def usage_summary(self) -> dict[str, Any]:
        ok_rows = [r for r in self.call_logs if r.get("ok")]
        err_rows = [r for r in self.call_logs if not r.get("ok")]
        return {
            "calls": len(self.call_logs),
            "ok_calls": len(ok_rows),
            "errors": len(err_rows),
            "returned_models": sorted(
                {str(r.get("returned_model")) for r in ok_rows if r.get("returned_model")}
            ),
            "prompt_tokens": sum(int(r.get("prompt_tokens") or 0) for r in ok_rows),
            "completion_tokens": sum(int(r.get("completion_tokens") or 0) for r in ok_rows),
            "reasoning_tokens": sum(int(r.get("reasoning_tokens") or 0) for r in ok_rows),
            "total_tokens": sum(int(r.get("total_tokens") or 0) for r in ok_rows),
            "cost_usd": round(sum(float(r.get("cost_usd") or 0.0) for r in ok_rows), 6),
            "mean_latency_s": round(
                sum(float(r.get("latency_s") or 0.0) for r in ok_rows) / max(1, len(ok_rows)),
                4,
            ),
        }

