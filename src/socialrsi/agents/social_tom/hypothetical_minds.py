"""Arm H (hypothetical_minds_adapted): multi-hypothesis prediction, scoring, revision & action."""
from __future__ import annotations

from dataclasses import dataclass, field
from socialrsi.workspace.hanabi_faces import visible_move
import json
from typing import Any, Callable

from socialrsi.agents.social_tom.methods import (
    METHOD_HYPOTHETICAL_MINDS,
    SOCIAL_TOM_BUDGET_POLICY,
    TurnBudgetMeter,
    extract_json_object,
    method_alias,
)
from socialrsi.agents.social_tom.turn_utils import TurnDecisionResult, parse_with_uniform_repair
from socialrsi.core.models import Action, BudgetPolicy

MAX_HYPOTHESES = 3
PRIOR_SCORE = 0.5
REVISION_CADENCE = 3


@dataclass
class HypothesisRecord:
    """Single maintained hypothesis about other participants' strategy/beliefs."""

    hyp_id: str
    target_actor: str
    summary: str
    score: float = PRIOR_SCORE
    observed_evals: int = 0
    total_match_sum: float = 0.0
    created_at_turn: int = 1
    last_revised_turn: int = 1

    def update_score(self, match_score: float) -> tuple[float, float]:
        before = self.score
        self.observed_evals += 1
        self.total_match_sum += float(match_score)
        # Bayesian/smoothed running update anchored by 1 prior pseudo-observation at PRIOR_SCORE.
        self.score = round((PRIOR_SCORE + self.total_match_sum) / (1.0 + self.observed_evals), 4)
        return before, self.score

    def to_dict(self) -> dict[str, Any]:
        return {
            "hyp_id": self.hyp_id,
            "target_actor": self.target_actor,
            "summary": self.summary,
            "score": self.score,
            "observed_evals": self.observed_evals,
            "created_at_turn": self.created_at_turn,
            "last_revised_turn": self.last_revised_turn,
        }


