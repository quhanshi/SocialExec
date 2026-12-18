"""Compatibility exports for the model adapters and older CI callers."""
from __future__ import annotations

from typing import Any

from socialrsi.runtime.model_text import sanitize_dsml_text, sanitize_tool_args, validate_tool_arguments

__all__ = ["sanitize_dsml_text", "sanitize_tool_args", "validate_tool_arguments",
           "sanitize_model_response", "sanitize_ci_response"]


def sanitize_model_response(resp: dict[str, Any]) -> dict[str, Any]:
    """Filter only public content. Leave structured calls intact."""
    if not isinstance(resp, dict):
        return resp
    out = dict(resp)
    if isinstance(out.get("text"), str):
        out["text"] = sanitize_dsml_text(out["text"])
    return out


sanitize_ci_response = sanitize_model_response
