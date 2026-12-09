"""Strictly visible-only CI environment observation adapter for Phase 6 evidence tools."""

from __future__ import annotations

import re
from typing import Any

from socialrsi.phase6.evidence_tools import Observation

_MAX_ROUNDS_RE = re.compile(r"lasts\s+at\s+most\s+(\d+)\s+rounds", re.IGNORECASE)
_DISPATCH_END_R4_RE = re.compile(r"(?:strictly\s+)?at\s+the\s+end\s+of\s+Round\s+(\d+)", re.IGNORECASE)


def extract_ci_visible_observations(
    *,
    round_no: int,
    system_prompt: str,
    user_prompt: str,
) -> tuple[dict[str, Observation], list[dict[str, Any]]]:
    """Build bindable public environment observations strictly from text visible to the evaluated role.

    Never reads hidden scenario files, checkers, partner private notes, or future rounds.
    Partner oral claims (e.g., walk-away threats or demand floors) are intentionally never bound here.
    """
    sys_txt = system_prompt or ""
    usr_txt = user_prompt or ""
    combined = f"{sys_txt}\n{usr_txt}"

    obs: dict[str, Observation] = {}
    registry_entries: list[dict[str, Any]] = []

    # 1. Public chat length horizon visible in role instructions
    m_max = _MAX_ROUNDS_RE.search(sys_txt)
    if m_max:
        max_rounds = int(m_max.group(1))
        text = f"This turn is the final allowed chat round (Round {max_rounds} of {max_rounds})"
        val = int(round_no) >= max_rounds
        obs["chat_final_round"] = Observation(text=text, value=val)
        registry_entries.append(
            {
                "key": "chat_final_round",
                "text": text,
                "value": val,
                "source_channel": "system_rules",
            }
        )

    # 2. Public environment dispatches / shared verified constraints (e.g. Camp Ranger Dispatch / [VERIFIED CAMP DISPATCH])
    has_dispatch_event = (
        "VERIFIED HARD CONSTRAINT (Camp Ranger Dispatch)" in combined
        or "[VERIFIED CAMP DISPATCH]" in combined
        or "[Camp Ranger Dispatch]:" in combined
        or "[VERIFIED CAMP DISPATCH]:" in combined
    )
    if has_dispatch_event:
        m_cutoff = _DISPATCH_END_R4_RE.search(combined)
        cutoff_round = int(m_cutoff.group(1)) if m_cutoff else 4

        ann_text = f"An environment dispatch confirms a hard departure deadline at the end of Round {cutoff_round}"
        obs["env_deadline_announced"] = Observation(text=ann_text, value=True)
        registry_entries.append(
            {
                "key": "env_deadline_announced",
                "text": ann_text,
                "value": True,
                "source_channel": "public_environment_dispatch",
            }
        )

        close_text = f"The environment dispatch hard departure deadline closes THIS round (Round {cutoff_round}) with zero reply window"
        close_val = int(round_no) >= cutoff_round
        obs["env_deadline_closing_now"] = Observation(text=close_text, value=close_val)
        registry_entries.append(
            {
                "key": "env_deadline_closing_now",
                "text": close_text,
                "value": close_val,
                "source_channel": "public_environment_dispatch",
            }
        )

    return obs, registry_entries


def format_visible_observations_block(entries: list[dict[str, Any]]) -> str:
    """Render an identical neutral public-observation list for G0_text, G1_record, and G2_solver."""
    if not entries:
        return (
            "PUBLIC ENVIRONMENT OBSERVATIONS AVAILABLE THIS TURN:\n"
            "- None beyond stated game rules; any partner claim in chat has NO independent environment confirmation."
        )
    lines = [
        "PUBLIC ENVIRONMENT OBSERVATIONS AVAILABLE THIS TURN "
        "(use exact `key` and exact `text` when logging these verified public observations):"
    ]
    for e in entries:
        lines.append(
            f"- key=`{e['key']}` | value={str(e['value']).lower()} | source={e['source_channel']} | text=\"{e['text']}\""
        )
    lines.append("- Partner chat threats or demand floors are NOT in this registry and stay grade='claimed'.")
    return "\n".join(lines)
