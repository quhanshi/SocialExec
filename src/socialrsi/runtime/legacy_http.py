"""Thread-safe OpenAI-compatible HTTP client (legacy synchronous adapter)."""

from __future__ import annotations

import html
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import requests

from socialrsi.env import ModelCredentials, load_credentials

_DSML_MARKER_RE = re.compile(r"<\s*[｜|]?\s*DSML[^>]*>.*$", re.S)


def sanitize_dsml_text(value: str) -> str:
    """Strip any leaked DeepSeek <｜DSML｜> XML fragments from tool argument strings."""
    if not isinstance(value, str):
        return value
    cleaned = _DSML_MARKER_RE.sub("", value)
    if "</parameter" in cleaned:
        cleaned = cleaned.split("</parameter", 1)[0]
    if "<" in cleaned and "invoke" in cleaned:
        cleaned = cleaned.split("<", 1)[0]
    return html.unescape(cleaned).strip()


def sanitize_tool_args(args: dict[str, Any]) -> dict[str, Any]:
    """Sanitize string/list values inside parsed tool call arguments."""
    out: dict[str, Any] = {}
    for k, v in args.items():
        if isinstance(v, str):
            out[k] = sanitize_dsml_text(v)
        elif isinstance(v, list):
            out[k] = [sanitize_dsml_text(x) if isinstance(x, str) else x for x in v]
        else:
            out[k] = v
    return out


def _build_proxy_map() -> dict[str, str]:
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
    return proxies


@dataclass
class Phase9LLMClient:
    """Thread-safe OpenAI-compatible client with per-episode isolated usage logs."""

    model: str
    reasoning_effort: str | None = None
    temperature: float | None = None
    timeout_s: float = 90.0
    max_tokens: int = 2048
    creds: ModelCredentials = field(default_factory=load_credentials)
    call_logs: list[dict[str, Any]] = field(default_factory=list)
    _local: threading.local = field(default_factory=threading.local, init=False, repr=False)
    _log_lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _proxies: dict[str, str] = field(default_factory=_build_proxy_map, init=False, repr=False)

    def _get_session(self) -> requests.Session:
        sess = getattr(self._local, "session", None)
        if sess is None:
            sess = requests.Session()
            # Never read raw socks5h:// from env directly; use converted proxy map
            sess.trust_env = False
            sess.headers.update(
                {
                    "Authorization": f"Bearer {self.creds.api_key}",
                    "Content-Type": "application/json",
                }
            )
            if self._proxies:
                sess.proxies.update(self._proxies)
            self._local.session = sess
        return sess

    def _record_log(self, entry: dict[str, Any]) -> None:
        with self._log_lock:
            self.call_logs.append(entry)

    def chat_completion(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        response_format: dict[str, Any] | None = None,
        max_retries: int = 4,
    ) -> dict[str, Any]:
        url = f"{self.creds.base_url.rstrip('/')}/chat/completions"
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": self.max_tokens,
        }
        if tools is not None:
            payload["tools"] = tools
            payload["parallel_tool_calls"] = False
            if tool_choice is not None:
                payload["tool_choice"] = tool_choice
        if response_format is not None:
            payload["response_format"] = response_format
        if self.reasoning_effort is not None:
            payload["reasoning_effort"] = self.reasoning_effort
        if self.temperature is not None:
            payload["temperature"] = self.temperature

        sess = self._get_session()
        last_err: Exception | None = None
        for attempt in range(1, max_retries + 1):
            t0 = time.perf_counter()
            try:
                resp = sess.post(url, json=payload, timeout=self.timeout_s)
                if resp.status_code == 400:
                    low = resp.text.lower()
                    retried_400 = False
                    if "parallel_tool_calls" in payload and "parallel_tool_calls" in low:
                        payload.pop("parallel_tool_calls", None)
                        retried_400 = True
                    if "response_format" in payload and "response_format" in low:
                        payload.pop("response_format", None)
                        retried_400 = True
                    if retried_400:
                        resp = sess.post(url, json=payload, timeout=self.timeout_s)
                if resp.status_code in (429, 500, 502, 503, 504):
                    raise requests.HTTPError(
                        f"HTTP {resp.status_code}: {resp.text[:220]}", response=resp
                    )
                resp.raise_for_status()
                body = resp.json()
                lat = round(time.perf_counter() - t0, 4)
                usage = body.get("usage") or {}
                details = usage.get("completion_tokens_details") or {}
                r_toks = details.get("reasoning_tokens")
                if r_toks is None:
                    r_toks = usage.get("reasoning_tokens")
                self._record_log(
                    {
                        "ok": True,
                        "requested_model": self.model,
                        "returned_model": body.get("model"),
                        "reasoning_effort": self.reasoning_effort,
                        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                        "completion_tokens": int(usage.get("completion_tokens") or 0),
                        "reasoning_tokens": int(r_toks or 0),
                        "total_tokens": int(usage.get("total_tokens") or 0),
                        "cost_usd": float(usage.get("cost") or 0.0),
                        "latency_s": lat,
                    }
                )
                return body
            except (requests.RequestException, ValueError) as exc:
                lat = round(time.perf_counter() - t0, 4)
                last_err = exc
                status = getattr(getattr(exc, "response", None), "status_code", None)
                self._record_log(
                    {
                        "ok": False,
                        "attempt": attempt,
                        "requested_model": self.model,
                        "status_code": status,
                        "error": f"{type(exc).__name__}: {str(exc)[:180]}",
                        "latency_s": lat,
                    }
                )
                if attempt < max_retries:
                    time.sleep(min(2.0 ** attempt, 12.0))
        raise RuntimeError(
            f"Phase9LLMClient failed for {self.model} after {max_retries} attempts: {last_err}"
        )

    def usage_summary(self) -> dict[str, Any]:
        with self._log_lock:
            logs = list(self.call_logs)
        ok_logs = [c for c in logs if c.get("ok")]
        err_logs = [c for c in logs if not c.get("ok")]
        return {
            "calls": len(logs),
            "ok_calls": len(ok_logs),
            "errors": len(err_logs),
            "returned_models": sorted(
                {str(c["returned_model"]) for c in ok_logs if c.get("returned_model")}
            ),
            "prompt_tokens": sum(int(c.get("prompt_tokens") or 0) for c in ok_logs),
            "completion_tokens": sum(int(c.get("completion_tokens") or 0) for c in ok_logs),
            "reasoning_tokens": sum(int(c.get("reasoning_tokens") or 0) for c in ok_logs),
            "total_tokens": sum(int(c.get("total_tokens") or 0) for c in ok_logs),
            "cost_usd": round(sum(float(c.get("cost_usd") or 0.0) for c in ok_logs), 6),
            "mean_latency_s": round(
                sum(float(c.get("latency_s") or 0.0) for c in ok_logs) / max(len(ok_logs), 1),
                4,
            ),
        }


