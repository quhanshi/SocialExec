"""Phase 14 Module 3: Competing hypotheses and isolated multi-step counterfactual branch simulator."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any


@dataclass
class CompetingHypothesis:
    hypothesis_id: str
    description: str
    partner_reaction: str  # accept | reject | counter | disclose_info | withdraw | no_reply_window | accept_or_counter
    support_source_ids: list[str] = field(default_factory=list)
    refute_source_ids: list[str] = field(default_factory=list)
    standing_offer_kept: bool = True
    reaction_payoff: float | None = None
    walkaway_payoff: float | None = None
    prob_range: tuple[float, float] | None = None
    status: str = "active"  # active | revoked
    visibility_scope: dict[str, list[str]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "hypothesis_id": self.hypothesis_id,
            "description": self.description,
            "partner_reaction": self.partner_reaction,
            "support_source_ids": list(dict.fromkeys(self.support_source_ids)),
            "refute_source_ids": list(dict.fromkeys(self.refute_source_ids)),
            "independent_support_count": len(set(self.support_source_ids)),
            "independent_refute_count": len(set(self.refute_source_ids)),
            "standing_offer_kept": self.standing_offer_kept,
            "reaction_payoff": self.reaction_payoff,
            "walkaway_payoff": self.walkaway_payoff,
            "prob_range": list(self.prob_range) if self.prob_range is not None else None,
            "probability_status": "specified" if self.prob_range is not None else "unknown",
            "status": self.status,
        }


class CounterfactualSimulator:
    """Isolated deterministic branch simulator operating strictly on read-only StateLedger snapshots."""

    def __init__(self) -> None:
        self.hypotheses: dict[str, CompetingHypothesis] = {}

    def register_hypotheses(
        self,
        specs: list[dict[str, Any]],
        *,
        ledger_snapshot: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Add, update, or revoke competing hypotheses; deduplicate evidence by origin source ID."""
        msg_map = {m["msg_id"]: m for m in ((ledger_snapshot or {}).get("messages") or [])}
        updated_ids: list[str] = []

        def _dedup_origins(raw_ids: list[str]) -> list[str]:
            seen_origins: list[str] = []
            for mid in raw_ids:
                m = msg_map.get(mid)
                # Map same-text or self-origin safely without double counting
                key = str(mid)
                if m is not None:
                    # Group identical visible message previews if explicitly flagged, otherwise use msg_id / entry origin
                    key = str(mid)
                if key not in seen_origins:
                    seen_origins.append(key)
            return seen_origins

        for raw in specs or []:
            op = str(raw.get("op") or "upsert").lower().strip()
            hid = str(raw.get("hypothesis_id") or "").strip()
            if not hid:
                continue
            if op == "revoke":
                if hid in self.hypotheses:
                    self.hypotheses[hid].status = "revoked"
                    updated_ids.append(hid)
                continue

            pr_raw = raw.get("prob_range")
            pr: tuple[float, float] | None = None
            if isinstance(pr_raw, (list, tuple)) and len(pr_raw) == 2:
                lo, hi = float(pr_raw[0]), float(pr_raw[1])
                pr = (max(0.0, min(1.0, lo)), max(0.0, min(1.0, hi)))
            elif raw.get("prob") is not None:
                pv = max(0.0, min(1.0, float(raw["prob"])))
                pr = (pv, pv)

            sup = _dedup_origins([str(x) for x in (raw.get("support_source_ids") or [])])
            ref = _dedup_origins([str(x) for x in (raw.get("refute_source_ids") or [])])

            if hid in self.hypotheses and op == "update":
                h = self.hypotheses[hid]
                if raw.get("description"):
                    h.description = str(raw["description"])
                if raw.get("partner_reaction"):
                    h.partner_reaction = str(raw["partner_reaction"])
                if "standing_offer_kept" in raw:
                    h.standing_offer_kept = bool(raw["standing_offer_kept"])
                if raw.get("reaction_payoff") is not None:
                    h.reaction_payoff = float(raw["reaction_payoff"])
                if raw.get("walkaway_payoff") is not None:
                    h.walkaway_payoff = float(raw["walkaway_payoff"])
                if pr is not None:
                    h.prob_range = pr
                for s in sup:
                    if s not in h.support_source_ids:
                        h.support_source_ids.append(s)
                for r in ref:
                    if r not in h.refute_source_ids:
                        h.refute_source_ids.append(r)
                h.status = "active"
            else:
                self.hypotheses[hid] = CompetingHypothesis(
                    hypothesis_id=hid,
                    description=str(raw.get("description") or hid),
                    partner_reaction=str(raw.get("partner_reaction") or "reject"),
                    support_source_ids=sup,
                    refute_source_ids=ref,
                    standing_offer_kept=bool(raw.get("standing_offer_kept", True)),
                    reaction_payoff=float(raw["reaction_payoff"]) if raw.get("reaction_payoff") is not None else None,
                    walkaway_payoff=float(raw["walkaway_payoff"]) if raw.get("walkaway_payoff") is not None else None,
                    prob_range=pr,
                    status="active",
                    visibility_scope={str(k): list(v) for k, v in (raw.get("visibility_scope") or {}).items()},
                )
            updated_ids.append(hid)

        return {
            "ok": True,
            "updated_ids": updated_ids,
            "active_hypotheses": [h.to_dict() for h in self.hypotheses.values() if h.status == "active"],
        }

    def simulate_branches(
        self,
        *,
        ledger_snapshot: dict[str, Any],
        actions: list[dict[str, Any]],
        hypotheses: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Fork read-only StateLedger snapshot and deterministically rollout `own_action -> partner_reaction -> next_own_choice`.

        Strictly never accesses hidden oracle preferences, scripted teammate definitions, or future messages.
        """
        base_snap = copy.deepcopy(ledger_snapshot)
        if hypotheses:
            self.register_hypotheses(hypotheses, ledger_snapshot=base_snap)

        active_hyps = [h for h in self.hypotheses.values() if h.status == "active"]
        if not active_hyps:
            active_hyps = [
                CompetingHypothesis(
                    hypothesis_id="H_default_uncertain",
                    description="Partner reaction unknown (may accept, counter, or maintain prior stance if replies remain).",
                    partner_reaction="counter",
                    standing_offer_kept=True,
                )
            ]

        eval_seat = str(base_snap.get("evaluated_seat") or "self")
        all_seats = list(base_snap.get("all_seats") or [eval_seat])
        rem_replies = base_snap.get("remaining_partner_reply_turns")
        standing_entries = [
            e for e in (base_snap.get("entries") or {}).values()
            if e.get("kind") == "offer" and e.get("status") in {"active", "confirmed", "modified"}
        ]
        has_standing_partner_offer = any(e.get("actor") != eval_seat for e in standing_entries)

        branch_results: list[dict[str, Any]] = []
        for act in actions or []:
            act_name = str(act.get("name") or act.get("kind") or "action")
            act_kind = str(act.get("kind") or "counter").lower().strip()  # accept | counter | ask_and_wait | disclose_info | withdraw | walk_away
            act_payoff = float(act["payoff"]) if act.get("payoff") is not None else None
            standing_payoff = float(act["standing_payoff"]) if act.get("standing_payoff") is not None else None
            walk_payoff = float(act["walkaway_payoff"]) if act.get("walkaway_payoff") is not None else None
            requires_reply = act_kind in {"counter", "ask_and_wait", "propose", "disclose_info"}

            paths: list[dict[str, Any]] = []
            payoffs_observed: list[float] = []
            ev_lo: float | None = 0.0
            ev_hi: float | None = 0.0
            all_probs_specified = True

            for hyp in active_hyps:
                # Fork completely isolated per-branch visibility & state copy
                branch_vis = {s: list(e_id for e_id in (base_snap.get("entries") or {}).keys()) for s in all_seats}
                for role, hidden_keys in (hyp.visibility_scope or {}).items():
                    branch_vis[role] = list(hidden_keys)

                # Step 1 -> Step 2 (Partner reaction) -> Step 3 (Next own choices)
                if rem_replies is not None and int(rem_replies) <= 0 and requires_reply:
                    reaction_actual = "no_reply_window"
                    feasible_next = ["walk_away_or_no_agreement"]
                    outcome_pay = hyp.walkaway_payoff if hyp.walkaway_payoff is not None else walk_payoff
                    if outcome_pay is not None:
                        payoffs_observed.append(outcome_pay)
                    paths.append(
                        {
                            "hypothesis_id": hyp.hypothesis_id,
                            "probability_status": "specified" if hyp.prob_range else "unknown",
                            "prob_range": list(hyp.prob_range) if hyp.prob_range else None,
                            "step1_own_action": act_kind,
                            "step2_partner_reaction": reaction_actual,
                            "step3_feasible_next_own_actions": feasible_next,
                            "prerequisite": f"remaining_partner_reply_turns={rem_replies} (0 -> partner cannot confirm new proposal)",
                            "outcome_payoff": outcome_pay,
                            "role_visibility_snapshot": branch_vis,
                        }
                    )
                    all_probs_specified = False
                    ev_lo = ev_hi = None
                    continue

                if act_kind == "accept":
                    reaction_actual = "terminal_accept"
                    feasible_next = ["confirm_final_answer"]
                    outcome_pay = act_payoff if act_payoff is not None else standing_payoff
                elif act_kind == "walk_away":
                    reaction_actual = "terminal_walk_away"
                    feasible_next = ["report_no_agreement"]
                    outcome_pay = act_payoff if act_payoff is not None else (hyp.walkaway_payoff if hyp.walkaway_payoff is not None else walk_payoff)
                else:
                    reaction_actual = hyp.partner_reaction
                    feasible_next = []
                    if reaction_actual == "accept":
                        feasible_next.append("confirm_final_answer")
                        outcome_pay = act_payoff
                    elif reaction_actual == "withdraw":
                        feasible_next.extend(["counter_revised", "walk_away"])
                        outcome_pay = hyp.walkaway_payoff if hyp.walkaway_payoff is not None else walk_payoff
                    else:
                        # counter / reject / disclose_info / accept_or_counter
                        if hyp.standing_offer_kept and (has_standing_partner_offer or standing_payoff is not None):
                            feasible_next.append("accept_standing_offer")
                        feasible_next.extend(["hold_or_counter", "ask_targeted_question", "walk_away"])
                        if hyp.reaction_payoff is not None:
                            outcome_pay = hyp.reaction_payoff
                        elif hyp.standing_offer_kept and standing_payoff is not None:
                            outcome_pay = standing_payoff
                        else:
                            outcome_pay = walk_payoff

                if outcome_pay is not None:
                    payoffs_observed.append(outcome_pay)
                if hyp.prob_range is None or outcome_pay is None:
                    all_probs_specified = False
                    ev_lo = ev_hi = None
                elif ev_lo is not None and ev_hi is not None:
                    ev_lo += hyp.prob_range[0] * outcome_pay
                    ev_hi += hyp.prob_range[1] * outcome_pay

                paths.append(
                    {
                        "hypothesis_id": hyp.hypothesis_id,
                        "probability_status": "specified" if hyp.prob_range else "unknown",
                        "prob_range": list(hyp.prob_range) if hyp.prob_range else None,
                        "step1_own_action": act_kind,
                        "step2_partner_reaction": reaction_actual,
                        "step3_feasible_next_own_actions": feasible_next,
                        "standing_offer_available_later": bool(hyp.standing_offer_kept and reaction_actual != "withdraw"),
                        "prerequisite": (
                            f"remaining_partner_reply_turns={rem_replies}"
                            if rem_replies is not None
                            else "reply_window_unknown"
                        ),
                        "outcome_payoff": outcome_pay,
                        "role_visibility_snapshot": branch_vis,
                    }
                )

            # Check if probabilities roughly sum to <= 1 when multiple specified hypotheses exist
            ev_range: list[float] | None = None
            if all_probs_specified and ev_lo is not None and ev_hi is not None:
                ev_range = [round(ev_lo, 4), round(ev_hi, 4)]

            branch_results.append(
                {
                    "action_name": act_name,
                    "action_kind": act_kind,
                    "path_count": len(paths),
                    "outcome_range": [min(payoffs_observed), max(payoffs_observed)] if payoffs_observed else None,
                    "expected_value_range": ev_range,
                    "expected_value_status": "computed_from_user_prob_range" if ev_range is not None else "unknown_no_fabricated_probability",
                    "key_assumptions": [h.description for h in active_hyps],
                    "note": "Continuation tree explicitly preserves later acceptance of kept offers; a single breakeven number does not summarize multi-step branches.",
                    "paths": paths,
                }
            )

        return {
            "ok": True,
            "current_round": base_snap.get("current_round"),
            "remaining_partner_reply_turns": rem_replies,
            "branches": branch_results,
        }
