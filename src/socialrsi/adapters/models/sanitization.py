"""Provider response normalization and tool-argument sanitization."""
from __future__ import annotations

import html
import json
import re
from typing import Any

_DSML_MARKER_RE = re.compile(r"<\s*[｜|]?\s*DSML[^>]*>.*$", re.S)


def sanitize_dsml_text(value: str) -> str:
    """Strip any leaked DeepSeek <｜DSML｜> XML fragments from text or tool argument strings."""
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
        elif isinstance(v, dict):
            out[k] = sanitize_tool_args(v)
        else:
            out[k] = v
    return out


def sanitize_model_response(resp: dict[str, Any]) -> dict[str, Any]:
    """Strip leaked DSML artifacts from a normalized model/CI response dict."""
    if not isinstance(resp, dict):
        return resp
    out = dict(resp)
    if isinstance(out.get("text"), str):
        out["text"] = sanitize_dsml_text(out["text"])
    tcs = out.get("tool_calls")
    if isinstance(tcs, list):
        clean_tcs = []
        for tc in tcs:
            if isinstance(tc, dict):
                tc2 = dict(tc)
                if isinstance(tc2.get("input"), dict):
                    tc2["input"] = sanitize_tool_args(tc2["input"])
                clean_tcs.append(tc2)
            else:
                clean_tcs.append(tc)
        out["tool_calls"] = clean_tcs
    return out


# Compatibility alias
sanitize_ci_response = sanitize_model_response


def validate_tool_arguments(raw_args: Any) -> dict[str, Any]:
    """Parse and sanitize tool arguments from JSON string or dict."""
    if raw_args is None:
        return {}
    if isinstance(raw_args, str):
        parsed = json.loads(raw_args) if raw_args.strip() else {}
    elif isinstance(raw_args, dict):
        parsed = raw_args
    else:
        raise ValueError(f"Tool arguments must be a JSON object, got {type(raw_args).__name__}")
    if not isinstance(parsed, dict):
        raise ValueError("Tool arguments must decode to a JSON object")
    return sanitize_tool_args(parsed)