class HypothesisModule:
    """Maintains up to K=3 explicit hypotheses, forms pre-feedback predictions, and scores feedback.

    Cleanly decoupled from ActionModule so future H+Notes / H+CodeAct / H+SocialExec
    experiments can swap ActionModule without changing hypothesis tracking or scoring.
    """

    def __init__(self, *, max_hypotheses: int = MAX_HYPOTHESES) -> None:
        self.max_hypotheses = max_hypotheses
        self.hypotheses: list[HypothesisRecord] = []
        self.pending_predictions: list[dict[str, Any]] = []
        self.next_hyp_seq: int = 1
        self.observed_turn_counter: int = 0
        self.last_own_action: Action | None = None

    def _alloc_id(self) -> str:
        hid = f"H{self.next_hyp_seq}"
        self.next_hyp_seq += 1
        return hid

    def evaluate_pending(
        self,
        *,
        adapter: Any,
        state: Any,
        seat_name: str,
        turn_idx: int,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Evaluate all pending pre-feedback predictions against observable feedback."""
        if not self.pending_predictions:
            return [], False
        updates: list[dict[str, Any]] = []
        mismatch_detected = False
        any_observed = False
        hyp_by_id = {h.hyp_id: h for h in self.hypotheses}

        for pred in self.pending_predictions:
            hid = str(pred.get("hyp_id") or "")
            hyp = hyp_by_id.get(hid)
            fb = adapter.extract_observable_feedback(state, seat_name, pred, self.last_own_action)
            status = str(fb.get("status") or "unobservable")
            score_before = hyp.score if hyp is not None else None
            score_after = score_before
            if status == "observed" and hyp is not None:
                any_observed = True
                match_score = float(fb.get("match_score") if fb.get("match_score") is not None else (1.0 if fb.get("matched") else 0.0))
                score_before, score_after = hyp.update_score(match_score)
                if fb.get("matched") is False or match_score < 0.5:
                    mismatch_detected = True
            updates.append({
                "hyp_id": hid,
                "predicted_at_turn": pred.get("predicted_at_turn"),
                "evaluated_at_turn": turn_idx,
                "target_actor": pred.get("target_actor"),
                "conditioned_on_own_action": pred.get("conditioned_on_own_action"),
                "predicted_fields": pred.get("predicted_fields"),
                "status": status,
                "observed": fb.get("observed"),
                "matched": fb.get("matched"),
                "match_score": fb.get("match_score"),
                "score_before": score_before,
                "score_after": score_after,
                "detail": fb.get("detail", ""),
            })
        if any_observed:
            self.observed_turn_counter += 1
        self.pending_predictions = []
        self._prune_and_sort()
        return updates, mismatch_detected

    def _prune_and_sort(self) -> None:
        self.hypotheses.sort(key=lambda h: (-h.score, h.hyp_id))
        if len(self.hypotheses) > self.max_hypotheses:
            self.hypotheses = self.hypotheses[: self.max_hypotheses]

    def ensure_and_predict(
        self,
        *,
        adapter: Any,
        state: Any,
        seat_name: str,
        turn_idx: int,
        base_system: str,
        base_messages: list[dict[str, str]],
        feedback_updates: list[dict[str, Any]],
        mismatch_detected: bool,
        call_model: Any,
        model: str,
        reasoning_effort: str,
        meter: TurnBudgetMeter,
        tag_prefix: str,
    ) -> dict[str, Any]:
        """Initialize/revise hypotheses and generate pre-feedback predictions."""
        schema = adapter.h_prediction_schema(state)
        revised = False
        revise_reason = "none"

        need_init = len(self.hypotheses) == 0
        need_revise = (not need_init) and (
            mismatch_detected or (self.observed_turn_counter > 0 and self.observed_turn_counter % REVISION_CADENCE == 0)
        )

        if (need_init or need_revise) and meter.can_call_auxiliary(reserve_calls_for_closing=2, reserve_tokens_for_closing=3072):
            stage = "hm_init" if need_init else "hm_revise"
            revise_reason = "initial" if need_init else ("prediction_mismatch" if mismatch_detected else "cadence")
            sys_prompt = (
                "You are the Hypothesis Maintenance module of Hypothetical Minds. "
                f"Maintain up to {self.max_hypotheses} distinguishable, testable hypotheses about the other participant(s)' "
                "goals, private knowledge, or strategy. Output STRICT JSON only."
            )
            existing_json = json.dumps([h.to_dict() for h in self.hypotheses], ensure_ascii=False)
            fb_json = json.dumps(feedback_updates, ensure_ascii=False)
            user_prompt = (
                f"Existing hypotheses (ranked): {existing_json}\n"
                f"Latest prediction feedback: {fb_json}\n"
                f"Target prediction schema: {json.dumps(schema, ensure_ascii=False)}\n"
                f"Propose up to {self.max_hypotheses} distinct hypotheses (keep high-scoring ones or revise/replace weak ones).\n"
                'Output JSON: {"hypotheses": [{"hyp_id": "keep_or_new", "target_actor": "...", "summary": "..."}]}'
            )
            msgs = [*base_messages, {"role": "user", "content": user_prompt}]
            max_tok = meter.next_max_tokens(sys_prompt, msgs, reserve_tokens=3072)
            if max_tok is not None:
                tag = f"{tag_prefix}/t{turn_idx}_{stage}"
                resp = call_model(
                    model, sys_prompt, msgs, tools=None,
                    reasoning_effort=reasoning_effort, max_tokens=max_tok,
                    _role="evaluated", tag=tag,
                )
                meter.record_response(stage=stage, raw_resp=resp, is_auxiliary=True, tag=tag)
                parsed = extract_json_object(str(resp.get("text") or ""))
                raw_hyps = (parsed or {}).get("hypotheses")
                if isinstance(raw_hyps, list) and raw_hyps:
                    existing_map = {h.hyp_id: h for h in self.hypotheses}
                    new_list: list[HypothesisRecord] = []
                    seen_ids: set[str] = set()
                    for item in raw_hyps[: self.max_hypotheses]:
                        if not isinstance(item, dict):
                            continue
                        summary = str(item.get("summary") or "").strip()
                        if not summary:
                            continue
                        target_actor = str(item.get("target_actor") or schema.get("default_target_actor", "partner"))
                        req_id = str(item.get("hyp_id") or "").strip()
                        if req_id in existing_map and req_id not in seen_ids and existing_map[req_id].summary == summary:
                            rec = existing_map[req_id]
                        elif req_id in existing_map and req_id not in seen_ids and not need_init:
                            # Revised wording resets score to prior if strategy changed materially.
                            rec = HypothesisRecord(
                                hyp_id=req_id,
                                target_actor=target_actor,
                                summary=summary,
                                score=PRIOR_SCORE,
                                created_at_turn=existing_map[req_id].created_at_turn,
                                last_revised_turn=turn_idx,
                            )
                            revised = True
                        else:
                            rec = HypothesisRecord(
                                hyp_id=self._alloc_id(),
                                target_actor=target_actor,
                                summary=summary,
                                score=PRIOR_SCORE,
                                created_at_turn=turn_idx,
                                last_revised_turn=turn_idx,
                            )
                            revised = True
                        seen_ids.add(rec.hyp_id)
                        new_list.append(rec)
                    if new_list:
                        self.hypotheses = new_list
                        self._prune_and_sort()

        if not self.hypotheses:
            self.hypotheses = [
                HypothesisRecord(
                    hyp_id=self._alloc_id(),
                    target_actor=str(schema.get("default_target_actor", "partner")),
                    summary="Baseline rational/cooperative opponent hypothesis.",
                    created_at_turn=turn_idx,
                    last_revised_turn=turn_idx,
                )
            ]

        # Stage: Form pre-feedback observable predictions for each active hypothesis.
        predictions: list[dict[str, Any]] = []
        if meter.can_call_auxiliary(reserve_calls_for_closing=1, reserve_tokens_for_closing=2048):
            pred_sys = (
                "You are the Forward Prediction module of Hypothetical Minds. "
                "For each active hypothesis, predict the observable partner behavior BEFORE observing the next outcome. "
                "If a prediction depends on your own action this turn, set conditioned_on_own_action explicitly; otherwise null. "
                "Output STRICT JSON only."
            )
            pred_user = (
                f"Active hypotheses: {json.dumps([h.to_dict() for h in self.hypotheses], ensure_ascii=False)}\n"
                f"Prediction schema: {json.dumps(schema, ensure_ascii=False)}\n"
                'Output JSON: {"predictions": [{"hyp_id": "H1", "target_actor": "...", "conditioned_on_own_action": null, "predicted_fields": {...}}]}'
            )
            msgs = [*base_messages, {"role": "user", "content": pred_user}]
            max_tok = meter.next_max_tokens(pred_sys, msgs, reserve_tokens=2048)
            if max_tok is not None:
                tag = f"{tag_prefix}/t{turn_idx}_hm_predict"
                resp = call_model(
                    model, pred_sys, msgs, tools=None,
                    reasoning_effort=reasoning_effort, max_tokens=max_tok,
                    _role="evaluated", tag=tag,
                )
                meter.record_response(stage="hm_predict", raw_resp=resp, is_auxiliary=True, tag=tag)
                parsed = extract_json_object(str(resp.get("text") or ""))
                raw_preds = (parsed or {}).get("predictions")
                valid_ids = {h.hyp_id for h in self.hypotheses}
                if isinstance(raw_preds, list):
                    for item in raw_preds:
                        if not isinstance(item, dict):
                            continue
                        hid = str(item.get("hyp_id") or "")
                        if hid not in valid_ids:
                            continue
                        fields = item.get("predicted_fields")
                        if not isinstance(fields, dict):
                            fields = {k: v for k, v in item.items() if k not in {"hyp_id", "target_actor", "conditioned_on_own_action"}}
                        valid_ids.discard(hid)
                        predictions.append({
                            "feedback_cursor": adapter.feedback_cursor(state) if hasattr(adapter, "feedback_cursor") else 0,
                            "hyp_id": hid,
                            "target_actor": str(item.get("target_actor") or schema.get("default_target_actor", "partner")),
                            "predicted_at_turn": turn_idx,
                            "conditioned_on_own_action": item.get("conditioned_on_own_action"),
                            "predicted_fields": fields,
                        })

        self.pending_predictions = predictions
        return {
            "revised": revised,
            "revise_reason": revise_reason,
            "prediction_schema": schema,
            "active_hypotheses": [h.to_dict() for h in self.hypotheses],
            "predictions": list(predictions),
        }

    def mark_post_action_conditions(self, actual_action: Action | None) -> list[str]:
        """Record actual own action so mismatched conditional predictions are never scored."""
        self.last_own_action = actual_action
        invalidated: list[str] = []
        if actual_action is None:
            return invalidated
        actual_sig = {"name": actual_action.name, "payload": actual_action.payload}
        for pred in self.pending_predictions:
            cond = pred.get("conditioned_on_own_action")
            if cond is not None and cond != actual_sig and cond != actual_action.name and cond != actual_action.payload:
                pred["condition_invalidated_at_commit"] = True
                invalidated.append(str(pred.get("hyp_id")))
        return invalidated


class ActionModule:
    """Action selector conditioned on ranked hypotheses from HypothesisModule."""

    def __init__(
        self,
        *,
        action_backend: Callable[..., tuple[str, dict[str, Any]]] | None = None,
    ) -> None:
        self.action_backend = action_backend

    def select_action(
        self,
        *,
        adapter: Any,
        state: Any,
        seat_name: str,
        turn_idx: int,
        system: str,
        base_messages: list[dict[str, str]],
        hypothesis_state: dict[str, Any],
        call_model: Any,
        model: str,
        reasoning_effort: str,
        meter: TurnBudgetMeter,
        tag_prefix: str,
    ) -> tuple[Action | None, str, str | None, str, bool, bool, list[str]]:
        hyps = hypothesis_state["active_hypotheses"]
        preds = hypothesis_state["predictions"]
        hm_block = json.dumps({"hypotheses": hyps, "predictions": preds}, ensure_ascii=False)
        action_msgs = [
            *base_messages,
            {
                "role": "user",
                "content": (
                    f"[HYPOTHETICAL_MINDS_STATE]\n{hm_block}\n[/HYPOTHETICAL_MINDS_STATE]\n"
                    "Choose your next action using the highest-scoring plausible hypotheses above. "
                    "Return the exact required native action format."
                ),
            },
        ]
        max_tok = meter.next_max_tokens(system, action_msgs)
        if max_tok is None:
            action_msgs = base_messages
            max_tok = meter.next_max_tokens(system, action_msgs)
            if max_tok is None:
                raise RuntimeError(f"Budget exhausted before hm_action: {meter.budget_exhausted_reason}")

        tag = f"{tag_prefix}/t{turn_idx}_hm_action"
        if self.action_backend is not None:
            raw_text, extra = self.action_backend(
                adapter=adapter, state=state, seat_name=seat_name,
                system=system, messages=action_msgs, meter=meter, tag=tag,
            )
            referenced = list(extra.get("referenced_hyp_ids") or [h["hyp_id"] for h in hyps])
        else:
            resp = call_model(
                model, system, action_msgs, tools=None,
                reasoning_effort=reasoning_effort, max_tokens=max_tok,
                _role="evaluated", tag=tag,
            )
            meter.record_response(stage="hm_action", raw_resp=resp, is_auxiliary=False, tag=tag)
            raw_text = str(resp.get("text") or "")
            referenced = [h["hyp_id"] for h in hyps]

        action, final_text, err, cat, repaired, used_fb = parse_with_uniform_repair(
            adapter=adapter,
            state=state,
            seat_name=seat_name,
            system=system,
            messages=action_msgs,
            initial_text=raw_text,
            call_model=call_model,
            model=model,
            reasoning_effort=reasoning_effort,
            meter=meter,
            tag_prefix=f"{tag_prefix}/t{turn_idx}",
        )
        return action, final_text, err, cat, repaired, used_fb, referenced


class HypotheticalMindsAgent:
    """Episode-scoped H agent wiring HypothesisModule + ActionModule."""

    method_id = METHOD_HYPOTHETICAL_MINDS

    def __init__(
        self,
        *,
        call_model: Any,
        model: str,
        reasoning_effort: str = "low",
        budget_policy: BudgetPolicy = SOCIAL_TOM_BUDGET_POLICY,
        action_backend: Callable[..., tuple[str, dict[str, Any]]] | None = None,
    ) -> None:
        self.call_model = call_model
        self.model = model
        self.reasoning_effort = reasoning_effort
        self.budget_policy = budget_policy
        self.hyp_module = HypothesisModule()
        self.action_module = ActionModule(action_backend=action_backend)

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
        system, base_messages = adapter.render_turn_prompt(state, seat_name)

        feedback_updates, mismatch = self.hyp_module.evaluate_pending(
            adapter=adapter, state=state, seat_name=seat_name, turn_idx=turn_idx,
        )
        hm_state = self.hyp_module.ensure_and_predict(
            adapter=adapter,
            state=state,
            seat_name=seat_name,
            turn_idx=turn_idx,
            base_system=system,
            base_messages=base_messages,
            feedback_updates=feedback_updates,
            mismatch_detected=mismatch,
            call_model=self.call_model,
            model=self.model,
            reasoning_effort=self.reasoning_effort,
            meter=meter,
            tag_prefix=tag_prefix,
        )
        action, final_text, err, cat, repaired, used_fb, referenced = self.action_module.select_action(
            adapter=adapter,
            state=state,
            seat_name=seat_name,
            turn_idx=turn_idx,
            system=system,
            base_messages=base_messages,
            hypothesis_state=hm_state,
            call_model=self.call_model,
            model=self.model,
            reasoning_effort=self.reasoning_effort,
            meter=meter,
            tag_prefix=tag_prefix,
        )
        condition = action
        if action and getattr(adapter, "face_values", False):
            from dataclasses import replace
            condition = replace(action, payload=visible_move(adapter, action.payload))
        invalidated = self.hyp_module.mark_post_action_conditions(condition)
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
                "feedback_updates": feedback_updates,
                "revised": hm_state["revised"],
                "revise_reason": hm_state["revise_reason"],
                "active_hypotheses": hm_state["active_hypotheses"],
                "predictions": hm_state["predictions"],
                "referenced_hyp_ids": referenced,
                "invalidated_conditional_predictions": invalidated,
                "explicit_judgment": json.dumps(
                    {"hypotheses": hm_state["active_hypotheses"], "predictions": hm_state["predictions"]},
                    ensure_ascii=False,
                ),
                "proposed_action": action.payload if action else None,
                "submitted_action": {"name": action.name, "payload": action.payload} if action else None,
                "error_category": cat,
            },
        )
