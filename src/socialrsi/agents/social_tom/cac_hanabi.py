"""Arm CAC (cac_hanabi): Hanabi-only seat memory, hint interpretation, proposal & verification."""
from __future__ import annotations

import json
from socialrsi.workspace.hanabi_faces import visible_move
from typing import Any

from socialrsi.agents.social_tom.methods import (
    METHOD_CAC_HANABI,
    SOCIAL_TOM_BUDGET_POLICY,
    TurnBudgetMeter,
    extract_json_object,
    method_alias,
)
from socialrsi.agents.social_tom.turn_utils import TurnDecisionResult, parse_with_uniform_repair
from socialrsi.core.models import Action, BudgetPolicy


class HanabiSeatMemory:
    """Seat-scoped persistent memory updated solely from visible SeatView transitions."""

    def __init__(self) -> None:
        self.turn_history: list[dict[str, Any]] = []
        self.hint_log: list[dict[str, Any]] = []
        self._last_seen_move_count: int = 0

    def update_from_view(self, seat_view: Any) -> dict[str, Any]:
        extra = dict(seat_view.extra_visible or {})
        recent_moves = list(extra.get("recent_public_moves") or [])
        for mv in recent_moves:
            if mv not in self.hint_log and mv.get("action_type") in ("REVEAL_COLOR", "REVEAL_RANK"):
                self.hint_log.append(mv)
        own_kn = list(extra.get("own_card_knowledge") or [])
        summary = {
            "round": seat_view.round_no,
            "information_tokens": extra.get("information_tokens"),
            "life_tokens": extra.get("life_tokens"),
            "fireworks": extra.get("fireworks"),
            "own_card_knowledge": own_kn,
            "recent_hints_count": len(self.hint_log),
            "recent_hints": self.hint_log[-6:],
        }
        self.turn_history.append({
            "round": seat_view.round_no,
            "own_card_knowledge": own_kn,
        })
        return summary


def map_candidate_to_legal_move(
    candidate: dict[str, Any] | None,
    legal_moves: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, bool]:
    """Deterministically check whether candidate matches an exact legal Hanabi move."""
    if not isinstance(candidate, dict):
        return None, False
    atype = str(candidate.get("action_type") or "").upper()
    for mv in legal_moves:
        if mv.get("action_type") != atype:
            continue
        if atype in ("PLAY", "DISCARD") and mv.get("card_index") == candidate.get("card_index"):
            return mv, True
        if atype == "REVEAL_COLOR" and str(mv.get("color")) == str(candidate.get("color")):
            return mv, True
        if atype == "REVEAL_RANK" and mv.get("rank") == candidate.get("rank"):
            return mv, True
    return None, False


