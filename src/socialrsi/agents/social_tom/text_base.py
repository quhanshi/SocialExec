"""Arm A (text_base): native single-call text baseline."""
from __future__ import annotations

from typing import Any

from socialrsi.agents.social_tom.methods import (
    METHOD_TEXT_BASE,
    FORECAST_CUE,
    FORECAST_METHODS,
    TEXT_VARIANTS,
    RESPONSE_CUE,
    SOCIAL_TOM_BUDGET_POLICY,
    TurnBudgetMeter,
    method_alias,
)
from socialrsi.agents.social_tom.review import ReviewOptions, SeatHistory, review_once
from socialrsi.agents.social_tom.turn_utils import PrivateForecast, TurnDecisionResult, parse_with_uniform_repair
from socialrsi.core.models import BudgetPolicy


class TextBaseAgent:
    """Native text seat agent using only seat-scoped prompt and uniform 1-shot repair."""

    method_id = METHOD_TEXT_BASE

    def __init__(
        self,
        *,
        call_model: Any,
        model: str,
        reasoning_effort: str = "low",
        budget_policy: BudgetPolicy = SOCIAL_TOM_BUDGET_POLICY,
        method_id: str = METHOD_TEXT_BASE,
        benchmark: str | None = None,
        seat: str | None = None,
        review_options: ReviewOptions | None = None,
    ) -> None:
        self.review_options = review_options
        self.seat_history = SeatHistory(benchmark, seat) if review_options else None
        self.method_id = method_id
        self.forecast = PrivateForecast() if method_id in FORECAST_METHODS else None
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
        system, messages = adapter.render_turn_prompt(state, seat_name)
        if self.seat_history:
            messages = self.seat_history.begin(messages, adapter, state, seat_name, turn_idx)
        if self.method_id in TEXT_VARIANTS:
            system += "\n\n" + RESPONSE_CUE
        if self.forecast:
            system += "\n\n" + FORECAST_CUE
            messages = self.forecast.begin(messages, seat_name)
        tag = f"{tag_prefix}/t{turn_idx}_text"
        max_tok = meter.next_max_tokens(system, messages)
        if max_tok is None:
            raise RuntimeError(f"Budget exhausted before text call: {meter.budget_exhausted_reason}")

        resp = self.call_model(
            self.model,
            system,
            messages,
            tools=None,
            reasoning_effort=self.reasoning_effort,
            max_tokens=max_tok,
            _role="evaluated",
            tag=tag,
        )
        record = meter.record_response(stage="text_action", raw_resp=resp, is_auxiliary=False, tag=tag)
        record.update(requested_effort=self.reasoning_effort, requested_max_tokens=max_tok)
        initial_text = str(resp.get("text") or "")
        action, final_text, err, cat, repaired, used_fb = parse_with_uniform_repair(
            adapter=adapter,
            state=state,
            seat_name=seat_name,
            system=system,
            messages=messages,
            initial_text=initial_text,
            call_model=self.call_model,
            model=self.model,
            reasoning_effort=self.reasoning_effort,
            meter=meter,
            tag_prefix=f"{tag_prefix}/t{turn_idx}",
            forecast=self.forecast,
        )
        review = {}
        if self.review_options:
            action, final_text, review = review_once(
                options=self.review_options, adapter=adapter, state=state, seat=seat_name,
                system=system, messages=messages, action=action, text=final_text, used_fallback=used_fb,
                call_model=self.call_model, model=self.model, effort=self.reasoning_effort,
                meter=meter, tag=f"{tag_prefix}/t{turn_idx}/review")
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
                **({"decision_review": review} if review else {}),
                **(self.forecast.audit(meter.model_calls) if self.forecast else {}),
                "explicit_judgment": "unknown",
                "proposed_action": action.payload if action else None,
                "submitted_action": {"name": action.name, "payload": action.payload} if action else None,
                "error_category": cat,
            },
        )