def parse_first_tool_call(body: dict[str, Any]) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """Extract first tool call cleanly (or JSON-action fallback from message content)."""
    choices = body.get("choices") or []
    if not choices:
        raise ValueError("Empty choices in chat completion response")
    msg = choices[0].get("message") or {}
    tcs = msg.get("tool_calls") or []
    if tcs:
        tc = tcs[0]
        fn = tc.get("function") or {}
        name = str(fn.get("name") or "").strip()
        raw_args = fn.get("arguments") or "{}"
        if isinstance(raw_args, dict):
            parsed = dict(raw_args)
        else:
            try:
                parsed = json.loads(raw_args)
            except Exception:
                cleaned = sanitize_dsml_text(str(raw_args))
                # Try recovering JSON object substring
                m = re.search(r"\{.*\}", cleaned, re.S)
                if not m:
                    raise ValueError(f"Unparseable tool arguments for {name}: {str(raw_args)[:160]}")
                parsed = json.loads(m.group(0))
        if not isinstance(parsed, dict):
            raise ValueError(f"Tool arguments for {name} did not decode to dict")
        return name, sanitize_tool_args(parsed), msg

    content = str(msg.get("content") or "").strip()
    m = re.search(r"\{.*\}", content, re.S)
    if m:
        obj = json.loads(m.group(0))
        if isinstance(obj, dict) and obj.get("action_type"):
            at = str(obj["action_type"]).lower()
            if at == "speak":
                to = obj.get("to") or []
                arg_text = str(obj.get("argument") or obj.get("message") or "")
                if to:
                    return "direct_message", {"recipients": to, "message": arg_text}, msg
                return "broadcast", {"message": arg_text}, msg
            if at == "none":
                return "pass_turn", {}, msg
            if at == "leave":
                return "finish", {"summary": str(obj.get("argument") or "done")}, msg
    raise ValueError(f"Model returned no tool_calls and no valid action JSON: {content[:160]}")
