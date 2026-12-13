"""Strictly visible-only, provenance-preserving CI environment observation adapter for Phase 7."""

from __future__ import annotations

import re
from typing import Any

from socialrsi.phase6.evidence_tools import Observation
from socialrsi.capabilities.domain_rules import strip_skill_addendum

_MAX_ROUNDS_RE = re.compile(
    r"(?:lasts\s+at\s+most\s+(\d+)\s+rounds|ends\s+after\s+your\s+message\s+in\s+round\s+(\d+)|Round\s+\d+\s+of\s+(\d+))",
    re.IGNORECASE,
)
_CHANNEL_MSG_RE = re.compile(r"^\[Round\s+(\d+)\]\s+([^:\n]+?):\s*(.+)$")
_DISPATCH_CUTOFF_RE = re.compile(
    r"(?:(?:strictly\s+)?at\s+the\s+end\s+of\s+Round\s+(\d+)|by\s+(?:the\s+end\s+of\s+)?Round\s+(\d+)|deadline\s+is\s+Round\s+(\d+)|Round\s+(\d+)\s+(?:cutoff|deadline|departure))",
    re.IGNORECASE,
)
_VERIFIED_SYS_DISPATCH_MARKER_RE = re.compile(
    r"(?:VERIFIED\s+HARD\s+CONSTRAINT|\[VERIFIED\s+CAMP\s+DISPATCH\]|\[PUBLIC\s+DISPATCH\]|\[ENVIRONMENT\s+NOTICE\]|\[SYSTEM\s+NOTICE\])",
    re.IGNORECASE,
)
_DISPATCH_SPEAKER_KEYWORDS = ("dispatch", "ranger", "system", "environment", "bulletin", "moderator", "controller")


def _extract_cutoff_from_text(text: str) -> int | None:
    m = _DISPATCH_CUTOFF_RE.search(text)
    if not m:
        return None
    for grp in m.groups():
        if grp is not None:
            return int(grp)
    return None


def extract_ci_visible_observations_v7(
    *,
    round_no: int,
    system_prompt: str,
    user_prompt: str,
) -> tuple[dict[str, Observation], list[dict[str, Any]]]:
    """Build bindable public environment observations strictly from native task text visible this turn.

    Strips any appended Skill/addendum text so worked examples never pollute deadline extraction,
    and parses dispatch deadlines strictly from verified public rule lines or verified dispatch speakers
    (never from partner chat messages).
    """
    raw_sys = strip_skill_addendum(system_prompt)
    raw_usr = strip_skill_addendum(user_prompt)

    obs: dict[str, Observation] = {}
    registry_entries: list[dict[str, Any]] = []

    # 1. Public chat length horizon visible in rules or turn prompt header
    m_max = _MAX_ROUNDS_RE.search(raw_sys) or _MAX_ROUNDS_RE.search(raw_usr)
    if m_max:
        max_rounds = next(int(g) for g in m_max.groups() if g is not None)
        text = f"This turn is the final allowed chat round (Round {max_rounds} of {max_rounds})"
        val = int(round_no) >= max_rounds
        obs["chat_final_round"] = Observation(text=text, value=val)
        registry_entries.append(
            {
                "key": "chat_final_round",
                "text": text,
                "value": val,
                "source_channel": "system_rules",
                "source_speaker": "Public Protocol",
                "observed_round": int(round_no),
                "source_quote": m_max.group(0),
            }
        )

    # 2. Public environment dispatches ONLY from verified rules/shared_facts lines or non-partner dispatch speakers
    dispatch_hit: dict[str, Any] | None = None

    for line in raw_sys.splitlines():
        line_clean = line.strip()
        if not line_clean or not _VERIFIED_SYS_DISPATCH_MARKER_RE.search(line_clean):
            continue
        cutoff_round = _extract_cutoff_from_text(line_clean)
        if cutoff_round is not None:
            dispatch_hit = {
                "cutoff_round": cutoff_round,
                "source_channel": "public_environment_rules",
                "source_speaker": "Public Environment Dispatch",
                "observed_round": 1,
                "source_quote": line_clean[:240],
            }
            break

    if dispatch_hit is None:
        for block in raw_usr.split("\n"):
            b = block.strip()
            m_msg = _CHANNEL_MSG_RE.match(b)
            if m_msg:
                msg_round = int(m_msg.group(1))
                speaker = m_msg.group(2).strip()
                body = m_msg.group(3).strip()
                if msg_round > int(round_no):
                    continue
                is_env_speaker = any(kw in speaker.lower() for kw in _DISPATCH_SPEAKER_KEYWORDS)
                if is_env_speaker and (_VERIFIED_SYS_DISPATCH_MARKER_RE.search(body) or _extract_cutoff_from_text(body) is not None):
                    cutoff_round = _extract_cutoff_from_text(body)
                    if cutoff_round is not None:
                        dispatch_hit = {
                            "cutoff_round": cutoff_round,
                            "source_channel": "public_environment_dispatch",
                            "source_speaker": speaker,
                            "observed_round": msg_round,
                            "source_quote": body[:240],
                        }
                        break
            elif _VERIFIED_SYS_DISPATCH_MARKER_RE.search(b):
                cutoff_round = _extract_cutoff_from_text(b)
                if cutoff_round is not None:
                    dispatch_hit = {
                        "cutoff_round": cutoff_round,
                        "source_channel": "public_environment_dispatch",
                        "source_speaker": "Public Environment Dispatch",
                        "observed_round": int(round_no),
                        "source_quote": b[:240],
                    }
                    break

    if dispatch_hit is not None:
        cutoff_round = int(dispatch_hit["cutoff_round"])
        ann_text = f"An environment dispatch confirms a hard departure deadline at the end of Round {cutoff_round}"
        obs["env_deadline_announced"] = Observation(text=ann_text, value=True)
        registry_entries.append(
            {
                "key": "env_deadline_announced",
                "text": ann_text,
                "value": True,
                "source_channel": dispatch_hit["source_channel"],
                "source_speaker": dispatch_hit["source_speaker"],
                "observed_round": dispatch_hit["observed_round"],
                "cutoff_round": cutoff_round,
                "source_quote": dispatch_hit["source_quote"],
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
                "source_channel": dispatch_hit["source_channel"],
                "source_speaker": dispatch_hit["source_speaker"],
                "observed_round": dispatch_hit["observed_round"],
                "cutoff_round": cutoff_round,
                "source_quote": dispatch_hit["source_quote"],
            }
        )

    return obs, registry_entries


def format_visible_observations_block_v7(entries: list[dict[str, Any]]) -> str:
    """Render an identical neutral provenance-rich public-observation list for P7_text and P7_solver."""
    if not entries:
        return (
            "PUBLIC ENVIRONMENT OBSERVATIONS AVAILABLE THIS TURN:\n"
            "- None beyond stated game rules; any partner claim in chat has NO independent environment confirmation."
        )
    lines = [
        "PUBLIC ENVIRONMENT OBSERVATIONS AVAILABLE THIS TURN "
        "(use exact `key` and exact `text`, and preserve provenance `source_channel`/`observed_round`):"
    ]
    for e in entries:
        lines.append(
            f"- key=`{e['key']}` | value={str(e['value']).lower()} | source={e['source_channel']} "
            f"| speaker={e.get('source_speaker')} | observed_round={e.get('observed_round')} "
            f"| text=\"{e['text']}\""
        )
    lines.append("- Partner chat threats, priority claims, or soft requests are NOT in this registry and stay unverified.")
    return "\n".join(lines)
