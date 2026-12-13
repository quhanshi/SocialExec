"""Unified entry points to shared model client adapters."""
from __future__ import annotations

from socialrsi.runtime.client import LLMCallResult, LLMClient, sanitize_headers
from socialrsi.runtime.legacy_http import Phase9LLMClient, parse_first_tool_call
from socialrsi.runtime.stirrup import GatewayStirrupClient

__all__ = [
    "GatewayStirrupClient",
    "LLMCallResult",
    "LLMClient",
    "Phase9LLMClient",
    "parse_first_tool_call",
    "sanitize_headers",
]
