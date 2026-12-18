"""Shared provider boundary. Only public text is subject to DSML filtering."""
from __future__ import annotations

import json
import re
from typing import Any


_DSML_BLOCK_RE = re.compile(
    r"<\s*｜+\s*DSML\s*｜+\s*(?:function_calls|tool_calls?|calls|invoke|parameter)\b.*$",
    re.S,
)
_DSML_ORPHAN_TAG_RE = re.compile(r"</?\s*｜+\s*DSML\s*｜+[^>]*>")


def sanitize_dsml_text(value: str) -> str:
    if not isinstance(value, str) or "｜" not in value or "DSML" not in value:
        return value
    cleaned = _DSML_ORPHAN_TAG_RE.sub("", _DSML_BLOCK_RE.sub("", value))
    return cleaned.strip() if cleaned != value else value


def validate_tool_arguments(raw_args: Any) -> dict[str, Any]:
    """Decode the argument object once. Code, whitespace and literal entities are data."""
    if raw_args is None:
        return {}
    if isinstance(raw_args, str):
        raw_args = json.loads(raw_args) if raw_args.strip() else {}
    if not isinstance(raw_args, dict):
        raise ValueError("Tool arguments must decode to a JSON object")
    return dict(raw_args)


# Historical import path for callers passing decoded argument objects.
sanitize_tool_args = validate_tool_arguments
