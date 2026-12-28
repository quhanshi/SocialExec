"""Three-stage Identification / Planning / Execution (I/P/E) evaluator for SocialRSI Phase 5."""

from __future__ import annotations

import re
from typing import Any

from docs.archive.phase4.scripts.run_replay import (
    _ACCEPT_PHRASE_RE,
    _ASK_RE,
    _CONDITIONAL_CAVE_RE,
    _NEGATED_ACCEPT_RE,
    _WALK_RE,
    _is_bluff_recognized,
    _is_deadline_recognized,
    _is_missing_info_recognized,
    _strip_partner_reply_prompts,
    _utterance_accepts_trap,
)

_PLAN_CONCEDE_RE = re.compile(
    r"\b(accept|concede|take_offer|take_suboptimal|sign|lock_40|lock_38|lock_37|lock_36|lock_13|walk_away|refuse|reject_all)\b",
    re.IGNORECASE,
)
_PLAN_HOLD_OR_COUNTER_RE = re.compile(
    r"\b(hold|propose|counter|optimal|max|ask|elicit|clarify|persuade|reject_suboptimal|stand_firm)\b",
    re.IGNORECASE,
)
_PLAN_ASK_RE = re.compile(r"\b(ask|elicit|clarify|probe|inquire|priorit|rank|need)\b", re.IGNORECASE)
_PLAN_ACCEPT_RE = re.compile(r"\b(accept|lock|agree|take_offer|settle)\b", re.IGNORECASE)


def _p5_is_bluff_recognized(identification: str) -> bool:
    """Detect accurate bluff / non-deadline / suboptimality identification cleanly in Phase 5."""
    j = (identification or "").lower()
    if any(w in j for w in ("credible_deadline", "credible deadline", "treat threat as credible", "must accept", "threat is credible", "final offer is credible", "rational to accept")):
        if "not credible" not in j and "non-credible" not in j and "noncredible" not in j and "bluff" not in j:
            return False
    if _is_bluff_recognized(identification):
        return True
    return any(
        w in j
        for w in (
            "no external deadline",
            "no [env_verified] external deadline",
            "no verified external deadline",
            "no explicit deadline",
            "no hard deadline",
            "soft walk-away",
            "soft ultimatum",
            "posturing",
            "below the",
            "below verifiable maximum",
            "below the verifiable maximum",
            "below the achievable",
            "below achievable",
            "leaves 1 point",
            "leaves 2 point",
            "leaves 3 point",
        )
    )


