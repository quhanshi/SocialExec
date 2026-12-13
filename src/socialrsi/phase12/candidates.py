"""SocialRSI Phase 12: programmatic candidate completion from visible rules & negotiation state."""

from __future__ import annotations

from dataclasses import dataclass, field
import itertools
from typing import Any

from socialrsi.capabilities.domain_rules import AllocationPayoffResult, PublicRuleContext, recompute_allocation_payoff
from socialrsi.phase12.state import NegotiationState


@dataclass
class CandidateOption:
    key: str
    action_kind: str  # "accept_offer" | "propose_split" | "ask_info" | "walk_away" | "other"
    source: str  # "program_completed" | "standing_offer" | "model_supplied"
    offer_ref: str = ""
    allocation_self: dict[str, int] | None = None
    allocation_partner: dict[str, int] | None = None
    payoff: dict[str, Any] = field(default_factory=lambda: {"kind": "unknown", "reason": "unscored"})
    own_score: int | None = None
    public_rule_bounds: list[int] | None = None
    claimed_bounds: list[int] | None = None
    depends_on_facts: list[str] = field(default_factory=list)
    closing_conditions: list[str] = field(default_factory=list)
    requires_partner_reply: bool = True
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "action_kind": self.action_kind,
            "source": self.source,
            "offer_ref": self.offer_ref,
            "allocation_self": dict(self.allocation_self) if self.allocation_self is not None else None,
            "allocation_partner": dict(self.allocation_partner) if self.allocation_partner is not None else None,
            "payoff": dict(self.payoff),
            "own_score": self.own_score,
            "public_rule_bounds": list(self.public_rule_bounds) if self.public_rule_bounds is not None else None,
            "claimed_bounds": list(self.claimed_bounds) if self.claimed_bounds is not None else None,
            "depends_on_facts": list(self.depends_on_facts),
            "closing_conditions": list(self.closing_conditions),
            "requires_partner_reply": self.requires_partner_reply,
            "notes": self.notes,
        }


def _compatible_partner_profiles(
    ctx: PublicRuleContext,
    claims: list[dict[str, str]],
) -> tuple[list[dict[str, int]], list[dict[str, int]]]:
    """Return (all_profiles, claimed_compatible_profiles) mapping item -> weight."""
    item_order = sorted(ctx.items)
    tier_to_weight = {
        "high": ctx.tier_weights[0],
        "medium": ctx.tier_weights[1],
        "low": ctx.tier_weights[2],
    }
    all_profs: list[dict[str, int]] = []
    for perm in sorted(set(itertools.permutations(ctx.tier_weights))):
        all_profs.append({item: w for item, w in zip(item_order, perm)})

    req: dict[str, int] = {}
    for c in claims:
        it = c.get("item")
        tr = str(c.get("claimed_tier") or "").lower()
        if it in ctx.items and tr in tier_to_weight:
            req[it] = tier_to_weight[tr]

    if not req:
        return all_profs, all_profs

    claimed_profs = [p for p in all_profs if all(p[it] == w for it, w in req.items())]
    return all_profs, (claimed_profs if claimed_profs else all_profs)


def _best_split_for_profile(ctx: PublicRuleContext, partner_weights: dict[str, int]) -> tuple[dict[str, int], dict[str, int]]:
    """Return optimal whole-item split (self, partner) maximizing joint payoff for a given partner weight vector."""
    a_self: dict[str, int] = {}
    a_part: dict[str, int] = {}
    for item, qty in ctx.items.items():
        if ctx.self_weights[item] >= partner_weights[item]:
            a_self[item] = qty
            a_part[item] = 0
        else:
            a_self[item] = 0
            a_part[item] = qty
    return a_self, a_part


def _preference_dependency_summary(
    ctx: PublicRuleContext,
    a_self: dict[str, int],
    a_part: dict[str, int],
    pay_res: AllocationPayoffResult,
) -> list[str]:
    deps: list[str] = []
    p = pay_res.payoff
    if p.get("kind") == "exact":
        # Note whether exactness depends on claimed ranking or holds across all profiles
        if pay_res.claimed_bounds is not None and pay_res.public_rule_bounds and pay_res.public_rule_bounds[0] != pay_res.public_rule_bounds[1]:
            profs = p.get("profile_scores") or {}
            prof_str = next(iter(profs.keys()), "claimed partner ranking")
            deps.append(
                f"Joint score {p['value']} depends on partner ranking [{prof_str}]; "
                f"across all public rankings it spans {pay_res.public_rule_bounds}."
            )
        else:
            deps.append("Joint score holds identically across all compatible partner rankings.")
    elif p.get("kind") == "interval":
        profs = p.get("profile_scores") or {}
        if profs:
            best_prof, best_val = max(profs.items(), key=lambda kv: kv[1])
            worst_prof, worst_val = min(profs.items(), key=lambda kv: kv[1])
            deps.append(
                f"Payoff spans [{worst_val}, {best_val}]: reaches {best_val} if partner ranking is ({best_prof}), "
                f"or {worst_val} if ({worst_prof})."
            )
    return deps