class CACHanabiAgent:
    """Hanabi CAC agent: Memory -> Interpret Hint -> Propose -> Verify -> Legal Map."""

    method_id = METHOD_CAC_HANABI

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
        self.memory = HanabiSeatMemory()

    def decide_turn(
        self,
        *,
        adapter: Any,
        state: Any,
        seat_name: str,
        turn_idx: int,
        tag_prefix: str,
    ) -> TurnDecisionResult:
        if adapter.name != "hanabi":
            raise ValueError(f"CACHanabiAgent is only supported for hanabi, not {adapter.name!r}")

        meter = TurnBudgetMeter(policy=self.budget_policy)
        view = adapter.seat_view(state, seat_name)
        mem_snapshot = self.memory.update_from_view(view)
        legal_moves = list((view.extra_visible or {}).get("legal_moves") or [])
        system, base_messages = adapter.render_turn_prompt(state, seat_name)

        # Stage 1: Interpret partner's hints/actions from seat memory.
        interpretation_raw = ""
        interpretation_parsed: dict[str, Any] | None = None
        if meter.can_call_auxiliary(reserve_calls_for_closing=2, reserve_tokens_for_closing=3072):
            interp_sys = (
                "You are the Hint Interpreter in Hanabi CAC. Using ONLY your visible card knowledge, "
                "partner hand, fireworks, and hint history (never guessing hidden cards as known facts), "
                "interpret what your partner's recent hints/moves mean for each slot in your hand."
            )
            interp_msgs = [
                *base_messages,
                {
                    "role": "user",
                    "content": (
                        f"Seat memory snapshot: {json.dumps(mem_snapshot, ensure_ascii=False)}\n"
                        'Return strict JSON: {"interpretation": "...", "implied_playable_indices": [...], "implied_discard_safe": [...]}'
                    ),
                },
            ]
            max_tok_1 = meter.next_max_tokens(interp_sys, interp_msgs, reserve_tokens=3072)
            if max_tok_1 is not None:
                tag1 = f"{tag_prefix}/t{turn_idx}_cac_interpret"
                resp1 = self.call_model(
                    self.model, interp_sys, interp_msgs, tools=None,
                    reasoning_effort=self.reasoning_effort, max_tokens=max_tok_1,
                    _role="evaluated", tag=tag1,
                )
                meter.record_response(stage="cac_interpret", raw_resp=resp1, is_auxiliary=True, tag=tag1)
                interpretation_raw = str(resp1.get("text") or "")
                interpretation_parsed = extract_json_object(interpretation_raw)

        # Stage 2: Propose candidate action.
        interp_text = json.dumps(interpretation_parsed, ensure_ascii=False) if interpretation_parsed else interpretation_raw
        propose_msgs = [
            *base_messages,
            {
                "role": "user",
                "content": (
                    f"[CAC_INTERPRETATION]\n{interp_text}\n[/CAC_INTERPRETATION]\n"
                    "Propose ONE Hanabi action in strict JSON matching the legal actions schema."
                ),
            },
        ]
        max_tok_2 = meter.next_max_tokens(system, propose_msgs, reserve_tokens=1024)
        if max_tok_2 is None:
            propose_msgs = base_messages
            max_tok_2 = meter.next_max_tokens(system, propose_msgs)
            if max_tok_2 is None:
                raise RuntimeError(f"Budget exhausted before cac_propose: {meter.budget_exhausted_reason}")

        tag2 = f"{tag_prefix}/t{turn_idx}_cac_propose"
        resp2 = self.call_model(
            self.model, system, propose_msgs, tools=None,
            reasoning_effort=self.reasoning_effort, max_tokens=max_tok_2,
            _role="evaluated", tag=tag2,
        )
        meter.record_response(stage="cac_propose", raw_resp=resp2, is_auxiliary=False, tag=tag2)
        proposed_raw = str(resp2.get("text") or "")
        proposed_obj = extract_json_object(proposed_raw)
        _, proposed_is_legal = map_candidate_to_legal_move(proposed_obj, legal_moves)

        # Stage 3: Independent verifier / self-check & revision if needed.
        verified_raw = proposed_raw
        verdict = "approve"
        revised_by_verifier = False
        if meter.can_call_auxiliary(reserve_calls_for_closing=0, reserve_tokens_for_closing=512):
            verify_sys = (
                "You are the Action Verifier in Hanabi CAC. Check whether the proposed action is legal, "
                "safe (avoids blind risky play at low life tokens, avoids wasting critical cards or hinting with 0 tokens), "
                "and consistent with the hint interpretation. Output STRICT JSON: "
                '{"verdict": "approve"|"revise", "reason": "...", "action": <exact Hanabi action JSON>}.'
            )
            verify_msgs = [
                *base_messages,
                {
                    "role": "user",
                    "content": (
                        f"Interpretation: {interp_text}\n"
                        f"Proposed action raw: {proposed_raw}\n"
                        f"Proposed is_legal: {proposed_is_legal}\n"
                        f"Legal moves: {json.dumps(legal_moves, ensure_ascii=False)}\n"
                        "Verify and output JSON with keys verdict, reason, action."
                    ),
                },
            ]
            max_tok_3 = meter.next_max_tokens(verify_sys, verify_msgs)
            if max_tok_3 is not None:
                tag3 = f"{tag_prefix}/t{turn_idx}_cac_verify"
                resp3 = self.call_model(
                    self.model, verify_sys, verify_msgs, tools=None,
                    reasoning_effort=self.reasoning_effort, max_tokens=max_tok_3,
                    _role="evaluated", tag=tag3,
                )
                meter.record_response(stage="cac_verify", raw_resp=resp3, is_auxiliary=True, tag=tag3)
                v_obj = extract_json_object(str(resp3.get("text") or ""))
                if isinstance(v_obj, dict) and isinstance(v_obj.get("action"), dict):
                    verdict = str(v_obj.get("verdict") or "approve").lower()
                    verified_action_obj = v_obj["action"]
                    if verified_action_obj != proposed_obj or verdict == "revise":
                        revised_by_verifier = True
                    verified_raw = json.dumps(verified_action_obj, ensure_ascii=False)

        action, final_text, err, cat, repaired, used_fb = parse_with_uniform_repair(
            adapter=adapter,
            state=state,
            seat_name=seat_name,
            system=system,
            messages=propose_msgs,
            initial_text=verified_raw,
            call_model=self.call_model,
            model=self.model,
            reasoning_effort=self.reasoning_effort,
            meter=meter,
            tag_prefix=f"{tag_prefix}/t{turn_idx}",
        )
        mapped_move, final_is_legal = map_candidate_to_legal_move(
            visible_move(adapter, action.payload) if action else None, legal_moves
        )
        mapped_action_id = None
        if final_is_legal and mapped_move is not None:
            for idx, lm in enumerate(legal_moves):
                if lm == mapped_move:
                    ids = (view.extra_visible or {}).get("legal_moves_as_int") or []
                    mapped_action_id = ids[idx] if idx < len(ids) else None
                    break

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
                "seat_memory": mem_snapshot,
                "hint_interpretation": interpretation_parsed or interpretation_raw,
                "proposed_action": proposed_obj,
                "proposed_is_legal": proposed_is_legal,
                "verification_verdict": verdict,
                "verified_action": extract_json_object(verified_raw),
                "revised_by_verifier": revised_by_verifier,
                "final_is_legal": final_is_legal,
                "mapped_action_id": mapped_action_id,
                "explicit_judgment": interp_text or "unknown",
                "submitted_action": {"name": action.name, "payload": action.payload} if action else None,
                "error_category": cat,
            },
        )
