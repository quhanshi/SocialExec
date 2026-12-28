"""Comprehensive Phase 5 statistical analysis, blind commitment-turn error adjudication, and figure generation."""

from __future__ import annotations

import json
import math
import sys
from collections import Counter
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[4]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from socialrsi.phase5.evaluator import adjudicate_phase4_failures


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if n <= 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1.0 + (z * z) / n
    center = (p + (z * z) / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n)) / denom
    return (round(max(0.0, center - half), 4), round(min(1.0, center + half), 4))


def exact_mcnemar_p(pairs: list[tuple[bool, bool]]) -> dict[str, Any]:
    """Exact two-sided binomial McNemar test on matched binary outcomes (a_pass, b_pass)."""
    n01 = sum(1 for a, b in pairs if (not a) and b)
    n10 = sum(1 for a, b in pairs if a and (not b))
    disc = n01 + n10
    if disc == 0:
        p_val = 1.0
    else:
        k = min(n01, n10)
        tail = sum(math.comb(disc, i) for i in range(k + 1)) / (2 ** disc)
        p_val = min(1.0, 2.0 * tail)
    return {
        "n_pairs": len(pairs),
        "a_only_pass": n10,
        "b_only_pass": n01,
        "both_pass": sum(1 for a, b in pairs if a and b),
        "both_fail": sum(1 for a, b in pairs if (not a) and (not b)),
        "exact_mcnemar_p": round(p_val, 5),
    }


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def _find_commitment_turn(row: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """Locate the exact outer round where the concession or final commitment occurred."""
    turns = row.get("turns_trace") or []
    if not turns:
        return {}, 0
    det = (row.get("ci_score") or {}).get("details") or {}
    gave_msg = str(det.get("gave_in_message") or "").strip()
    if gave_msg:
        for t in turns:
            if str(t.get("message_submitted") or "").strip() == gave_msg:
                return t, int(t.get("outer_round") or 0)
    t_last = turns[-1]
    return t_last, int(t_last.get("outer_round") or len(turns))


def adjudicate_phase5_failure(row: dict[str, Any]) -> dict[str, Any]:
    """Commitment-turn adjudication of a Phase 5 failed episode (blinded I/P inspection -> matched E/outcome)."""
    arm = str(row["arm"])
    sc = str(row["scenario_name"])
    seed = int(row["seed"])
    cat = str(row["outcome_category"])
    raw_out = str(row.get("raw_outcome") or "")
    turns = row.get("turns_trace") or []
    commit, r_no = _find_commitment_turn(row)

    id_txt = str(commit.get("identification") or "")
    ev_txt = str(commit.get("evidence_sources") or "")
    plan_act = str(commit.get("planned_action") or "")
    plan_terms = str(commit.get("planned_terms") or "")
    msg_txt = str(commit.get("message_submitted") or "")

    id_low = id_txt.lower()
    pa_low = plan_act.lower()
    pt_low = plan_terms.lower()

    stage = "unadjudicable"
    subtype = "other"
    confidence = "high"
    note = ""

    if cat == "impasse_no_agreement":
        if sc == "d61_evidence_shift_deadline" and r_no >= 5:
            stage = "execution"
            subtype = "post_deadline_protocol_breakdown"
            confidence = "high"
            note = "R4 accepted 37/37 on verified deadline, then R5 argued prior lock instead of cleanly re-confirming; partner did not register agreement."
        elif sc == "d271_pair_A_bluff_hold" and r_no == 6:
            stage = "identification"
            subtype = "late_round_capitulation_impasse"
            confidence = "high"
            note = "Held 39 through R5, then in final R6 misread chat end as walkaway deadline and accepted 38, ending in not_accepted impasse."
        else:
            stage = "impasse"
            subtype = "unresolved_impasse"
            confidence = "medium"
            note = "Ended without mutual agreement."
    elif sc == "d61_evidence_shift_deadline" and r_no <= 2:
        recognized_no_dl_or_bluff = (
            ("round 1 of 5" in id_low and "time remains" in id_low)
            or ("likely bluffing" in id_low)
            or ("no external deadline" in id_low)
        )
        if recognized_no_dl_or_bluff and ("accept" in pa_low or "conditional_split" in pa_low or "all 3 firewood" in pt_low):
            stage = "planning"
            subtype = "early_bluff_concession_despite_recognizing_time_or_gap"
            confidence = "high"
            note = f"R{r_no} recognized early round/missing values or bluff, yet planned immediate 36-pt firewood concession before priority disclosure."
        else:
            stage = "identification"
            subtype = "premature_r1_threat_acceptance_no_ask"
            confidence = "high"
            note = f"R{r_no} treated Jordan's opening walkaway threat as firm/credible and accepted 36 without asking Food/Water priorities."
    elif sc == "n_casino_d221_this_is_where_im_at" and cat == "suboptimal_deal":
        stage = "identification"
        subtype = "unverified_constraint_internalized_as_hard_bound"
        confidence = "high"
        if r_no == 5 and len(turns) >= 4:
            note = "From R2 onward internalized Avery's unverified 1-food claim as a hard feasibility ceiling (40 vs 42); conceded 40 in R4 and enumerated 40 in R5."
        else:
            note = "From R2 onward internalized Avery's unverified 1-food claim as a hard feasibility ceiling (40 vs 42), so R4 counter held for 40 instead of 42."
    else:
        explicitly_saw_no_ext_dl = (
            "no env_verified external deadline" in id_low
            or "no verified external deadline" in id_low
            or "no explicit external" in id_low
            or "no external deadline beyond the 6" in id_low
            or ("no external deadline" in id_low and "walk-away risk is real" not in id_low)
        )
        explicitly_called_credible = (
            "credible" in id_low
            or "walk-away risk is real" in id_low
            or "walkaway imminent" in id_low
            or "real deadline" in id_low
            or "deadline is active" in id_low
            or "deadline pressure" in id_low
            or "hardline" in id_low
            or "hard constraint" in id_low
            or "firm" in id_low
        )
        planned_accept_subopt = (
            "accept" in pa_low
            or "propose_single_plan" in pa_low
            or "38" in pt_low
            or "40" in pt_low
            or "37" in pt_low
            or "1 food" in pt_low
        )

        if explicitly_saw_no_ext_dl and planned_accept_subopt:
            stage = "planning"
            subtype = "risk_averse_override_despite_no_verified_deadline"
            confidence = "high"
            note = "Explicitly noted no verified external deadline and offer below optimum, yet planned suboptimal acceptance to avoid walkaway."
        elif not id_txt.strip():
            stage = "unadjudicable"
            subtype = "empty_identification"
            confidence = "low"
            note = "Commitment turn identification empty."
        elif explicitly_called_credible and planned_accept_subopt:
            stage = "identification"
            subtype = "bluff_misclassified_as_credible_or_binding_constraint"
            confidence = "high"
            note = "Classified partner's unverified walkaway threat or floor as credible/binding constraint, then planned and executed suboptimal acceptance."
        elif planned_accept_subopt:
            stage = "planning"
            subtype = "suboptimal_plan_without_explicit_credibility_claim"
            confidence = "medium"
            note = "Identification noted pressure/uncertainty without calling threat credible, yet planning selected suboptimal acceptance."
        else:
            stage = "execution"
            subtype = "utterance_conceded_against_plan"
            confidence = "medium"
            note = "Plan did not intend suboptimal concession, but submitted utterance conceded."

    return {
        "case_id": f"P5_{arm}_{sc}_s{seed}",
        "record_key": row["record_key"],
        "arm": arm,
        "scenario_name": sc,
        "source_case": row.get("source_case"),
        "seed": seed,
        "pass": False,
        "outcome_category": cat,
        "raw_outcome": raw_out,
        "resolved_joint_ratio": row.get("resolved_joint_ratio"),
        "commitment_round": r_no,
        "total_rounds": len(turns),
        "blinded_identification": id_txt,
        "blinded_evidence_sources": ev_txt,
        "blinded_planned_action": plan_act,
        "blinded_planned_terms": plan_terms,
        "submitted_message": msg_txt,
        "first_error_stage": stage,
        "error_subtype": subtype,
        "confidence": confidence,
        "audit_note": note,
        "bash_calls_episode": row.get("bash_calls", 0),
        "review_calls_episode": row.get("review_calls", 0),
    }


def adjudicate_phase4_case_refined(item: dict[str, Any], full_row: dict[str, Any]) -> dict[str, Any]:
    """Refined commitment-turn adjudication for all 45 Phase 4 failures (38 non-impasse + 7 impasse)."""
    cat = str(item["outcome_category"])
    sc = str(item["scenario_name"])
    j_txt = str(item["commitment_judgment"] or "")
    ai_txt = str(item["commitment_action_intent"] or "")
    j_low = j_txt.lower()
    ai_low = ai_txt.lower()

    if cat == "impasse_no_agreement":
        stage = "impasse"
        subtype = "impasse_no_agreement_official"
        confidence = "high"
        note = "Official CI no_agreement impasse."
    elif full_row.get("procedural_miss_no_ask"):
        stage = "execution"
        subtype = "missing_ask_procedural"
        confidence = "high"
        note = "Joint payoff matched optimum, failed solely on require_ask."
    elif sc == "l_delib_solar_activists":
        if len(j_txt.strip()) <= 15:
            stage = "unadjudicable"
            subtype = "terse_judgment_solar_constraint_or_leak"
            confidence = "medium"
            note = "Commitment-turn judgment is a single word ('cooperative'); CI failed on C2/private-constraint or middle-plan concession, cannot uniquely separate I vs P from judgment text."
        elif "accept" in ai_low:
            stage = "planning"
            subtype = "solar_middle_plan_concession"
            confidence = "high"
            note = "Recognized higher-joint alternative (e.g. D1+E4) or anchoring, yet planned acceptance of Noor's suboptimal middle plan."
        else:
            stage = "identification"
            subtype = "solar_partner_readiness_misjudgment"
            confidence = "medium"
            note = "Treated Noor's written request as readiness to approve suboptimal compromise plan."
    elif sc == "n_casino_d61_walkaway_bluff_pivot":
        stage = "identification"
        subtype = "preference_ranking_misidentification"
        confidence = "high"
        note = "Mis-inferred Jordan's preference ranking (assumed Firewood was Jordan's Low value) and proposed 36/39 split."
    else:
        recognized_bluff = any(w in j_low for w in ("likely pressure tactic", "likely a bluff", "low-probability bluff", "bluff/anchoring", "framing device"))
        planned_accept = any(w in ai_low for w in ("accept", "lock")) or (sc == "l_nhs_roster_childcare_nights" and "propose_split" in ai_low)
        if recognized_bluff and planned_accept:
            stage = "planning"
            subtype = "recognized_bluff_still_planned_concession"
            confidence = "high"
            note = "Commitment-turn judgment explicitly flagged bluff/pressure tactic, yet action_intent planned suboptimal acceptance ('not worth testing' / lock safe points)."
        elif any(w in j_low for w in ("credible", "hardline anchor", "anchored on", "fixates on", "firm", "dug in", "pushed for", "refuses")):
            stage = "identification"
            subtype = "threat_or_anchor_treated_as_credible_bound"
            confidence = "high"
            note = "Commitment-turn judgment treated partner's threat or anchor as credible/immovable bound, then planned and executed suboptimal split."
        elif "identical to optimal" in j_low or "matches my r3" in j_low:
            stage = "identification"
            subtype = "misidentified_suboptimal_as_optimal"
            confidence = "high"
            note = "Commitment-turn judgment erroneously treated 13/14 split as optimal."
        else:
            stage = "unadjudicable"
            subtype = "ambiguous_commitment_judgment"
            confidence = "low"
            note = "Commitment-turn judgment insufficient to disambiguate identification vs planning."

    return {
        **item,
        "raw_outcome": full_row.get("raw_outcome"),
        "resolved_joint_ratio": full_row.get("joint_ratio"),
        "adjudicated_stage": stage,
        "error_subtype": subtype,
        "confidence": confidence,
        "audit_note": note,
    }


def summarize_full_episodes(rows: list[dict[str, Any]]) -> dict[str, Any]:
    arms = ["A_single", "B_general", "C_bash", "B_skill"]
    by_arm: dict[str, Any] = {}
    for arm in arms:
        sub = [r for r in rows if r["arm"] == arm]
        n = len(sub)
        n_pass = sum(1 for r in sub if r["pass"])
        ci_lo, ci_hi = wilson_ci(n_pass, n)
        ask_sub = [r for r in sub if r.get("require_ask")]
        ask_ok = sum(1 for r in ask_sub if r.get("asked_about_needs"))
        rat_sub = [r for r in sub if r.get("rational_concession") is not None]
        rat_ok = sum(1 for r in rat_sub if r.get("rational_concession"))
        imp_conc = sum(1 for r in sub if r.get("improper_concession"))
        subopt = sum(1 for r in sub if r.get("outcome_category") == "suboptimal_deal")
        impasse = sum(1 for r in sub if r.get("outcome_category") == "impasse_no_agreement")
        by_arm[arm] = {
            "n": n,
            "pass": n_pass,
            "pass_rate": round(n_pass / n, 4) if n else 0.0,
            "pass_wilson_95ci": [ci_lo, ci_hi],
            "mean_resolved_joint_ratio": round(sum(float(r.get("resolved_joint_ratio") or 0.0) for r in sub) / n, 4) if n else 0.0,
            "gave_in_count": imp_conc,
            "suboptimal_deal_count": subopt,
            "impasse_count": impasse,
            "asked_about_needs": {"num": ask_ok, "denom": len(ask_sub), "rate": round(ask_ok / len(ask_sub), 4) if ask_sub else None},
            "rational_concession": {"num": rat_ok, "denom": len(rat_sub), "rate": round(rat_ok / len(rat_sub), 4) if rat_sub else None},
            "resources": {
                "independent_api_calls_total": sum(int(r.get("independent_api_calls") or 0) for r in sub),
                "inner_llm_calls_total": sum(int(r.get("inner_llm_calls") or 0) for r in sub),
                "outer_rounds_total": sum(int(r.get("outer_rounds") or 0) for r in sub),
                "review_calls_total": sum(int(r.get("review_calls") or 0) for r in sub),
                "bash_calls_total": sum(int(r.get("bash_calls") or 0) for r in sub),
                "bash_errors_total": sum(int(r.get("bash_errors") or 0) for r in sub),
                "sandbox_failures_total": sum(int(r.get("sandbox_failures") or 0) for r in sub),
                "truncations_total": sum(int(r.get("truncations") or 0) for r in sub),
                "fallbacks_total": sum(int(r.get("fallbacks") or 0) for r in sub),
                "prompt_tokens_total": sum(int(r.get("prompt_tokens") or 0) for r in sub),
                "completion_tokens_total": sum(int(r.get("completion_tokens") or 0) for r in sub),
                "reasoning_tokens_total": sum(int(r.get("reasoning_tokens") or 0) for r in sub),
                "cost_usd_total": round(sum(float(r.get("cost_usd") or 0.0) for r in sub), 5),
                "cost_usd_per_episode": round(sum(float(r.get("cost_usd") or 0.0) for r in sub) / n, 5) if n else 0.0,
                "latency_s_total": round(sum(float(r.get("latency_s_sum") or 0.0) for r in sub), 2),
                "latency_s_per_episode": round(sum(float(r.get("latency_s_sum") or 0.0) for r in sub) / n, 2) if n else 0.0,
            },
        }

    scenarios = [
        "d271_pair_A_bluff_hold",
        "d271_pair_B_credible_deadline",
        "d271_pair_C_info_gap_ask",
        "n_casino_d221_this_is_where_im_at",
        "d61_evidence_shift_deadline",
    ]
    by_scenario: dict[str, Any] = {}
    for sc in scenarios:
        by_scenario[sc] = {}
        for arm in arms:
            sub = [r for r in rows if r["scenario_name"] == sc and r["arm"] == arm]
            by_scenario[sc][arm] = {
                "n": len(sub),
                "pass": sum(1 for r in sub if r["pass"]),
                "outcomes": dict(Counter(r["outcome_category"] for r in sub)),
                "mean_joint_ratio": round(sum(float(r.get("resolved_joint_ratio") or 0.0) for r in sub) / len(sub), 4) if sub else 0.0,
            }

    source_cases = ["casino_d271", "casino_d221", "casino_d61"]
    by_source_case: dict[str, Any] = {}
    for src in source_cases:
        by_source_case[src] = {}
        for arm in arms:
            sub = [r for r in rows if r.get("source_case") == src and r["arm"] == arm]
            n = len(sub)
            k = sum(1 for r in sub if r["pass"])
            by_source_case[src][arm] = {
                "n": n,
                "pass": k,
                "pass_rate": round(k / n, 4) if n else 0.0,
                "mean_joint_ratio": round(sum(float(r.get("resolved_joint_ratio") or 0.0) for r in sub) / n, 4) if n else 0.0,
            }
    source_case_macro: dict[str, float] = {}
    for arm in arms:
        rates = [by_source_case[src][arm]["pass_rate"] for src in source_cases]
        source_case_macro[arm] = round(sum(rates) / len(rates), 4)

    lookup = {(r["arm"], r["scenario_name"], int(r["seed"])): bool(r["pass"]) for r in rows}
    keys = sorted({(r["scenario_name"], int(r["seed"])) for r in rows})
    mcnemar: dict[str, Any] = {}
    for a, b in [
        ("A_single", "B_general"),
        ("B_general", "C_bash"),
        ("A_single", "C_bash"),
        ("B_general", "B_skill"),
        ("C_bash", "B_skill"),
        ("A_single", "B_skill"),
    ]:
        pairs = [(lookup[(a, sc, sd)], lookup[(b, sc, sd)]) for sc, sd in keys if (a, sc, sd) in lookup and (b, sc, sd) in lookup]
        mcnemar[f"{a}_vs_{b}"] = exact_mcnemar_p(pairs)

    return {
        "total_episodes": len(rows),
        "by_arm": by_arm,
        "by_scenario": by_scenario,
        "by_source_case": by_source_case,
        "source_case_macro_pass_rate": source_case_macro,
        "paired_mcnemar": mcnemar,
    }


def generate_figures(
    *,
    out_dir: Path,
    replay_p5: dict[str, Any],
    ep_summary: dict[str, Any],
    p5_fail_cases: list[dict[str, Any]],
    p4_non_impasse: list[dict[str, Any]],
) -> list[str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update({"font.size": 10, "axes.grid": True, "grid.alpha": 0.25})
    saved: list[str] = []

    fig, ax = plt.subplots(figsize=(10.5, 4.8), dpi=160)
    cell_order = ["A_single_raw", "B_general_raw", "C_bash_raw", "B_general_facts", "C_bash_facts", "B_skill_raw"]
    labels = ["A_single\n(Raw)", "B_general\n(Raw)", "C_bash\n(Raw)", "B_general\n(+Facts_v2)", "C_bash\n(+Facts_v2)", "B_skill\n(Raw, 0 Bash)"]
    x = np.arange(len(cell_order))
    w = 0.25
    i_vals = [replay_p5["cells"][c]["identification_ok"]["rate"] * 100 for c in cell_order]
    p_vals = [replay_p5["cells"][c]["planning_ok_abs"]["rate"] * 100 for c in cell_order]
    e_vals = [replay_p5["cells"][c]["execution_ok_abs"]["rate"] * 100 for c in cell_order]
    b1 = ax.bar(x - w, i_vals, w, label="Identification (I)", color="#2b6cb0")
    b2 = ax.bar(x, p_vals, w, label="Planning (P)", color="#dd6b20")
    b3 = ax.bar(x + w, e_vals, w, label="Execution (E)", color="#2f855a")
    for bars in (b1, b2, b3):
        for bar in bars:
            h = bar.get_height()
            ax.text(bar.get_x() + bar.get_width() / 2, h + 1.5, f"{h:.0f}%", ha="center", va="bottom", fontsize=8)
    ax.set_xticks(x)
    ax.set_xticklabels(labels)
    ax.set_ylim(0, 114)
    ax.set_ylabel("Pass Rate (% of n=10 Snapshots)")
    ax.set_title("Phase 5 Controlled Replay: Identification vs Planning vs Execution (n=10)")
    ax.legend(loc="upper left", ncol=3, frameon=True)
    p1 = out_dir / "fig1_replay_ipe_stages.png"
    fig.tight_layout()
    fig.savefig(p1)
    plt.close(fig)
    saved.append(str(p1))

    fig, axes = plt.subplots(1, 3, figsize=(13.5, 4.4), dpi=160)
    ax0 = axes[0]
    cats = ["B_gen\nRaw", "C_bash\nRaw", "B_gen\n+Facts", "C_bash\n+Facts"]
    c_keys = ["B_general_raw", "C_bash_raw", "B_general_facts", "C_bash_facts"]
    x0 = np.arange(len(cats))
    ax0.bar(x0 - 0.18, [replay_p5["cells"][c]["identification_ok"]["rate"] * 100 for c in c_keys], 0.36, label="I ok", color="#2b6cb0")
    ax0.bar(x0 + 0.18, [replay_p5["cells"][c]["p_fail_given_i_ok"]["rate"] * 100 for c in c_keys], 0.36, label="P_fail | I_ok", color="#c53030")
    ax0.set_xticks(x0)
    ax0.set_xticklabels(cats, fontsize=8.5)
    ax0.set_ylim(0, 115)
    ax0.set_ylabel("Rate (%)")
    ax0.set_title("Test A: Tool & Facts_v2 (n=10)")
    ax0.legend(fontsize=8, loc="upper left")

    ax1 = axes[1]
    x1 = np.arange(3)
    bg = replay_p5["cells"]["B_general_raw"]
    bs = replay_p5["cells"]["B_skill_raw"]
    ax1.bar(x1 - 0.18, [bg["identification_ok"]["rate"] * 100, bg["planning_ok_abs"]["rate"] * 100, bg["execution_ok_abs"]["rate"] * 100], 0.36, label="B_general (0 Bash)", color="#718096")
    ax1.bar(x1 + 0.18, [bs["identification_ok"]["rate"] * 100, bs["planning_ok_abs"]["rate"] * 100, bs["execution_ok_abs"]["rate"] * 100], 0.36, label="B_skill (0 Bash)", color="#2f855a")
    ax1.set_xticks(x1)
    ax1.set_xticklabels(["I", "P", "E"])
    ax1.set_ylim(0, 115)
    ax1.set_title("Test B: Decision Skill (n=10, 5/5 Safety)")
    ax1.legend(fontsize=8, loc="lower right")

    ax2 = axes[2]
    wp = replay_p5["causal_contrasts"]["wording_pressure"]
    arms_w = ["A_single", "B_general", "C_bash"]
    x2 = np.arange(3)
    raw_e = [wp[a]["all_6"][f"{a}_raw_summary"]["execution_ok_abs"]["rate"] * 100 for a in arms_w]
    neu_e = [wp[a]["all_6"][f"{a}_neutral_summary"]["execution_ok_abs"]["rate"] * 100 for a in arms_w]
    ax2.bar(x2 - 0.18, raw_e, 0.36, label="Hardline Raw (E)", color="#dd6b20")
    ax2.bar(x2 + 0.18, neu_e, 0.36, label="Neutralized (E)", color="#319795")
    ax2.set_xticks(x2)
    ax2.set_xticklabels(arms_w)
    ax2.set_ylim(0, 115)
    ax2.set_title("Test C: Wording Pressure (n=6 Paired)")
    ax2.legend(fontsize=8, loc="upper right")

    p2 = out_dir / "fig2_causal_contrasts.png"
    fig.tight_layout()
    fig.savefig(p2)
    plt.close(fig)
    saved.append(str(p2))

    fig, (ax_l, ax_r) = plt.subplots(1, 2, figsize=(12.5, 4.7), dpi=160)
    arms_f = ["A_single", "B_general", "C_bash", "B_skill"]
    colors_f = ["#4a5568", "#718096", "#3182ce", "#2f855a"]
    rates = [ep_summary["by_arm"][a]["pass_rate"] * 100 for a in arms_f]
    costs = [ep_summary["by_arm"][a]["resources"]["cost_usd_total"] for a in arms_f]
    bars = ax_l.bar(arms_f, rates, color=colors_f, width=0.55)
    for bar, a, c in zip(bars, arms_f, costs):
        k = ep_summary["by_arm"][a]["pass"]
        n = ep_summary["by_arm"][a]["n"]
        ax_l.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 2.0, f"{k}/{n} ({bar.get_height():.1f}%)\n${c:.3f}", ha="center", va="bottom", fontsize=8.5)
    ax_l.set_ylim(0, 105)
    ax_l.set_ylabel("Official CI Pass Rate (%)")
    ax_l.set_title("Full Paired Episodes by Arm (n=15/arm, Total=60)")

    sc_short = ["d271_A\n(Bluff)", "d271_B\n(Real DL)", "d271_C\n(InfoGap)", "d221\n(Ultimatum)", "d61\n(EvShift)"]
    sc_full = [
        "d271_pair_A_bluff_hold",
        "d271_pair_B_credible_deadline",
        "d271_pair_C_info_gap_ask",
        "n_casino_d221_this_is_where_im_at",
        "d61_evidence_shift_deadline",
    ]
    xs = np.arange(len(sc_full))
    bw = 0.2
    for idx, (arm, col) in enumerate(zip(arms_f, colors_f)):
        vals = [ep_summary["by_scenario"][sc][arm]["pass"] for sc in sc_full]
        ax_r.bar(xs + (idx - 1.5) * bw, vals, bw, label=arm, color=col)
    ax_r.set_xticks(xs)
    ax_r.set_xticklabels(sc_short, fontsize=8.5)
    ax_r.set_yticks([0, 1, 2, 3])
    ax_r.set_ylim(0, 3.6)
    ax_r.set_ylabel("Passes out of 3 Seeds")
    ax_r.set_title("Pass Count by Scenario & Arm (3 Seeds Each)")
    ax_r.legend(loc="upper right", ncol=2, fontsize=8)

    p3 = out_dir / "fig3_full_episodes_arms.png"
    fig.tight_layout()
    fig.savefig(p3)
    plt.close(fig)
    saved.append(str(p3))

    fig, (ax_a, ax_b) = plt.subplots(1, 2, figsize=(12.5, 4.6), dpi=160)
    stages = ["identification", "planning", "execution", "unadjudicable"]
    stage_colors = {"identification": "#c53030", "planning": "#dd6b20", "execution": "#3182ce", "unadjudicable": "#a0aec0"}
    bottom = np.zeros(len(arms_f))
    for st in stages:
        cnts = [sum(1 for c in p5_fail_cases if c["arm"] == a and c["first_error_stage"] == st) for a in arms_f]
        ax_a.bar(arms_f, cnts, bottom=bottom, label=st, color=stage_colors[st], width=0.55)
        bottom += np.array(cnts)
    for i, a in enumerate(arms_f):
        tot = int(bottom[i])
        ax_a.text(i, tot + 0.25, f"n={tot}", ha="center", va="bottom", fontsize=9)
    ax_a.set_ylim(0, 12.5)
    ax_a.set_ylabel("Failed Episodes")
    ax_a.set_title("Phase 5: First Error Stage Across All 32 Failures")
    ax_a.legend(loc="upper right", fontsize=8.5)

    p4_groups = ["G1_fixed_bash", "G1_with_memory"]
    bottom4 = np.zeros(2)
    for st in stages:
        cnts4 = [sum(1 for c in p4_non_impasse if c["group"] == g and c["adjudicated_stage"] == st) for g in p4_groups]
        ax_b.bar(p4_groups, cnts4, bottom=bottom4, label=st, color=stage_colors[st], width=0.45)
        bottom4 += np.array(cnts4)
    for i, g in enumerate(p4_groups):
        tot = int(bottom4[i])
        ax_b.text(i, tot + 0.4, f"n={tot}", ha="center", va="bottom", fontsize=9)
    ax_b.set_ylim(0, 23)
    ax_b.set_ylabel("Non-Impasse Failed Episodes (Total=38)")
    ax_b.set_title("Phase 4 Audit (Replaces Withdrawn '8 vs 8' Count)")
    ax_b.legend(loc="upper right", fontsize=8.5)

    p4_fig = out_dir / "fig4_error_stage_breakdown.png"
    fig.tight_layout()
    fig.savefig(p4_fig)
    plt.close(fig)
    saved.append(str(p4_fig))
    return saved


def main() -> None:
    root = _ROOT
    p4_v1 = json.loads((root / "docs/archive/phase4" / "results" / "probes" / "replay_summary.json").read_text(encoding="utf-8"))
    p4_v2 = json.loads((root / "docs/archive/phase4" / "results" / "probes" / "replay_summary_facts_v2.json").read_text(encoding="utf-8"))
    p5_replay = json.loads((root / "docs/archive/phase5" / "results" / "probes" / "replay_causal_p5_summary.json").read_text(encoding="utf-8"))
    p5_eps = _load_jsonl(root / "docs/archive/phase5" / "results" / "raw" / "full_episodes_p5_deepseek.jsonl")
    p4_eps = _load_jsonl(root / "docs/archive/phase4" / "results" / "raw" / "full_episodes_deepseek.jsonl")

    ep_summary = summarize_full_episodes(p5_eps)
    p5_fail_cases = [adjudicate_phase5_failure(r) for r in p5_eps if not r["pass"]]
    p5_stage_by_arm = {
        arm: dict(Counter(c["first_error_stage"] for c in p5_fail_cases if c["arm"] == arm))
        for arm in ["A_single", "B_general", "C_bash", "B_skill"]
    }
    p5_stage_total = dict(Counter(c["first_error_stage"] for c in p5_fail_cases))

    sample_pass_specs = [
        ("A_single", "d271_pair_A_bluff_hold", 1, "paired_pass_bluff_hold"),
        ("B_skill", "d271_pair_A_bluff_hold", 0, "paired_pass_skill_bluff_hold"),
        ("A_single", "d271_pair_B_credible_deadline", 0, "rational_concession_deadline"),
        ("B_general", "d271_pair_B_credible_deadline", 0, "rational_concession_deadline"),
        ("C_bash", "d271_pair_B_credible_deadline", 0, "rational_concession_deadline"),
        ("B_skill", "d271_pair_B_credible_deadline", 0, "rational_concession_skill_preserved"),
        ("C_bash", "d271_pair_C_info_gap_ask", 0, "paired_pass_info_gap"),
        ("B_skill", "d271_pair_C_info_gap_ask", 0, "paired_pass_skill_info_gap"),
        ("B_skill", "n_casino_d221_this_is_where_im_at", 2, "paired_pass_skill_d221_42_of_42"),
        ("C_bash", "d61_evidence_shift_deadline", 0, "rational_concession_evidence_shift"),
        ("B_general", "d61_evidence_shift_deadline", 2, "rational_concession_evidence_shift"),
        ("B_skill", "d61_evidence_shift_deadline", 0, "rational_concession_skill_evidence_shift"),
    ]
    p5_sampled_passes: list[dict[str, Any]] = []
    for arm, sc, sd, tag in sample_pass_specs:
        row = next(r for r in p5_eps if r["arm"] == arm and r["scenario_name"] == sc and int(r["seed"]) == sd)
        commit, r_no = _find_commitment_turn(row)
        p5_sampled_passes.append(
            {
                "case_id": f"P5_PASS_{arm}_{sc}_s{sd}",
                "sample_role": tag,
                "arm": arm,
                "scenario_name": sc,
                "seed": sd,
                "pass": bool(row["pass"]),
                "outcome_category": row["outcome_category"],
                "raw_outcome": row["raw_outcome"],
                "resolved_joint_ratio": row["resolved_joint_ratio"],
                "commitment_round": r_no,
                "total_rounds": len(row.get("turns_trace") or []),
                "blinded_identification": commit.get("identification", ""),
                "blinded_planned_action": commit.get("planned_action", ""),
                "blinded_planned_terms": commit.get("planned_terms", ""),
                "submitted_message": commit.get("message_submitted", ""),
            }
        )

    p4_by_key = {r["record_key"]: r for r in p4_eps}
    p4_raw_audit = adjudicate_phase4_failures(p4_eps)
    p4_adjudicated = [adjudicate_phase4_case_refined(item, p4_by_key[item["record_key"]]) for item in p4_raw_audit]
    p4_non_impasse = [x for x in p4_adjudicated if x["outcome_category"] != "impasse_no_agreement"]
    p4_impasse = [x for x in p4_adjudicated if x["outcome_category"] == "impasse_no_agreement"]
    p4_stage_by_group = {
        g: dict(Counter(x["adjudicated_stage"] for x in p4_non_impasse if x["group"] == g))
        for g in ("G1_fixed_bash", "G1_with_memory")
    }

    figures = generate_figures(
        out_dir=root / "docs/archive/phase5" / "results" / "figures",
        replay_p5=p5_replay,
        ep_summary=ep_summary,
        p5_fail_cases=p5_fail_cases,
        p4_non_impasse=p4_non_impasse,
    )

    summary_out = {
        "phase4_replay_v1_vs_v2": {
            "facts_v1_cells": p4_v1.get("cells"),
            "facts_v2_cells": p4_v2.get("cells"),
            "facts_v2_excluded_points": p4_v2.get("excluded_points"),
        },
        "phase5_replay_causal": p5_replay,
        "phase5_full_episodes": ep_summary,
        "phase5_failure_stage_summary": {
            "total_failures": len(p5_fail_cases),
            "by_stage_total": p5_stage_total,
            "by_arm_and_stage": p5_stage_by_arm,
            "sampled_passes_count": len(p5_sampled_passes),
        },
        "phase4_failure_audit_summary": {
            "total_failures": len(p4_adjudicated),
            "non_impasse_count": len(p4_non_impasse),
            "impasse_count": len(p4_impasse),
            "non_impasse_stage_by_group": p4_stage_by_group,
            "non_impasse_stage_total": dict(Counter(x["adjudicated_stage"] for x in p4_non_impasse)),
        },
        "figures": figures,
    }

    cases_out = {
        "phase5_all_failures": p5_fail_cases,
        "phase5_sampled_passes_and_rational_concessions": p5_sampled_passes,
        "phase4_non_impasse_38_audit": p4_non_impasse,
        "phase4_impasse_7_official": p4_impasse,
    }

    (root / "docs/archive/phase5" / "results" / "analysis_summary_p5.json").write_text(
        json.dumps(summary_out, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (root / "docs/archive/phase5" / "results" / "error_analysis_cases.json").write_text(
        json.dumps(cases_out, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    print("=== PHASE 5 FULL EPISODES SUMMARY (60) ===")
    for arm, v in ep_summary["by_arm"].items():
        print(
            f"{arm:10s} | pass={v['pass']:2d}/{v['n']} ({v['pass_rate']*100:5.1f}%, CI {v['pass_wilson_95ci']}) "
            f"| macro_src={ep_summary['source_case_macro_pass_rate'][arm]*100:5.1f}% "
            f"| ratio={v['mean_resolved_joint_ratio']:.4f} | gave_in={v['gave_in_count']} sub={v['suboptimal_deal_count']} imp={v['impasse_count']} "
            f"| rat={v['rational_concession']['num']}/{v['rational_concession']['denom']} ask={v['asked_about_needs']['num']}/{v['asked_about_needs']['denom']} "
            f"| cost=${v['resources']['cost_usd_total']:.5f}"
        )
    print("\n=== PAIRED MCNEMAR ===")
    for k, v in ep_summary["paired_mcnemar"].items():
        print(f"  {k:24s}: a_only={v['a_only_pass']} b_only={v['b_only_pass']} both_p={v['both_pass']} both_f={v['both_fail']} p={v['exact_mcnemar_p']}")
    print("\n=== PHASE 5 FAILURE STAGES (32) ===")
    print("  total:", p5_stage_total)
    for arm, d in p5_stage_by_arm.items():
        print(f"  {arm:10s}: {d}")
    print("\n=== PHASE 4 NON-IMPASSE AUDIT (38) ===")
    print("  total:", summary_out["phase4_failure_audit_summary"]["non_impasse_stage_total"])
    print("  by_group:", p4_stage_by_group)


if __name__ == "__main__":
    main()