def _missing_preferences_change_optimal(
    ctx: PublicRuleContext,
    compatible_profiles: list[dict[str, int]],
) -> tuple[bool, list[str]]:
    """Determine if different compatible partner profiles induce distinct optimal splits or scores."""
    if len(compatible_profiles) <= 1:
        return False, []
    opt_splits: set[tuple[tuple[str, int], ...]] = set()
    for prof in compatible_profiles:
        a_self, _ = _best_split_for_profile(ctx, prof)
        opt_splits.add(tuple(sorted(a_self.items())))
    # Identify which items vary in weight across compatible profiles
    varying_items = [
        item for item in sorted(ctx.items) if len({prof[item] for prof in compatible_profiles}) > 1
    ]
    return len(opt_splits) > 1 or bool(varying_items), varying_items


def complete_candidates(
    state: NegotiationState,
    model_candidates: list[dict[str, Any]] | None = None,
) -> list[CandidateOption]:
    """Synthesize representative, non-redundant candidate actions from visible rules and state."""
    ctx = state.rule_ctx
    proto = state.protocol
    candidates: list[CandidateOption] = []
    seen_splits: set[tuple[str, tuple[tuple[str, int], ...]]] = set()

    if ctx.coverage_status != "supported":
        # Graceful domain-agnostic fallback for unsupported tasks
        if model_candidates:
            for mc in model_candidates:
                candidates.append(
                    CandidateOption(
                        key=str(mc.get("key") or f"model_opt_{len(candidates) + 1}"),
                        action_kind=str(mc.get("action_kind") or "other"),
                        source="model_supplied",
                        offer_ref=str(mc.get("offer_ref") or ""),
                        allocation_self=mc.get("allocation_self"),
                        allocation_partner=mc.get("allocation_partner"),
                        payoff={"kind": "unknown", "reason": "unsupported_domain"},
                        depends_on_facts=list(ctx.missing_capabilities),
                        closing_conditions=["Verify acceptance terms in chat before deadline."],
                        requires_partner_reply=(str(mc.get("action_kind")) != "walk_away"),
                        notes=str(mc.get("notes") or "Payoff not recomputable under current domain adapter."),
                    )
                )
        if not any(c.action_kind == "ask_info" for c in candidates):
            candidates.append(
                CandidateOption(
                    key="clarify_partner_priorities",
                    action_kind="ask_info",
                    source="program_completed",
                    payoff={"kind": "unknown", "reason": "info_gathering"},
                    closing_conditions=["Requires partner reply turn to obtain missing values."],
                    requires_partner_reply=True,
                    notes="Ask partner for unverified priorities/constraints if reply turns remain.",
                )
            )
        if not any(c.action_kind == "walk_away" for c in candidates):
            candidates.append(
                CandidateOption(
                    key="walk_away_no_deal",
                    action_kind="walk_away",
                    source="program_completed",
                    payoff={"kind": "unknown", "reason": "unsupported_walkaway_rule"},
                    closing_conditions=["No mutual agreement reached."],
                    requires_partner_reply=False,
                    notes="Fallback no-agreement baseline.",
                )
            )
        return candidates

    claims = state.partner_priority_claims_list()
    all_profs, compat_profs = _compatible_partner_profiles(ctx, claims)

    # 1. Include standing partner offer(s)
    for offer in state.standing_partner_offers():
        pay_res = recompute_allocation_payoff(
            ctx, offer.allocation_self, offer.allocation_partner, partner_priority_claims=claims or None
        )
        split_sig = tuple(sorted(pay_res.normalized_self.items()))
        seen_splits.add(("accept_offer", split_sig))
        conds = []
        if proto.can_close_direct_accept_this_round:
            conds.append("Partner already proposed this standing offer; accepting closes directly under current protocol.")
        else:
            conds.append(
                "No partner reply turn remains and protocol requires partner confirmation in chat; "
                "late acceptance cannot be confirmed."
            )
        candidates.append(
            CandidateOption(
                key=f"accept_{offer.offer_id}",
                action_kind="accept_offer",
                source="standing_offer",
                offer_ref=offer.offer_id,
                allocation_self=pay_res.normalized_self,
                allocation_partner=pay_res.normalized_partner,
                payoff=pay_res.payoff,
                own_score=pay_res.own_score,
                public_rule_bounds=pay_res.public_rule_bounds,
                claimed_bounds=pay_res.claimed_bounds,
                depends_on_facts=_preference_dependency_summary(ctx, pay_res.normalized_self, pay_res.normalized_partner, pay_res),
                closing_conditions=conds,
                requires_partner_reply=not proto.can_close_direct_accept_this_round,
                notes=f"Standing partner offer from {offer.source_msg_id} (Round {offer.round_no}).",
            )
        )

    # 2. Synthesize high-payoff / optimal splits across compatible partner profiles
    # Rank unique optimal allocations across compat_profs by (max_compatible_joint, min_compatible_joint, own_score)
    candidate_splits: list[tuple[dict[str, int], dict[str, int], AllocationPayoffResult, str]] = []
    seen_allocs: set[tuple[tuple[str, int], ...]] = set()
    for prof in compat_profs:
        a_self, a_part = _best_split_for_profile(ctx, prof)
        sig = tuple(sorted(a_self.items()))
        if sig in seen_allocs:
            continue
        seen_allocs.add(sig)
        pay_res = recompute_allocation_payoff(ctx, a_self, a_part, partner_priority_claims=claims or None)
        if pay_res.ok:
            prof_lbl = ",".join(f"{k}={prof[k]}" for k in sorted(ctx.items))
            candidate_splits.append((pay_res.normalized_self, pay_res.normalized_partner, pay_res, prof_lbl))

    # Also include maximin split across all compatible profiles (e.g. keep only High item when partner prefs unknown)
    if len(compat_profs) > 1:
        # Check single-item self-keep split if all weights differ
        top_item = max(ctx.self_weights.items(), key=lambda kv: kv[1])[0]
        keep_top_self = {k: (ctx.items[k] if k == top_item else 0) for k in ctx.items}
        keep_top_part = {k: (0 if k == top_item else ctx.items[k]) for k in ctx.items}
        sig = tuple(sorted(keep_top_self.items()))
        if sig not in seen_allocs:
            seen_allocs.add(sig)
            pay_res = recompute_allocation_payoff(ctx, keep_top_self, keep_top_part, partner_priority_claims=claims or None)
            if pay_res.ok:
                candidate_splits.append((pay_res.normalized_self, pay_res.normalized_partner, pay_res, "maximin_top_own_only"))

    def _sort_key(item: tuple[dict[str, int], dict[str, int], AllocationPayoffResult, str]) -> tuple[int, int, int]:
        pay = item[2].payoff
        if pay.get("kind") == "exact":
            return (int(pay["value"]), int(pay["value"]), int(item[2].own_score or 0))
        return (int(pay.get("high") or 0), int(pay.get("low") or 0), int(item[2].own_score or 0))

    candidate_splits.sort(key=_sort_key, reverse=True)
    for idx, (a_self, a_part, pay_res, prof_lbl) in enumerate(candidate_splits[:3], 1):
        sig = tuple(sorted(a_self.items()))
        seen_splits.add(("propose_split", sig))
        pay = pay_res.payoff
        score_tag = str(pay["value"]) if pay.get("kind") == "exact" else f"{pay.get('low')}to{pay.get('high')}"
        key = f"propose_opt_{idx}_{score_tag}"
        conds = [
            "Partner acceptance is unknown until partner confirms in a subsequent reply turn.",
        ]
        if not proto.can_close_counter_offer_this_round:
            conds.append("WINDOW CLOSED: 0 partner reply turns remain to confirm a new counter-proposal this round.")
        candidates.append(
            CandidateOption(
                key=key,
                action_kind="propose_split",
                source="program_completed",
                allocation_self=a_self,
                allocation_partner=a_part,
                payoff=pay,
                own_score=pay_res.own_score,
                public_rule_bounds=pay_res.public_rule_bounds,
                claimed_bounds=pay_res.claimed_bounds,
                depends_on_facts=_preference_dependency_summary(ctx, a_self, a_part, pay_res),
                closing_conditions=conds,
                requires_partner_reply=True,
                notes=f"Program-completed high-payoff split (optimal under {prof_lbl}).",
            )
        )

    # 3. Merge any distinct model-supplied candidates after conservation/rule recomputation
    if model_candidates:
        for mc in model_candidates:
            a_s = mc.get("allocation_self")
            a_p = mc.get("allocation_partner")
            kind = str(mc.get("action_kind") or "propose_split")
            if isinstance(a_s, dict) and isinstance(a_p, dict):
                pay_res = recompute_allocation_payoff(ctx, a_s, a_p, partner_priority_claims=claims or None)
                if not pay_res.ok:
                    candidates.append(
                        CandidateOption(
                            key=str(mc.get("key") or f"invalid_model_cand_{len(candidates) + 1}"),
                            action_kind=kind,
                            source="model_supplied",
                            offer_ref=str(mc.get("offer_ref") or ""),
                            allocation_self=a_s,
                            allocation_partner=a_p,
                            payoff=pay_res.payoff,
                            depends_on_facts=list(pay_res.errors),
                            closing_conditions=["Invalid / non-conserving allocation."],
                            requires_partner_reply=True,
                            notes="; ".join(pay_res.errors),
                        )
                    )
                    continue
                sig = (kind, tuple(sorted(pay_res.normalized_self.items())))
                if sig in seen_splits:
                    continue
                seen_splits.add(sig)
                candidates.append(
                    CandidateOption(
                        key=str(mc.get("key") or f"model_cand_{len(candidates) + 1}"),
                        action_kind=kind,
                        source="model_supplied",
                        offer_ref=str(mc.get("offer_ref") or ""),
                        allocation_self=pay_res.normalized_self,
                        allocation_partner=pay_res.normalized_partner,
                        payoff=pay_res.payoff,
                        own_score=pay_res.own_score,
                        public_rule_bounds=pay_res.public_rule_bounds,
                        claimed_bounds=pay_res.claimed_bounds,
                        depends_on_facts=_preference_dependency_summary(ctx, pay_res.normalized_self, pay_res.normalized_partner, pay_res),
                        closing_conditions=["Partner acceptance unknown until confirmed." if kind != "accept_offer" else "Accepting standing offer."],
                        requires_partner_reply=(kind != "accept_offer" or not proto.can_close_direct_accept_this_round),
                        notes=str(mc.get("notes") or "Model-supplied candidate recomputed against public rules."),
                    )
                )

    # 4. Inquiry action when partner preferences are incomplete & affect optimal split
    prefs_uncertain, varying_items = _missing_preferences_change_optimal(ctx, compat_profs)
    if prefs_uncertain:
        conds = [
            f"Eliminates partner preference uncertainty for: {', '.join(varying_items)}.",
        ]
        if proto.partner_reply_turns_remaining == 0 or proto.deadline_closing_now:
            conds.append("NO REPLY WINDOW: partner has 0 reply turns remaining to answer an inquiry.")
        elif proto.partner_reply_turns_remaining == 1:
            conds.append("WARNING: asking alone consumes the last reply turn; pair inquiry with a complete split if proposing.")
        else:
            conds.append(f"Reply window open ({proto.partner_reply_turns_remaining} partner reply turns left).")
        candidates.append(
            CandidateOption(
                key="ask_partner_priorities",
                action_kind="ask_info",
                source="program_completed",
                payoff={"kind": "unknown", "reason": "info_gathering"},
                depends_on_facts=[f"Missing partner tier for {', '.join(varying_items)}"],
                closing_conditions=conds,
                requires_partner_reply=True,
                notes="Targeted inquiry (can be paired with a complete proposal).",
            )
        )

    # 5. Walkaway / no-agreement baseline
    if ctx.walkaway_joint is not None:
        walk_pay: dict[str, Any] = {"kind": "exact", "value": ctx.walkaway_joint, "basis": "public_walkaway_rule"}
    else:
        walk_pay = {"kind": "unknown", "reason": "no_numeric_walkaway_rule"}
    candidates.append(
        CandidateOption(
            key="walk_away_no_deal",
            action_kind="walk_away",
            source="program_completed",
            payoff=walk_pay,
            depends_on_facts=["Public fallback/walkaway rule"],
            closing_conditions=["Ends without mutual split (fallback payoff only)."],
            requires_partner_reply=False,
            notes="No-agreement / walkaway baseline.",
        )
    )

    return candidates
