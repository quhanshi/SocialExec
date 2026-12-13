"""Agent prompt assembly and speaking/private-tool turn loops."""
from __future__ import annotations

from socialrsi.agents.prompts import (
    DEFAULT_UNIVERSAL_SKILL_PATH,
    assemble_workspace_addendum,
    load_skill_text,
    skill_fingerprint,
    uses_skill,
)
from socialrsi.agents.tool_loop import (
    DEFAULT_CLOSING_PROMPT,
    ChatTurnOutcome,
    run_private_chat_turn,
)

__all__ = [
    "ChatTurnOutcome",
    "DEFAULT_CLOSING_PROMPT",
    "DEFAULT_UNIVERSAL_SKILL_PATH",
    "assemble_workspace_addendum",
    "load_skill_text",
    "run_private_chat_turn",
    "skill_fingerprint",
    "uses_skill",
]
