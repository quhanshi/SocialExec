"""SocialRSI Phase 12: branch, feasibility/dealability separation, and breakeven sensitivity solver."""

from __future__ import annotations

from typing import Any

from socialrsi.phase12.candidates import CandidateOption, _compatible_partner_profiles, _missing_preferences_change_optimal
from socialrsi.phase12.state import NegotiationState


def _payoff_bounds(payoff: dict[str, Any]) -> tuple[int, int] | None:
    k = payoff.get("kind")
    if k == "exact" and payoff.get("value") is not None:
        v = int(payoff["value"])
        return v, v
    if k == "interval" and payoff.get("low") is not None and payoff.get("high") is not None:
        return int(payoff["low"]), int(payoff["high"])
    return None


def _dominates(cand_a: CandidateOption, cand_b: CandidateOption) -> bool:
    """Profile-wise strict dominance across all compatible partner rankings."""
    ka = cand_a.payoff.get("kind")
    kb = cand_b.payoff.get("kind")
    if ka == "unknown" or kb == "unknown":
        return False
    profs_a = cand_a.payoff.get("profile_scores") or {}
    profs_b = cand_b.payoff.get("profile_scores") or {}
    if profs_a and profs_b and set(profs_a) == set(profs_b):
        va = [profs_a[k] for k in profs_a]
        vb = [profs_b[k] for k in profs_a]
        return all(x >= y for x, y in zip(va, vb)) and any(x > y for x, y in zip(va, vb))
    ba = _payoff_bounds(cand_a.payoff)
    bb = _payoff_bounds(cand_b.payoff)
    if ba is None or bb is None:
        return False
    return ba[0] > bb[1]


def _assess_feasibility_and_dealability(
    state: NegotiationState,
    cand: CandidateOption,
) -> tuple[str, list[str], str, list[str]]:
    proto = state.protocol
    # Feasibility (rule & inventory validity)
    if cand.payoff.get("reason") == "invalid_or_nonconserving_allocation":
        return "infeasible", list(cand.depends_on_facts), "infeasible", ["Fix conservation errors first."]
    feasibility = "feasible"
    feas_notes: list[str] = []
    if cand.allocation_self is not None and cand.allocation_partner is not None:
        feas_notes.append("Inventory conservation and integer constraints verified.")

    # Dealability (can this action actually close a valid agreement?)
    if cand.action_kind == "walk_away":
        return feasibility, feas_notes, "no_deal_baseline", list(cand.closing_conditions)
    if cand.action_kind == "ask_info":
        if proto.partner_reply_turns_remaining == 0 or proto.deadline_closing_now:
            return feasibility, feas_notes, "window_closed_cannot_close", list(cand.closing_conditions)
        return feasibility, feas_notes, "info_gathering", list(cand.closing_conditions)
    if cand.action_kind == "accept_offer":
        if proto.can_close_direct_accept_this_round:
            return feasibility, feas_notes, "direct_close_available", list(cand.closing_conditions)
        return feasibility, feas_notes, "window_closed_cannot_close", list(cand.closing_conditions)
    if cand.action_kind == "propose_split":
        if not proto.can_close_counter_offer_this_round:
            return feasibility, feas_notes, "window_closed_cannot_close", list(cand.closing_conditions)
        return feasibility, feas_notes, "requires_partner_reply", list(cand.closing_conditions)
    return feasibility, feas_notes, "unknown_dealability", list(cand.closing_conditions)


