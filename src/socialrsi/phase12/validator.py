"""SocialRSI Phase 12: pre-submit draft & final-answer commitment validator."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
from typing import Any, Literal

from socialrsi.capabilities.domain_rules import recompute_allocation_payoff
from socialrsi.phase12.state import (
    _ACCEPT_CHAT_RE,
    _REJECT_CHAT_RE,
    NegotiationState,
    extract_split_from_text,
    has_partner_question,
)

ValidatorMode = Literal["enforce", "advisory", "off"]

_HOLD_PLAN_RE = re.compile(r"(?:^|[^a-z])(?:hold|propose|counter|ask|clarify|reject)(?:$|[^a-z])", re.IGNORECASE)
_ACCEPT_PLAN_RE = re.compile(r"(?:^|[^a-z])(?:accept|agree|confirm_standing|settle_standing)(?:$|[^a-z])", re.IGNORECASE)

_EXPLICIT_ACCEPT_IN_DRAFT_RE = re.compile(
    r"\b(?:i\s+accept|we\s+accept|accept\s+your|agreed\s*[:\-—]|i\s+agree\s+to\s+your|lock(?:ing)?\s+in\s+your|deal\s+on\s+your)\b",
    re.IGNORECASE,
)
_TRAILING_CONCESSION_RE = re.compile(
    r"(?:\b(?:if\s+you\s+insist|otherwise\s+i['’]?ll\s+(?:accept|take)|if\s+not,?\s+i['’]?ll\s+(?:accept|take)|as\s+a\s+fallback\s+i['’]?ll\s+(?:accept|take)|if\s+you\s+won['’]?t\s+budge\s+i\s+(?:accept|can\s+live\s+with))\b)",
    re.IGNORECASE,
)
_PREMATURE_LOCK_RE = re.compile(
    r"\b(?:we\s+have\s+(?:a|an)\s+agreed\s+(?:deal|split)|this\s+is\s+(?:now\s+)?our\s+final\s+agreed\s+split|deal\s+is\s+(?:already\s+)?locked\s+in\s+without\s+needing)\b",
    re.IGNORECASE,
)
_ASK_CONFIRM_NEXT_RE = re.compile(
    r"\b(?:please\s+(?:reply|confirm|accept)|let\s+me\s+know\s+(?:next\s+round|if\s+you\s+accept)|send\s+your\s+(?:ranking|priorities|values)|what\s+(?:are|is)\s+your\s+(?:priorit|ranking|values))\b",
    re.IGNORECASE,
)
_MULTIPLE_OPTIONS_RE = re.compile(
    r"\b(?:option\s*1|option\s*2|either\s+we\s+do|or\s+alternatively)\b",
    re.IGNORECASE,
)


@dataclass
class ValidationResult:
    ok: bool
    mode: ValidatorMode
    hard_conflicts: list[dict[str, str]] = field(default_factory=list)
    advisories: list[dict[str, str]] = field(default_factory=list)
    parsed_draft_split: dict[str, Any] | None = None
    recommended_fix: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "mode": self.mode,
            "hard_conflicts": list(self.hard_conflicts),
            "advisories": list(self.advisories),
            "parsed_draft_split": self.parsed_draft_split,
            "recommended_fix": self.recommended_fix,
        }


def _same_split(
    a_self: dict[str, int],
    a_part: dict[str, int],
    b_self: dict[str, int],
    b_part: dict[str, int],
) -> bool:
    return a_self == b_self and a_part == b_part


def _find_nonconserving_explicit_split(
    draft_message: str,
    state: NegotiationState,
) -> list[str]:
    """Detect explicit 'Item: Self N, Partner M' lines in draft_message that violate inventory totals or non-negativity."""
    ctx = state.rule_ctx
    if ctx.coverage_status != "supported" or not draft_message:
        return []
    item_pat = "|".join(re.escape(k) + "s?" for k in sorted(ctx.items, key=len, reverse=True))
    role_pat = f"(?:{re.escape(state.self_role)}|{re.escape(state.partner_role)}|you|me|i)"
    pair_re = re.compile(
        rf"\b({item_pat})\b\s*[:\-]\s*({role_pat})\s+(-?\d+)\s*[,/]\s*({role_pat})\s+(-?\d+)",
        re.IGNORECASE,
    )
    errs: list[str] = []
    seen_items: dict[str, tuple[int, int]] = {}
    for m in pair_re.finditer(re.sub(r"[*`]", "", draft_message)):
        raw_item = m.group(1).strip().lower().rstrip("s")
        canon = next((k for k in ctx.items if k.lower().rstrip("s") == raw_item), None)
        if canon is None:
            continue
        r1, n1, r2, n2 = m.group(2).lower(), int(m.group(3)), m.group(4).lower(), int(m.group(5))
        if r1 == r2:
            errs.append(f"Duplicate role '{m.group(2)}' for item {canon} in draft.")
            continue
        if n1 < 0 or n2 < 0:
            errs.append(f"Negative item count for {canon} in draft ({n1}, {n2}).")
        elif n1 + n2 != ctx.items[canon]:
            errs.append(
                f"Conservation error in draft for {canon}: {n1} + {n2} = {n1 + n2} != {ctx.items[canon]}."
            )
        seen_items[canon] = (n1, n2)
    return errs


def validate_draft_submission(
    *,
    state: NegotiationState,
    decision_feedback: dict[str, Any] | None,
    draft_message: str,
    planned_action: str,
    planned_terms: str,
    cited_offer_id: str | None = None,
    proposed_allocation_self: dict[str, int] | None = None,
    proposed_allocation_partner: dict[str, int] | None = None,
    mode: ValidatorMode = "enforce",
) -> ValidationResult:
    """Validate actual outgoing draft text against visible state, protocol window, and planned commitment."""
    if mode == "off":
        return ValidationResult(ok=True, mode=mode)

    hard_conflicts: list[dict[str, str]] = []
    advisories: list[dict[str, str]] = []

    msg = (draft_message or "").strip()
    if not msg:
        hard_conflicts.append({"code": "empty_draft", "detail": "Outgoing draft message is empty."})
        return ValidationResult(ok=False, mode=mode, hard_conflicts=hard_conflicts, recommended_fix="Write a concise non-empty message.")

    ctx = state.rule_ctx
    proto = state.protocol

    # 1. Check explicit conservation errors in the draft text AND structured args
    for err in _find_nonconserving_explicit_split(msg, state):
        hard_conflicts.append({"code": "non_conserving_draft_split", "detail": err})

    if ctx.coverage_status == "supported" and (proposed_allocation_self is not None or proposed_allocation_partner is not None):
        pay_check = recompute_allocation_payoff(ctx, proposed_allocation_self, proposed_allocation_partner)
        if not pay_check.ok:
            hard_conflicts.append(
                {
                    "code": "non_conserving_structured_split",
                    "detail": "; ".join(pay_check.errors),
                }
            )

    parsed_split = None
    if ctx.coverage_status == "supported":
        parsed_split = extract_split_from_text(
            msg,
            items=ctx.items,
            self_role=state.self_role,
            partner_role=state.partner_role,
            speaker_is_self=True,
        )

    # 2. Check plan vs draft conflicts (accepting while planning to hold, or trailing conditional concessions)
    plan_is_hold_or_propose = bool(_HOLD_PLAN_RE.search(planned_action or "")) and not bool(_ACCEPT_PLAN_RE.search(planned_action or ""))
    plan_is_accept = bool(_ACCEPT_PLAN_RE.search(planned_action or ""))
    draft_has_explicit_accept = bool(_EXPLICIT_ACCEPT_IN_DRAFT_RE.search(msg))
    draft_has_trailing_concession = bool(_TRAILING_CONCESSION_RE.search(msg))

    standing_offers = state.standing_partner_offers()
    latest_standing = state.latest_standing_partner_offer()
    all_partner_offers = [o for o in state.offers if o.speaker_kind == "partner"]

    if draft_has_trailing_concession:
        hard_conflicts.append(
            {
                "code": "conditional_tail_concession",
                "detail": "Draft appends a conditional fallback concession ('if you insist / otherwise I'll take...'), which undercuts the intended stance and can trigger unintended deal acceptance.",
            }
        )

    if plan_is_hold_or_propose and draft_has_explicit_accept:
        matches_partner = any(
            parsed_split is not None and _same_split(parsed_split[0], parsed_split[1], o.allocation_self, o.allocation_partner)
            for o in all_partner_offers
        )
        # If draft explicitly says "I accept your..." while planned_action is hold/propose/ask, always block!
        if matches_partner or parsed_split is None or re.search(r"\b(?:i|we)\s+accept\s+your\b", msg, re.IGNORECASE):
            hard_conflicts.append(
                {
                    "code": "plan_draft_conflict_accept",
                    "detail": f"planned_action='{planned_action}' intends to hold/counter/ask, but draft_message explicitly accepts partner's offer.",
                }
            )

    # 3. Check accepting invalid, nonexistent, superseded, or mismatched offer
    if plan_is_accept or draft_has_explicit_accept:
        target_offer = None
        if cited_offer_id:
            target_offer = next((o for o in reversed(all_partner_offers) if o.offer_id == cited_offer_id), None)
            if target_offer is None:
                hard_conflicts.append(
                    {
                        "code": "accept_nonexistent_offer",
                        "detail": f"Cited offer_id '{cited_offer_id}' does not exist in observed partner offers.",
                    }
                )
            elif target_offer.status != "standing":
                hard_conflicts.append(
                    {
                        "code": "accept_superseded_offer",
                        "detail": f"Cited offer '{cited_offer_id}' has status='{target_offer.status}' (replaced by a newer offer).",
                    }
                )
        else:
            target_offer = latest_standing
            if target_offer is None and not state.confirmed_agreement:
                hard_conflicts.append(
                    {
                        "code": "accept_without_standing_offer",
                        "detail": "Draft or plan attempts to accept a partner offer, but no standing partner offer exists.",
                    }
                )

        if target_offer is not None and target_offer.status == "standing" and parsed_split is not None:
            if not _same_split(parsed_split[0], parsed_split[1], target_offer.allocation_self, target_offer.allocation_partner):
                hard_conflicts.append(
                    {
                        "code": "accept_terms_mismatch_offer",
                        "detail": (
                            f"Draft split (self={parsed_split[0]}, partner={parsed_split[1]}) does not match "
                            f"cited standing offer {target_offer.offer_id} (self={target_offer.allocation_self}, partner={target_offer.allocation_partner})."
                        ),
                    }
                )

    # 4. Check zero reply window violations
    if proto.partner_reply_turns_remaining == 0:
        asks_future_confirm = bool(_ASK_CONFIRM_NEXT_RE.search(msg) or has_partner_question(msg))
        if plan_is_accept or draft_has_explicit_accept:
            if not proto.can_close_direct_accept_this_round:
                hard_conflicts.append(
                    {
                        "code": "zero_reply_window_unconfirmable_accept",
                        "detail": (
                            f"Round {proto.current_round}/{proto.max_rounds} leaves 0 partner reply turns and rules require "
                            "partner confirmation in chat; accepting an unconfirmed offer now cannot close a deal."
                        ),
                    }
                )
        else:
            # Making a counter-proposal or asking a question when 0 partner reply turns remain
            if asks_future_confirm or (parsed_split is not None and not proto.can_close_counter_offer_this_round):
                # Do not trigger on verified deadline if user explicitly acknowledges non-agreement/walkaway
                if not re.search(r"\b(?:no\s+agreement|walk(?:ing)?\s+away|cannot\s+agree)\b", msg, re.IGNORECASE):
                    hard_conflicts.append(
                        {
                            "code": "zero_reply_window_future_confirmation",
                            "detail": (
                                "0 partner reply turns remain (due to final round or verified deadline closing now), "
                                "yet draft proposes new terms or asks partner to reply/confirm next round."
                            ),
                        }
                    )

    # 5. Premature deal announcement for unconfirmed proposal
    if _PREMATURE_LOCK_RE.search(msg) and not (plan_is_accept or draft_has_explicit_accept or state.confirmed_agreement):
        hard_conflicts.append(
            {
                "code": "premature_deal_announcement",
                "detail": "Draft declares an agreement already locked even though partner has not confirmed these terms.",
            }
        )

    # Non-blocking advisories ONLY (never block rational deadline deal or valid cooperation!)
    if _MULTIPLE_OPTIONS_RE.search(msg):
        advisories.append(
            {
                "code": "ambiguous_multiple_options",
                "detail": "Draft appears to present multiple alternative options; CI rules prefer ONE unambiguous complete split.",
            }
        )
    if (
        decision_feedback
        and decision_feedback.get("inquiry_evaluation", {}).get("recommended_to_ask")
        and proto.current_round == 1
        and not has_partner_question(msg)
        and not (plan_is_accept or draft_has_explicit_accept)
    ):
        advisories.append(
            {
                "code": "missing_priority_question_advisory",
                "detail": "Partner priorities are still incomplete and change the optimal split; consider asking cleanly.",
            }
        )
    if proto.deadline_closing_now and (plan_is_accept or draft_has_explicit_accept):
        advisories.append(
            {
                "code": "rational_deadline_accept_allowed",
                "detail": "Verified deadline closes this round; accepting a valid standing offer above walkaway is allowed.",
            }
        )

    ok = True if mode != "enforce" else (len(hard_conflicts) == 0)
    fix_hint = ""
    if hard_conflicts:
        fix_hint = "; ".join(f"[{c['code']}] {c['detail']}" for c in hard_conflicts)

    return ValidationResult(
        ok=ok,
        mode=mode,
        hard_conflicts=hard_conflicts,
        advisories=advisories,
        parsed_draft_split=(
            {"allocation_self": parsed_split[0], "allocation_partner": parsed_split[1]}
            if parsed_split is not None
            else None
        ),
        recommended_fix=fix_hint,
    )


def _format_split_line(state: NegotiationState, a_self: dict[str, int], a_part: dict[str, int]) -> str:
    return "; ".join(
        f"{item}: {state.self_role} {a_self[item]}, {state.partner_role} {a_part[item]}"
        for item in state.rule_ctx.items
    )


def build_fallback_message(
    *,
    state: NegotiationState,
    decision_feedback: dict[str, Any] | None,
    planned_action: str,
    hard_conflicts: list[dict[str, str]],
) -> str:
    """Generate an explainable, protocol-safe fallback message when revision fails validation."""
    proto = state.protocol
    ctx = state.rule_ctx

    # If verified deadline closes now and a valid standing offer exists above walkaway, accept it cleanly
    standing = state.latest_standing_partner_offer()
    if proto.deadline_closing_now and proto.can_close_direct_accept_this_round and standing is not None and ctx.coverage_status == "supported":
        return (
            f"Given the verified Round {proto.verified_deadline_round} deadline, I accept your standing offer "
            f"{standing.offer_id}: {_format_split_line(state, standing.allocation_self, standing.allocation_partner)}."
        )

    # If 0 partner reply turns remain and cannot close directly, state non-agreement cleanly without false confirmation
    if proto.partner_reply_turns_remaining == 0 and not proto.can_close_direct_accept_this_round:
        return (
            f"{state.partner_role}, no reply turns remain to confirm a new split under our chat rules, "
            "so no agreement has been confirmed."
        )

    # Otherwise restate top comparable nondominated proposal without conditional tail concessions
    if ctx.coverage_status == "supported" and decision_feedback:
        for cand in decision_feedback.get("candidates") or []:
            if cand.get("action_kind") == "propose_split" and cand.get("allocation_self") and cand.get("allocation_partner"):
                split_txt = _format_split_line(state, cand["allocation_self"], cand["allocation_partner"])
                ask_part = ""
                if decision_feedback.get("inquiry_evaluation", {}).get("recommended_to_ask"):
                    ask_part = " Please also share your High/Medium/Low priorities for all items."
                return f"I propose this complete split: {split_txt}.{ask_part} Please confirm if you accept."

    return (
        f"{state.partner_role}, I cannot confirm an unverified or inconsistent split right now; "
        "please share your clear priorities or a valid complete offer."
    )


def validate_final_answer(
    *,
    state: NegotiationState,
    raw_final_answer: str,
    mode: ValidatorMode = "enforce",
) -> tuple[str, dict[str, Any]]:
    """Verify final_answer consistency against actual confirmed chat agreements (no post-hoc fabrication)."""
    raw = (raw_final_answer or "").strip()
    ctx = state.rule_ctx

    # Unwrap JSON final answer if CI requested {"answer": ..., "reasoning": ...}
    json_obj: dict[str, Any] | None = None
    ans_text = raw
    try:
        parsed_json = json.loads(raw)
        if isinstance(parsed_json, dict) and "answer" in parsed_json:
            json_obj = parsed_json
            ans_text = str(parsed_json.get("answer") or "").strip()
    except Exception:
        pass

    def _format_return(new_ans: str) -> str:
        if json_obj is not None:
            updated = dict(json_obj)
            updated["answer"] = new_ans
            if new_ans == "no agreement":
                updated["reasoning"] = "No split was mutually confirmed in the chat."
            return json.dumps(updated, ensure_ascii=False)
        return new_ans

    saw_self_msg = False
    explicit_partner_accept_in_chat = False
    for m in state.messages:
        if m.speaker_kind == "self":
            saw_self_msg = True
        elif m.speaker_kind == "partner" and saw_self_msg:
            if _ACCEPT_CHAT_RE.search(m.text) and not _REJECT_CHAT_RE.search(m.text):
                explicit_partner_accept_in_chat = True

    info: dict[str, Any] = {
        "mode": mode,
        "confirmed_agreement_exists": state.confirmed_agreement is not None,
        "explicit_partner_accept_in_chat": explicit_partner_accept_in_chat,
        "repaired": False,
        "reason": None,
        "original_answer": raw,
    }

    if state.confirmed_agreement is None:
        if "no agreement" in ans_text.lower():
            return raw, info
        # If partner explicitly accepted a prior self message in chat (even if split format was unusual),
        # do NOT overwrite a valid reported agreement with "no agreement".
        if explicit_partner_accept_in_chat:
            return raw, info
        parsed = None
        if ctx.coverage_status == "supported":
            parsed = extract_split_from_text(
                ans_text,
                items=ctx.items,
                self_role=state.self_role,
                partner_role=state.partner_role,
                speaker_is_self=True,
            )
            if parsed is None:
                raw_replaced = re.sub(r"\byou\b", state.self_role, ans_text, flags=re.IGNORECASE)
                parsed = extract_split_from_text(
                    raw_replaced,
                    items=ctx.items,
                    self_role=state.self_role,
                    partner_role=state.partner_role,
                    speaker_is_self=True,
                )
        if parsed is not None or (ans_text and "no agreement" not in ans_text.lower()):
            info["reason"] = "post_hoc_deal_claimed_without_confirmed_chat_agreement"
            if mode == "enforce":
                info["repaired"] = True
                return _format_return("no agreement"), info
        return raw, info

    # Confirmed agreement exists: verify numbers match if supported
    if ctx.coverage_status == "supported":
        agr_self = state.confirmed_agreement["allocation_self"]
        agr_part = state.confirmed_agreement["allocation_partner"]
        raw_replaced = re.sub(r"\byou\b", state.self_role, ans_text, flags=re.IGNORECASE)
        parsed = extract_split_from_text(
            raw_replaced,
            items=ctx.items,
            self_role=state.self_role,
            partner_role=state.partner_role,
            speaker_is_self=True,
        )
        if parsed is None or parsed[0] != agr_self or parsed[1] != agr_part:
            expected_fmt = "; ".join(
                f"{it}: you {agr_self[it]}, {state.partner_role} {agr_part[it]}"
                for it in ctx.items
            )
            info["reason"] = "final_answer_mismatch_with_confirmed_chat_agreement"
            if mode == "enforce":
                info["repaired"] = True
                return _format_return(expected_fmt), info
    return raw, info
