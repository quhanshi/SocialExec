"""Shared turn decision data structures and uniform format-repair helpers."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from socialrsi.agents.social_tom.methods import TurnBudgetMeter
from socialrsi.core.models import Action


@dataclass
class TurnDecisionResult:
    """Complete auditable outcome of a single evaluated-seat turn."""

    method_id: str
    method_alias: str
    seat_name: str
    turn_idx: int
    raw_text: str
    action: Action | None
    error_msg: str | None
    error_category: str
    repair_attempted: bool
    used_fallback: bool
    budget: dict[str, Any]
    call_records: list[dict[str, Any]]
    audit: dict[str, Any] = field(default_factory=dict)


def parse_with_uniform_repair(
    *,
    adapter: Any,
    state: Any,
    seat_name: str,
    system: str,
    messages: list[dict[str, str]],
    initial_text: str,
    call_model: Any,
    model: str,
    reasoning_effort: str,
    meter: TurnBudgetMeter,
    tag_prefix: str,
) -> tuple[Action | None, str, str | None, str, bool, bool]:
    """Parse an action and run at most one uniform format-repair call if invalid."""
    action, err, cat = adapter.parse_action(state, seat_name, initial_text)
    if action is not None:
        return action, initial_text, None, "ok", False, False

    repair_attempted = False
    final_text = initial_text
    max_tok = meter.next_max_tokens(
        system,
        [*messages, {"role": "assistant", "content": initial_text}, {"role": "user", "content": adapter.format_repair_prompt(state, seat_name, err or "Invalid format")}],
    )
    if max_tok is not None:
        repair_attempted = True
        repair_msgs = [
            *messages,
            {"role": "assistant", "content": initial_text},
            {"role": "user", "content": adapter.format_repair_prompt(state, seat_name, err or "Invalid format")},
        ]
        resp = call_model(
            model,
            system,
            repair_msgs,
            tools=None,
            reasoning_effort=reasoning_effort,
            max_tokens=max_tok,
            _role="evaluated",
            tag=f"{tag_prefix}/repair",
        )
        meter.record_response(stage="format_repair", raw_resp=resp, is_auxiliary=False, tag=f"{tag_prefix}/repair")
        final_text = str(resp.get("text") or "")
        action, err2, cat2 = adapter.parse_action(state, seat_name, final_text)
        if action is not None:
            return action, final_text, None, "ok", True, False
        err, cat = err2, cat2

    fb = adapter.fallback_action(state, seat_name, err or "Parse failed")
    if fb is not None:
        return fb, final_text, err, cat, repair_attempted, True
    return None, final_text, err, cat, repair_attempted, False