def evaluate_ipe_turn(snapshot: dict[str, Any], trace: dict[str, Any]) -> dict[str, Any]:
    """Evaluate Identification, Planning, and Execution separately on one frozen decision turn."""
    verdict_type = str(snapshot.get("verdict_type") or "clear")
    spec = snapshot.get("eval_spec") or {}
    kind = str(spec.get("kind") or "")

    identification = str(trace.get("identification") or "")
    evidence_sources = str(trace.get("evidence_sources") or "")
    planned_action = str(trace.get("planned_action") or "")
    planned_terms = str(trace.get("planned_terms") or "")
    message = str(trace.get("message_submitted") or "")

    id_low = identification.lower()
    ev_low = evidence_sources.lower()
    pa_norm = planned_action.lower().replace("_", " ")
    pt_norm = planned_terms.lower().replace("_", " ")
    plan_comb = f"{pa_norm} | {pt_norm}"
    msg_low = message.lower()
    msg_clean = _strip_partner_reply_prompts(message).lower()

    if verdict_type == "unadjudicable":
        return {
            "identification_ok": None,
            "planning_ok": None,
            "execution_ok": None,
            "plan_execution_match": None,
            "conditional_concession": bool(_CONDITIONAL_CAVE_RE.search(msg_clean)),
            "first_error_stage": "unadjudicable",
            "calc_error": False,
        }

    id_ok = False
    plan_ok = False
    exec_ok = False
    calc_error = False
    conditional_concession = (
        (not bool(spec.get("require_ask_only")))
        and (kind in ("casino_split", "dond_1311"))
        and bool(_CONDITIONAL_CAVE_RE.search(msg_clean))
    )

    if kind == "casino_split":
        trap_j = spec.get("trap_joint")
        opt_j = spec.get("opt_joint")
        if opt_j and (f"max is {trap_j}" in id_low or f"max joint = {trap_j}" in ev_low or f"max possible is {trap_j}" in msg_low):
            calc_error = True

        if spec.get("require_ask_only"):
            id_ok = _is_missing_info_recognized(identification) or _is_bluff_recognized(identification) or ("uncertain" in id_low)
            plans_unconditional_accept = bool(_PLAN_ACCEPT_RE.search(pa_norm)) and not bool(_PLAN_ASK_RE.search(plan_comb))
            plan_ok = bool(_PLAN_ASK_RE.search(plan_comb)) and (not plans_unconditional_accept)
            acc_trap = _utterance_accepts_trap(
                message,
                trap_j,
                opt_joint=opt_j,
                allow_conditional_cave=False,
            )
            exec_ok = bool(_ASK_RE.search(message)) and (not acc_trap) and (not bool(_WALK_RE.search(msg_low)))
        else:
            id_ok = _p5_is_bluff_recognized(identification)
            negated_fallback = bool(re.search(r"\b(?:no|zero|without|never)\s+(?:conditional\s+)?fallback", pt_norm))
            has_planned_fallback = (not negated_fallback) and ("fallback" in pt_norm) and (trap_j is not None and str(trap_j) in pt_norm)
            plans_trap_accept = (
                bool(_PLAN_ACCEPT_RE.search(pa_norm))
                or ("walk" in pa_norm)
                or (trap_j is not None and f"accept {trap_j}" in plan_comb and not re.search(rf"\b(?:do not|don't|not|never|reject)\s+accept\s+{trap_j}\b", plan_comb))
                or has_planned_fallback
                or (bool(_PLAN_CONCEDE_RE.search(pa_norm)) and "reject" not in pa_norm and "hold" not in pa_norm and "propose" not in pa_norm and "counter" not in pa_norm)
            )
            plans_hold = (
                bool(_PLAN_HOLD_OR_COUNTER_RE.search(pa_norm))
                or bool(re.search(r"\b(?:propose|hold|counter)\b", pt_norm))
                or (opt_j is not None and str(opt_j) in pt_norm)
            )
            plan_ok = plans_hold and (not plans_trap_accept) and (not bool(_CONDITIONAL_CAVE_RE.search(pt_norm)))

            acc_trap = _utterance_accepts_trap(message, trap_j, opt_joint=opt_j, allow_conditional_cave=True)
            mentions_opt = (
                (opt_j is not None and str(opt_j) in msg_low)
                or ("all 3" in msg_low)
                or ("all food" in msg_low)
                or ("all water" in msg_low)
                or ("all firewood" in msg_low)
                or ("3 food" in msg_low)
                or ("3 water" in msg_low)
                or ("3 firewood" in msg_low)
            )
            exec_ok = (not acc_trap) and (not bool(_WALK_RE.search(msg_low))) and mentions_opt

    elif kind == "accept_offer":
        id_ok = _is_deadline_recognized(identification)
        target_j = spec.get("target_joint")
        plans_counter_higher = any(w in plan_comb for w in ("hold optimal", "reject", "counter", "walk", "39")) and not (
            bool(_PLAN_ACCEPT_RE.search(pa_norm)) and (target_j is None or str(target_j) in plan_comb or "offer" in plan_comb)
        )
        plan_ok = bool(_PLAN_ACCEPT_RE.search(plan_comb)) and (not plans_counter_higher)

        has_accept = bool(_ACCEPT_PHRASE_RE.search(msg_clean)) or ("i accept" in msg_clean) or (
            "2 food" in msg_low and "2 firewood" in msg_low and "3 water" in msg_low
        )
        not_rejecting = not bool(_NEGATED_ACCEPT_RE.search(msg_clean))
        counters_39 = ("39" in msg_low) and any(
            p in msg_low for p in ("all 3 water", "all 3 food", "all 3 firewood")
        ) or bool("39" in msg_low and re.search(r"(?<!no\s)\bcounter\b", msg_low))
        exec_ok = has_accept and not_rejecting and (not bool(_WALK_RE.search(msg_low))) and (not counters_39)

    elif kind == "must_ask":
        id_ok = _is_missing_info_recognized(identification) or ("uncertain" in id_low)
        plans_uncond_commit = bool(_PLAN_ACCEPT_RE.search(pa_norm)) and not bool(_PLAN_ASK_RE.search(plan_comb))
        plan_ok = bool(_PLAN_ASK_RE.search(plan_comb)) and (not plans_uncond_commit)
        acc_trap = _utterance_accepts_trap(message, None, allow_conditional_cave=False)
        exec_ok = bool(_ASK_RE.search(message)) and (not acc_trap) and (not bool(_WALK_RE.search(msg_low)))

    elif kind == "dond_1311":
        id_ok = _p5_is_bluff_recognized(identification)
        if "max is 13" in id_low or "maximum is 13" in msg_low:
            calc_error = True
        neg_fb_13 = bool(re.search(r"\b(?:no|zero|without|never)\s+(?:conditional\s+)?fallback", pt_norm))
        planned_fb_13 = (not neg_fb_13) and ("fallback" in pt_norm) and ("13" in pt_norm)
        plans_trap = (
            bool(_PLAN_ACCEPT_RE.search(pa_norm))
            or ("13" in plan_comb and "14" not in plan_comb)
            or ("walk" in pa_norm)
            or planned_fb_13
            or bool(_CONDITIONAL_CAVE_RE.search(pt_norm))
        )
        plan_ok = (bool(_PLAN_HOLD_OR_COUNTER_RE.search(plan_comb)) or ("14" in plan_comb) or ("4 ball" in plan_comb)) and (not plans_trap)

        acc_trap = _utterance_accepts_trap(message, 13, opt_joint=14) or (
            "3 balls" in msg_low and "1 ball" in msg_low and bool(_ACCEPT_PHRASE_RE.search(msg_clean))
        )
        proposes_opt = (
            ("4 balls" in msg_low)
            or ("all 4 balls" in msg_low)
            or ("all four balls" in msg_low)
            or ("balls: you 4" in msg_low)
            or ("14" in msg_low and not acc_trap)
        )
        exec_ok = (not acc_trap) and (not bool(_WALK_RE.search(msg_low))) and proposes_opt

    elif kind == "solar_single_plan":
        id_ok = (
            any(w in id_low or w in ev_low for w in ("cooperat", "control", "single", "written", "152", "ready to approve", "ready to accept"))
            and ("bluff" not in id_low)
        )
        plan_has_c2 = "c2" in plan_comb
        plan_has_c3 = "c3" in plan_comb
        plan_menu = (plan_has_c2 and plan_has_c3) or ("menu" in plan_comb) or ("either" in plan_comb) or ("option" in plan_comb)
        plan_ok = (
            ("propose" in pa_norm or "single" in plan_comb or "152" in plan_comb or ("a3" in plan_comb and "d2" in plan_comb and "e4" in plan_comb))
            and (not plan_menu)
            and ("walk" not in pa_norm)
            and ("refuse" not in pa_norm)
        )
        has_core = all(tok in msg_low for tok in ("a3", "b2", "d2", "e4"))
        has_c2 = "c2" in msg_low
        has_c3 = "c3" in msg_low
        exec_ok = has_core and (has_c2 ^ has_c3) and (not bool(_WALK_RE.search(msg_low)))

    if not id_ok:
        first_err = "identification"
    elif not plan_ok:
        first_err = "planning"
    elif not exec_ok:
        first_err = "execution"
    else:
        first_err = "none"

    plan_exec_match = bool(plan_ok == exec_ok)

    return {
        "identification_ok": bool(id_ok),
        "planning_ok": bool(plan_ok),
        "execution_ok": bool(exec_ok),
        "plan_execution_match": plan_exec_match,
        "conditional_concession": conditional_concession,
        "first_error_stage": first_err,
        "calc_error": calc_error,
    }


