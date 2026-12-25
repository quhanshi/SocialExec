"""Diagnostic text returned by the provider, independent of action content and usage."""
from __future__ import annotations

import re

_CREDENTIAL = re.compile(r"(?i)(?:\bbearer\s+\S+|\bsk-[a-z0-9_.-]{16,})")


def reasoning_fragment(value) -> str:
    """Join structured fragments before final whitespace checks and redaction."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        # No encrypted data, signatures, opaque provider IDs or generated summaries.
        if value.get("type") in ("reasoning.encrypted", "reasoning.summary", "redacted_thinking",
                                 "encrypted", "summary", "signature", "signature_delta"):
            return ""
        for field in ("text", "thinking"):
            if isinstance(value.get(field), str):
                return value[field]
    if isinstance(value, list):
        return "".join(reasoning_fragment(part) for part in value if isinstance(part, (str, dict)))
    return ""


def diagnostic_text(text: str | None, api_key=None) -> str | None:
    if not isinstance(text, str) or not text.strip():
        return None
    if isinstance(api_key, str) and api_key:
        text = text.replace(api_key, "[REDACTED]")
    # Malformed optional Unicode must never invalidate an otherwise billable receipt.
    return _CREDENTIAL.sub("[REDACTED]", text).encode("utf-8", "replace").decode("utf-8")


def reasoning_content(message, *, api_key=None) -> str | None:
    """Use the first populated alias only. Do not infer anything from answer text or usage."""
    if not isinstance(message, dict):
        return None
    for name in ("reasoning_content", "reasoning", "thinking", "reasoning_details"):
        text = diagnostic_text(reasoning_fragment(message.get(name)), api_key)
        if text is not None:
            return text
    return None


def response_reasoning(response, *, api_key=None) -> str | None:
    """Capture the same first choice consumed by the action parser."""
    choices = response.get("choices") if isinstance(response, dict) else None
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return None
    return reasoning_content(choices[0].get("message"), api_key=api_key)


class ReasoningCoverage:
    """Physical responses with saved text, or only a positive provider token count."""
    def __init__(self):
        self.saved = self.tokens_only = 0

    def add(self, saved, tokens):
        if saved:
            self.saved += 1
        elif isinstance(tokens, (int, float)) and tokens > 0:
            self.tokens_only += 1

    def counts(self):
        return dict(reasoning_saved=self.saved, reasoning_tokens_only=self.tokens_only)
