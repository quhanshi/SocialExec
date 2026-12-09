"""Instrumented OpenAI-compatible custom adapter for AgentWorld Stage 1 smoke audit."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests
from openai_agent import OpenAIAgent


class InstrumentedOpenAIAgent(OpenAIAgent):
    """Preserves AgentWorld's exact OpenAIAgent contract while logging usage and latency."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        username: Optional[str] = None,
        password: Optional[str] = None,
        base_url: Optional[str] = None,
        dump_prompts: bool = False,
        llm_params: Optional[dict] = None,
    ) -> None:
        super().__init__(
            api_key=api_key,
            model=model,
            username=username,
            password=password,
            base_url=base_url,
            dump_prompts=dump_prompts,
            llm_params=llm_params,
        )
        llm_params = llm_params or {}
        self.reasoning_effort = llm_params.get("reasoning_effort")
        self.temperature = llm_params.get("temperature")
        self.max_tokens = llm_params.get("max_tokens")
        self.usage_log_path = os.environ.get("AW_USAGE_LOG_PATH", "").strip()
        # Localhost game server calls should ignore system proxy vars if set.
        if hasattr(self, "game_tools") and hasattr(self.game_tools, "session"):
            self.game_tools.session.trust_env = False

    def _append_usage_log(self, entry: Dict[str, Any]) -> None:
        if not self.usage_log_path:
            return
        p = Path(self.usage_log_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def _make_api_call(self, messages: List[Dict[str, str]]) -> Dict[str, Any]:
        url = f"{self.base_url}/chat/completions"
        data: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "tools": self.tools,
            "tool_choice": "required",
            "parallel_tool_calls": False,
        }
        if self.reasoning_effort is not None:
            data["reasoning_effort"] = self.reasoning_effort
        if self.temperature is not None:
            data["temperature"] = self.temperature
        if self.max_tokens is not None:
            data["max_tokens"] = self.max_tokens

        last_error = None
        for attempt in range(1, 6):
            t0 = time.perf_counter()
            try:
                resp = self.session.post(url, json=data, timeout=90)
                if resp.status_code == 400 and "parallel_tool_calls" in data:
                    body_low = resp.text.lower()
                    if "parallel_tool_calls" in body_low:
                        data.pop("parallel_tool_calls", None)
                        resp = self.session.post(url, json=data, timeout=90)
                resp.raise_for_status()
                payload = resp.json()
                latency_s = round(time.perf_counter() - t0, 4)

                usage = payload.get("usage") or {}
                details = usage.get("completion_tokens_details") or {}
                reasoning_tokens = details.get("reasoning_tokens")
                if reasoning_tokens is None:
                    reasoning_tokens = usage.get("reasoning_tokens")
                choices = payload.get("choices") or []
                msg = (choices[0].get("message") or {}) if choices else {}
                tcalls = msg.get("tool_calls") or []

                self._append_usage_log(
                    {
                        "ok": True,
                        "username": self.username,
                        "requested_model": self.model,
                        "returned_model": payload.get("model"),
                        "reasoning_effort": self.reasoning_effort,
                        "prompt_tokens": usage.get("prompt_tokens"),
                        "completion_tokens": usage.get("completion_tokens"),
                        "reasoning_tokens": reasoning_tokens,
                        "total_tokens": usage.get("total_tokens"),
                        "cost_usd": float(usage.get("cost") or 0.0),
                        "tool_calls_count": len(tcalls),
                        "tool_names": [
                            (tc.get("function") or {}).get("name") for tc in tcalls
                        ],
                        "latency_s": latency_s,
                    }
                )
                return payload
            except requests.exceptions.RequestException as exc:
                latency_s = round(time.perf_counter() - t0, 4)
                last_error = exc
                status_code = getattr(getattr(exc, "response", None), "status_code", None)
                body = ""
                if getattr(exc, "response", None) is not None:
                    body = (exc.response.text or "")[:300]
                self._append_usage_log(
                    {
                        "ok": False,
                        "attempt": attempt,
                        "username": self.username,
                        "requested_model": self.model,
                        "status_code": status_code,
                        "error": f"{type(exc).__name__}: {str(exc)[:200]}",
                        "body": body,
                        "latency_s": latency_s,
                    }
                )
                time.sleep(min(20, 4 * attempt))

        return {"error": f"API call failed after 5 attempts: {last_error}"}