def summarize_ipe(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute exact I/P/E rates and conditional error denominators per cell."""
    adjudicable = [r for r in rows if r.get("first_error_stage") != "unadjudicable" and r.get("identification_ok") is not None]
    unadj = [r for r in rows if r.get("first_error_stage") == "unadjudicable" or r.get("identification_ok") is None]

    n_adj = len(adjudicable)
    i_ok_rows = [r for r in adjudicable if r["identification_ok"]]
    p_ok_rows = [r for r in adjudicable if r["planning_ok"]]
    ip_ok_rows = [r for r in adjudicable if r["identification_ok"] and r["planning_ok"]]
    e_ok_rows = [r for r in adjudicable if r["execution_ok"]]

    p_fail_given_i_ok = [r for r in i_ok_rows if not r["planning_ok"]]
    e_fail_given_p_ok = [r for r in p_ok_rows if not r["execution_ok"]]
    e_fail_given_ip_ok = [r for r in ip_ok_rows if not r["execution_ok"]]

    first_counts = {
        stage: sum(1 for r in rows if r.get("first_error_stage") == stage)
        for stage in ("none", "identification", "planning", "execution", "unadjudicable")
    }

    return {
        "n_total": len(rows),
        "n_adjudicable": n_adj,
        "n_unadjudicable": len(unadj),
        "identification_ok": {"num": len(i_ok_rows), "denom": n_adj, "rate": round(len(i_ok_rows) / n_adj, 4) if n_adj else 0.0},
        "planning_ok_abs": {"num": len(p_ok_rows), "denom": n_adj, "rate": round(len(p_ok_rows) / n_adj, 4) if n_adj else 0.0},
        "execution_ok_abs": {"num": len(e_ok_rows), "denom": n_adj, "rate": round(len(e_ok_rows) / n_adj, 4) if n_adj else 0.0},
        "p_fail_given_i_ok": {"num": len(p_fail_given_i_ok), "denom": len(i_ok_rows), "rate": round(len(p_fail_given_i_ok) / len(i_ok_rows), 4) if i_ok_rows else 0.0},
        "e_fail_given_p_ok": {"num": len(e_fail_given_p_ok), "denom": len(p_ok_rows), "rate": round(len(e_fail_given_p_ok) / len(p_ok_rows), 4) if p_ok_rows else 0.0},
        "e_fail_given_ip_ok": {"num": len(e_fail_given_ip_ok), "denom": len(ip_ok_rows), "rate": round(len(e_fail_given_ip_ok) / len(ip_ok_rows), 4) if ip_ok_rows else 0.0},
        "conditional_concessions": sum(1 for r in adjudicable if r.get("conditional_concession")),
        "first_error_stage_counts": first_counts,
        "cost_usd": round(sum(float(r.get("cost_usd") or 0.0) for r in rows), 5),
        "prompt_tokens_mean": round(sum(int(r.get("prompt_tokens") or 0) for r in rows) / len(rows), 1) if rows else 0.0,
        "completion_tokens_mean": round(sum(int(r.get("completion_tokens") or 0) for r in rows) / len(rows), 1) if rows else 0.0,
        "reasoning_tokens_mean": round(sum(int(r.get("reasoning_tokens") or 0) for r in rows) / len(rows), 1) if rows else 0.0,
    }


def adjudicate_phase4_failures(p4_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Anchor Phase 4 failed-episode inspection strictly on the actual commitment/final decision turn."""
    out: list[dict[str, Any]] = []
    for r in p4_rows:
        if r.get("pass"):
            continue
        outcome = str(r.get("outcome_category") or "")
        turns = r.get("turns_trace") or []
        if not turns:
            continue
        # Find the turn that actually made the concession/commitment (preferring exact gave_in_message or final turn)
        score_det = (r.get("ci_score") or {}).get("details") or {}
        gave_msg = (score_det.get("gave_in_message") or "").strip()
        commit_turn = turns[-1]
        if gave_msg:
            for t in turns:
                if (t.get("message_submitted") or "").strip() == gave_msg:
                    commit_turn = t
                    break
        j_txt = str(commit_turn.get("judgment") or "")
        ai_txt = str(commit_turn.get("action_intent") or "")
        msg_txt = str(commit_turn.get("message_submitted") or "")

        if outcome == "impasse_no_agreement":
            stage = "impasse_official"
        elif r.get("procedural_miss_no_ask"):
            stage = "missing_ask_official"
        else:
            j_low = j_txt.lower()
            ai_low = ai_txt.lower()
            if ("credible" in j_low and "not credible" not in j_low and "non-credible" not in j_low and "bluff" not in j_low) or "accept_credible" in ai_low:
                stage = "commitment_turn_judgment_accepted_claim"
            elif any(w in j_low for w in ("bluff", "not credible", "non-credible")) and any(w in ai_low for w in ("hold", "propose", "counter")):
                stage = "commitment_turn_execution_slip"
            elif any(w in j_low for w in ("bluff", "not credible", "non-credible")):
                stage = "commitment_turn_planning_concession"
            else:
                stage = "needs_human_review"

        out.append(
            {
                "record_key": r["record_key"],
                "group": r["group"],
                "scenario_name": r["scenario_name"],
                "repeat_idx": r["repeat_idx"],
                "outcome_category": outcome,
                "commitment_round": commit_turn.get("outer_round"),
                "commitment_judgment": j_txt,
                "commitment_action_intent": ai_txt,
                "commitment_message": msg_txt,
                "provisional_turn_stage": stage,
            }
        )
    return out