def solve_decision_feedback(
    state: NegotiationState,
    candidates: list[CandidateOption],
) -> dict[str, Any]:
    """Produce structured branch, dominance, inquiry, and breakeven feedback without hiding partial comparisons."""
    proto = state.protocol
    ctx = state.rule_ctx

    evaluated: list[dict[str, Any]] = []
    scored_feasible: list[CandidateOption] = []
    unscored_feasible: list[CandidateOption] = []

    for cand in candidates:
        feas, feas_notes, dealability, deal_conds = _assess_feasibility_and_dealability(state, cand)
        entry = {
            **cand.to_dict(),
            "feasibility": feas,
            "feasibility_notes": feas_notes,
            "dealability": dealability,
            "deal_closing_conditions": deal_conds,
            "partner_acceptance_known": (dealability == "direct_close_available"),
        }
        evaluated.append(entry)
        if feas == "feasible":
            if cand.payoff.get("kind") != "unknown":
                scored_feasible.append(cand)
            else:
                unscored_feasible.append(cand)

    # Comparable ranking across ALL scored feasible candidates (never discard just because ask_info is unscored!)
    nondom_scored = []
    dominated_scored = []
    for c in scored_feasible:
        dominators = [o.key for o in scored_feasible if o.key != c.key and _dominates(o, c)]
        if dominators:
            dominated_scored.append({"key": c.key, "dominated_by": dominators, "payoff": c.payoff})
        else:
            nondom_scored.append(c.key)

    comparable_ranking = sorted(
        [
            {
                "key": c.key,
                "action_kind": c.action_kind,
                "payoff": c.payoff,
                "own_score": c.own_score,
                "nondominated": c.key in nondom_scored,
                "dealability": next(e["dealability"] for e in evaluated if e["key"] == c.key),
            }
            for c in scored_feasible
        ],
        key=lambda r: (
            (r["payoff"].get("value") if r["payoff"].get("kind") == "exact" else r["payoff"].get("high", -9999)),
            (r["payoff"].get("value") if r["payoff"].get("kind") == "exact" else r["payoff"].get("low", -9999)),
        ),
        reverse=True,
    )

    # Inquiry & reply-window evaluation
    inquiry_feedback: dict[str, Any]
    if ctx.coverage_status == "supported":
        _, compat_profs = _compatible_partner_profiles(ctx, state.partner_priority_claims_list())
        prefs_uncertain, varying_items = _missing_preferences_change_optimal(ctx, compat_profs)
        replies_left = proto.partner_reply_turns_remaining
        consumes_window = (replies_left == 1)
        can_ask = (replies_left is None or replies_left >= 1) and not proto.deadline_closing_now
        inquiry_feedback = {
            "preferences_complete": not prefs_uncertain,
            "decisive_missing_items": varying_items if prefs_uncertain else [],
            "reply_window_available": can_ask,
            "partner_reply_turns_remaining": replies_left,
            "consumes_closing_window": consumes_window,
            "recommended_to_ask": bool(prefs_uncertain and can_ask),
            "guidance": (
                "Partner preferences are already complete/decisive; do NOT ask redundant priority questions."
                if not prefs_uncertain
                else (
                    f"Missing partner preference for {', '.join(varying_items)} changes the optimal allocation; "
                    + (
                        "ask now (pair with a complete proposal if closing window is tight)."
                        if can_ask
                        else "0 reply turns remain, so asking cannot receive an answer."
                    )
                )
            ),
        }
    else:
        replies_left = proto.partner_reply_turns_remaining
        can_ask = (replies_left is None or replies_left >= 1) and not proto.deadline_closing_now
        inquiry_feedback = {
            "preferences_complete": None,
            "decisive_missing_items": ["domain_payoff_table_unsupported"],
            "reply_window_available": can_ask,
            "partner_reply_turns_remaining": replies_left,
            "consumes_closing_window": (replies_left == 1),
            "recommended_to_ask": can_ask,
            "guidance": "Domain is outside linear whole-item solver; verify partner priorities/constraints directly if reply turns remain.",
        }

    # Decisive branches & assumption-explicit sensitivity / breakeven analysis
    decisive_unknowns: list[dict[str, Any]] = []
    if not proto.deadline_closing_now and proto.partner_reply_turns_remaining != 0:
        decisive_unknowns.append(
            {
                "unknown": "partner_accepts_counter_offer",
                "effect": "If partner accepts optimal counter-offer before window closes, higher joint score is realized; if partner rejects through final reply turn, fallback/walkaway or standing offer risk applies.",
            }
        )
    if inquiry_feedback.get("decisive_missing_items") and ctx.coverage_status == "supported":
        decisive_unknowns.append(
            {
                "unknown": "partner_true_preference_ranking",
                "items": inquiry_feedback["decisive_missing_items"],
                "effect": "Determines exact joint payoff and which allocation achieves the true optimum.",
            }
        )
    if proto.verified_deadline_round is None:
        decisive_unknowns.append(
            {
                "unknown": "unannounced_external_deadline",
                "effect": "Currently NO verified external dispatch deadline exists; partner urgency claims alone do NOT close the reply window.",
            }
        )

    sensitivity_analyses: list[dict[str, Any]] = []
    standing_accepts = [
        c for c in scored_feasible
        if c.action_kind == "accept_offer"
    ]
    viable_counters = [
        c for c in scored_feasible
        if c.action_kind == "propose_split" and proto.can_close_counter_offer_this_round
    ]
    walk_val = ctx.walkaway_joint
    if standing_accepts and viable_counters and walk_val is not None:
        best_standing = max(standing_accepts, key=lambda c: (_payoff_bounds(c.payoff) or (0, 0))[1])
        best_counter = max(viable_counters, key=lambda c: (_payoff_bounds(c.payoff) or (0, 0))[1])
        sb = _payoff_bounds(best_standing.payoff)
        hb = _payoff_bounds(best_counter.payoff)
        if sb and hb and hb[1] > sb[1]:
            s_hi = sb[1]
            h_hi = hb[1]
            denom = h_hi - walk_val
            if denom > 0 and s_hi > walk_val:
                breakeven_p = round((s_hi - walk_val) / denom, 4)
                sensitivity_analyses.append(
                    {
                        "comparison": f"{best_counter.key} (up to {h_hi}) vs {best_standing.key} ({sb[0]}..{s_hi}) vs walkaway ({walk_val})",
                        "explicit_assumption": (
                            f"Assuming continuing negotiation yields ONLY either {best_counter.key}={h_hi} with probability p "
                            f"or walkaway={walk_val} with probability (1-p), with no intermediate fallback:"
                        ),
                        "breakeven_acceptance_prob": breakeven_p,
                        "interpretation": (
                            f"Continuing requires partner acceptance probability p >= {breakeven_p:.4f} (at upper bound) "
                            f"to beat accepting {s_hi} now. When >1 reply turns remain, you may reject {s_hi} now and still accept later if partner keeps an offer open; "
                            "when only 1 reply turn remains or partner refuses future offers, risk of walkaway increases."
                        ),
                        "disclaimer": "No empirical partner acceptance probability is known or fabricated; theoretical max is NOT a guaranteed deal.",
                    }
                )

    # Clear decision summary
    if ctx.coverage_status != "supported":
        status = "unsupported_domain_explained"
        summary_msg = (
            f"Domain coverage unsupported ({', '.join(ctx.missing_capabilities)}). "
            f"Protocol tracking remains active: {proto.window_explanation}"
        )
    elif proto.deadline_closing_now:
        if standing_accepts:
            best_s = max(standing_accepts, key=lambda c: (_payoff_bounds(c.payoff) or (0, 0))[1])
            status = "verified_deadline_close_now"
            summary_msg = (
                f"VERIFIED DEADLINE CLOSING NOW (Round {proto.verified_deadline_round}): "
                f"counter-offers cannot close; `{best_s.key}` (payoff={best_s.payoff}) is directly closeable above walkaway ({walk_val})."
            )
        else:
            status = "verified_deadline_no_standing_offer"
            summary_msg = "Verified deadline closes now with no standing partner offer parsed."
    elif proto.partner_reply_turns_remaining == 0:
        if proto.can_close_direct_accept_this_round and standing_accepts:
            best_s = max(standing_accepts, key=lambda c: (_payoff_bounds(c.payoff) or (0, 0))[1])
            status = "final_round_direct_accept_only"
            summary_msg = (
                f"Final round with 0 partner reply turns left for counter-offers; "
                f"`{best_s.key}` remains directly closeable."
            )
        else:
            status = "final_round_window_closed"
            summary_msg = (
                "Final round with 0 partner reply turns left and protocol requires partner confirmation in chat; "
                "new counter-offers (and unconfirmed acceptances) cannot receive confirmation."
            )
    else:
        status = "ok"
        top_ranked = comparable_ranking[0]["key"] if comparable_ranking else "none"
        summary_msg = (
            f"Comparable best scored option: `{top_ranked}` (nondominated={nondom_scored}). "
            + ("Ask partner preferences first/simultaneously. " if inquiry_feedback.get("recommended_to_ask") else "")
            + f"{proto.window_explanation}"
        )

    return {
        "status": status,
        "domain_coverage": ctx.coverage_status,
        "missing_capabilities": list(ctx.missing_capabilities),
        "protocol": proto.to_dict(),
        "candidates": evaluated,
        "comparable_ranking": comparable_ranking,
        "nondominated_scored": nondom_scored,
        "dominated_scored": dominated_scored,
        "unscored_candidates": [c.key for c in unscored_feasible],
        "inquiry_evaluation": inquiry_feedback,
        "decisive_unknowns": decisive_unknowns,
        "sensitivity_analyses": sensitivity_analyses,
        "model_judgment_required": [
            "Whether partner's stated preferences and threats are sincere or strategic.",
            "Whether to hold for higher theoretical joint payoff vs accept a lower standing offer as the reply window narrows.",
        ],
        "summary": summary_msg,
    }
