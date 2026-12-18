"""Arm T (tom_guide_adapted): explicit two-call ToM inference followed by action call."""
from __future__ import annotations

import json
from typing import Any

from socialrsi.agents.social_tom.methods import (
    METHOD_TOM_GUIDE,
    SOCIAL_TOM_BUDGET_POLICY,
    TurnBudgetMeter,
    extract_json_object,
    method_alias,
)
from socialrsi.agents.social_tom.turn_utils import TurnDecisionResult, parse_with_uniform_repair
from socialrsi.core.models import BudgetPolicy

_TOM_INFERENCE_SYSTEM = """You are Stage 1 (Social Mental-State Inference) of a ToM-Guided agent.
Given ONLY the current player's visible game state and history, infer a concise structured judgment about the other participant(s):
1. What information they likely know or do not know.
2. Their likely goal, preferences, or current intention.
3. Their likely next behavior or response.

Output STRICT JSON only with keys:
{
  "other_actors": ["..."],
  "inferred_knowledge": "...",
  "inferred_intent": "...",
  "expected_next_behavior": "...",
  "confidence": 0.0
}
Do not output your own action here."""


class ToMGuideAgent:
    """Two-call ToM-Guide adapted method with linked correlation_id and explicit judgment handoff."""

    method_id = METHOD_TOM_GUIDE

    def __init__(
        self,
        *,
        call_model: Any,
        model: str,
        reasoning_effort: str = "low",
        budget_policy: BudgetPolicy = SOCIAL_TOM_BUDGET_POLICY,
    ) -> None:
        self.call_model = call_model
        self.model = model
        self.reasoning_effort = reasoning_effort
        self.budget_policy = budget_policy

    def decide_turn(
        self,
        *,
        adapter: Any,
        state: Any,
        seat_name: str,
        turn_idx: int,
        tag_prefix: str,
    ) -> TurnDecisionResult:
        meter = TurnBudgetMeter(policy=self.budget_policy)
        correlation_id = f"{tag_prefix}/t{turn_idx}"
        system, base_messages = adapter.render_turn_prompt(state, seat_name)

        # Stage 1: Explicit ToM judgment strictly from visible SeatView prompt.
        tom_judgment_raw = ""
        tom_judgment_parsed: dict[str, Any] | None = None
        if meter.can_call_auxiliary(reserve_calls_for_closing=1, reserve_tokens_for_closing=2048):
            stage1_msgs = [
                *base_messages,
                {
                    "role": "user",
                    "content": (
                        "Stage 1 Task: Before selecting any action, analyze the other participant(s)' "
                        "knowledge, intent, and expected next behavior from the visible state above. "
                        "Return strict JSON only."
                    ),
                },
            ]
            max_tok_1 = meter.next_max_tokens(_TOM_INFERENCE_SYSTEM, stage1_msgs, reserve_tokens=2048)
            if max_tok_1 is not None:
                tag1 = f"{correlation_id}_tom_infer"
                resp1 = self.call_model(
                    self.model,
                    _TOM_INFERENCE_SYSTEM,
                    stage1_msgs,
                    tools=None,
                    reasoning_effort=self.reasoning_effort,
                    max_tokens=max_tok_1,
                    _role="evaluated",
                    tag=tag1,
                )
                meter.record_response(stage="tom_inference", raw_resp=resp1, is_auxiliary=True, tag=tag1)
                tom_judgment_raw = str(resp1.get("text") or "")
                tom_judgment_parsed = extract_json_object(tom_judgment_raw)

        # Serialize Stage 1 judgment explicitly for Stage 2 action call.
        if tom_judgment_parsed is not None:
            judgment_block = json.dumps(tom_judgment_parsed, ensure_ascii=False, sort_keys=True)
        elif tom_judgment_raw.strip():
            judgment_block = json.dumps({"raw_judgment": tom_judgment_raw.strip()[:1200]}, ensure_ascii=False)
        else:
            judgment_block = json.dumps({"status": "unavailable"}, ensure_ascii=False)

        stage2_msgs = [
            *base_messages,
            {
                "role": "user",
                "content": (
                    f"[TOM_GUIDE_JUDGMENT correlation_id={correlation_id}]\n"
                    f"{judgment_block}\n"
                    "[/TOM_GUIDE_JUDGMENT]\n"
                    "Stage 2 Task: Use the ToM judgment above together with the visible game rules "
                    "to select your final action in the exact required output format."
                ),
            },
        ]
        max_tok_2 = meter.next_max_tokens(system, stage2_msgs)
        if max_tok_2 is None:
            # Fallback to base messages without extra wrapper if tight on turn tokens.
            stage2_msgs = base_messages
            max_tok_2 = meter.next_max_tokens(system, stage2_msgs)
            if max_tok_2 is None:
                raise RuntimeError(f"Budget exhausted before Stage 2 action call: {meter.budget_exhausted_reason}")

        tag2 = f"{correlation_id}_tom_action"
        resp2 = self.call_model(
            self.model,
            system,
            stage2_msgs,
            tools=None,
            reasoning_effort=self.reasoning_effort,
            max_tokens=max_tok_2,
            _role="evaluated",
            tag=tag2,
        )
        meter.record_response(stage="tom_action", raw_resp=resp2, is_auxiliary=False, tag=tag2)
        initial_text = str(resp2.get("text") or "")

        action, final_text, err, cat, repaired, used_fb = parse_with_uniform_repair(
            adapter=adapter,
            state=state,
            seat_name=seat_name,
            system=system,
            messages=stage2_msgs,
            initial_text=initial_text,
            call_model=self.call_model,
            model=self.model,
            reasoning_effort=self.reasoning_effort,
            meter=meter,
            tag_prefix=correlation_id,
        )
        return TurnDecisionResult(
            method_id=self.method_id,
            method_alias=method_alias(self.method_id),
            seat_name=seat_name,
            turn_idx=turn_idx,
            raw_text=final_text,
            action=action,
            error_msg=err,
            error_category=cat,
            repair_attempted=repaired,
            used_fallback=used_fb,
            budget=meter.as_budget_dict(),
            call_records=meter.call_records,
            audit={
                "correlation_id": correlation_id,
                "tom_judgment_raw": tom_judgment_raw,
                "tom_judgment_parsed": tom_judgment_parsed,
                "action_input_judgment_block": judgment_block,
                "explicit_judgment": judgment_block,
                "proposed_action": action.payload if action else None,
                "submitted_action": {"name": action.name, "payload": action.payload} if action else None,
                "error_category": cat,
            },
        )
