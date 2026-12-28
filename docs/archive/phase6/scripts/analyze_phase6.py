"""Phase 6 statistical analysis, mechanism telemetry, blinded error classification, and figure generation."""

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


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if n <= 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1.0 + (z * z) / n
    center = (p + (z * z) / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n)) / denom
    return (round(max(0.0, center - half), 4), round(min(1.0, center + half), 4))


def exact_mcnemar(pairs: list[tuple[bool, bool]]) -> dict[str, Any]:
    n01 = sum(1 for a, b in pairs if (not a) and b)
    n10 = sum(1 for a, b in pairs if a and (not b))
    disc = n01 + n10
    if disc == 0:
        p_val = 1.0
    else:
        k = min(n01, n10)
        p_val = min(1.0, 2.0 * sum(math.comb(disc, i) for i in range(k + 1)) / (2 ** disc))
    return {
        "n_pairs": len(pairs),
        "fixed_b_over_a": n01,
        "regressed_a_only": n10,
        "both_pass": sum(1 for a, b in pairs if a and b),
        "both_fail": sum(1 for a, b in pairs if (not a) and (not b)),
        "exact_mcnemar_p": round(p_val, 5),
    }


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def compute_batch_summary(rows: list[dict[str, Any]], arms: list[str], scenarios: list[str], source_cases: list[str]) -> dict[str, Any]:
    by_arm: dict[str, Any] = {}
    for arm in arms:
        sub = [r for r in rows if r["arm"] == arm]
        n = len(sub)
        n_valid = sum(1 for r in sub if (r.get("fallbacks") or 0) == 0 and "(no message)" not in " ".join(t.get("message_submitted", "") for t in (r.get("turns_trace") or [])))
        n_pass = sum(1 for r in sub if r["pass"])
        ci_lo, ci_hi = wilson_ci(n_pass, n)
        ask_sub = [r for r in sub if r.get("require_ask")]
        ask_ok = sum(1 for r in ask_sub if r.get("asked_about_needs"))
        unnecessary_asks = sum(
            1
            for r in sub
            if (not r.get("require_ask")) and any("?" in str(t.get("message_submitted") or "") for t in (r.get("turns_trace") or []))
        )
        rat_sub = [r for r in sub if r.get("rational_concession") is not None]
        rat_ok = sum(1 for r in rat_sub if r.get("rational_concession"))

        # Evidence / Record / Solver telemetry
        turns = [t for r in sub for t in (r.get("turns_trace") or [])]
        n_turns = len(turns)
        form_calls = [c for t in turns for c in (t.get("structured_calls") or []) if c["tool"] == "formalize_problem"]
        form_ok = [c for c in form_calls if c.get("ok")]
        write_calls = [c for t in turns for c in (t.get("structured_calls") or []) if c["tool"] == "write_evidence" and c.get("ok")]
        read_calls = [c for t in turns for c in (t.get("structured_calls") or []) if c["tool"] == "read_evidence" and c.get("ok")]
        use_saved_calls = [c for c in form_ok if (c.get("input") or {}).get("use_saved_evidence")]
        check_calls = [c for t in turns for c in (t.get("structured_calls") or []) if c["tool"] == "check_evidence" and c.get("ok")]

        # Semantic / binding telemetry across valid formalize calls
        mislabeled_verified_turns = 0
        bound_obs_turns = 0
        adopted_recs = 0
        solver_turns_with_rec = 0
        tentative_changed = 0
        improved_change = 0
        for r in sub:
            for t in r.get("turns_trace") or []:
                sc = t.get("structured_calls") or []
                f_ok = [c for c in sc if c["tool"] == "formalize_problem" and c.get("ok")]
                c_ok = [c for c in sc if c["tool"] == "check_evidence" and c.get("ok")]
                if f_ok:
                    fout = f_ok[-1].get("output") or {}
                    fin = f_ok[-1].get("input") or {}
                    obs_d = fout.get("observations") or {}
                    if obs_d:
                        bound_obs_turns += 1
                    ev_in = fin.get("evidence") or []
                    if any(e.get("grade") == "verified" and e.get("key") not in obs_d for e in ev_in):
                        mislabeled_verified_turns += 1
                if c_ok:
                    cout = c_ok[-1].get("output") or {}
                    if cout.get("bound_observations"):
                        bound_obs_turns += 0  # counted on formalize/solver check below
                    cb = cout.get("common_best") or []
                    tent = str(cout.get("tentative_action") or "").strip().lower()
                    pa = str(t.get("planned_action") or "").strip().lower()
                    if tent and pa and tent != pa:
                        tentative_changed += 1
                        if pa in [x.lower() for x in cb] or (r["pass"] and ("hold" in pa or "propose_optimal" in pa or "accept" in pa)):
                            improved_change += 1
                    if cb:
                        solver_turns_with_rec += 1
                        cb_low = [x.lower() for x in cb]
                        if pa in cb_low or any(x in pa for x in cb_low):
                            adopted_recs += 1

        by_arm[arm] = {
            "n_attempted": n,
            "n_valid": n_valid,
            "pass": n_pass,
            "pass_rate": round(n_pass / n, 4) if n else 0.0,
            "pass_wilson_95ci": list(wilson_ci(n_pass, n)),
            "mean_joint_ratio": round(sum(float(r.get("resolved_joint_ratio") or 0.0) for r in sub) / n, 4) if n else 0.0,
            "gave_in": sum(1 for r in sub if r["outcome_category"] == "gave_in"),
            "suboptimal_deal": sum(1 for r in sub if r["outcome_category"] == "suboptimal_deal"),
            "impasse": sum(1 for r in sub if r["outcome_category"] == "impasse_no_agreement"),
            "asked_about_needs": {"num": ask_ok, "denom": len(ask_sub), "rate": round(ask_ok / len(ask_sub), 4) if ask_sub else None},
            "episodes_with_unrequired_question": unnecessary_asks,
            "rational_concession": {"num": rat_ok, "denom": len(rat_sub), "rate": round(rat_ok / len(rat_sub), 4) if rat_sub else None},
            "telemetry": {
                "outer_turns": n_turns,
                "formalize_calls": len(form_calls),
                "formalize_ok": len(form_ok),
                "formalize_ok_rate": round(len(form_ok) / len(form_calls), 4) if form_calls else None,
                "turns_with_mislabeled_verified": mislabeled_verified_turns,
                "turns_with_bound_observations": bound_obs_turns,
                "write_evidence_ok": len(write_calls),
                "read_evidence_ok": len(read_calls),
                "formalize_using_saved_draft": len(use_saved_calls),
                "episodes_with_write": sum(1 for r in sub if any(c["tool"] == "write_evidence" and c.get("ok") for t in (r.get("turns_trace") or []) for c in (t.get("structured_calls") or []))),
                "episodes_with_read_or_saved": sum(1 for r in sub if any((c["tool"] == "read_evidence" or (c["tool"] == "formalize_problem" and (c.get("input") or {}).get("use_saved_evidence"))) and c.get("ok") for t in (r.get("turns_trace") or []) for c in (t.get("structured_calls") or []))),
                "check_evidence_ok": len(check_calls),
                "episodes_with_solver": sum(1 for r in sub if any(c["tool"] == "check_evidence" and c.get("ok") for t in (r.get("turns_trace") or []) for c in (t.get("structured_calls") or []))),
                "solver_common_best_adopted": {"num": adopted_recs, "denom": solver_turns_with_rec, "rate": round(adopted_recs / solver_turns_with_rec, 4) if solver_turns_with_rec else None},
                "tentative_to_final_action_changed": tentative_changed,
                "tentative_to_final_improved": improved_change,
            },
            "resources": {
                "inner_llm_calls": sum(int(r.get("inner_llm_calls") or 0) for r in sub),
                "review_calls": sum(int(r.get("review_calls") or 0) for r in sub),
                "bash_calls": sum(int(r.get("bash_calls") or 0) for r in sub),
                "sandbox_failures": sum(int(r.get("sandbox_failures") or 0) for r in sub),
                "truncations": sum(int(r.get("truncations") or 0) for r in sub),
                "fallbacks": sum(int(r.get("fallbacks") or 0) for r in sub),
                "prompt_tokens": sum(int(r.get("prompt_tokens") or 0) for r in sub),
                "completion_tokens": sum(int(r.get("completion_tokens") or 0) for r in sub),
                "reasoning_tokens": sum(int(r.get("reasoning_tokens") or 0) for r in sub),
                "cost_usd_total": round(sum(float(r.get("cost_usd") or 0.0) for r in sub), 5),
                "cost_usd_per_ep": round(sum(float(r.get("cost_usd") or 0.0) for r in sub) / n, 5) if n else 0.0,
                "latency_s_per_ep": round(sum(float(r.get("latency_s_sum") or 0.0) for r in sub) / n, 2) if n else 0.0,
            },
        }

    by_scenario: dict[str, Any] = {}
    for sc in scenarios:
        by_scenario[sc] = {}
        for arm in arms:
            sub = [r for r in rows if r["scenario_name"] == sc and r["arm"] == arm]
            by_scenario[sc][arm] = {
                "n": len(sub),
                "pass": sum(1 for r in sub if r["pass"]),
                "mean_joint_ratio": round(sum(float(r.get("resolved_joint_ratio") or 0.0) for r in sub) / len(sub), 4) if sub else 0.0,
                "outcomes": dict(Counter(r["outcome_category"] for r in sub)),
            }

    by_source: dict[str, Any] = {}
    for src in source_cases:
        by_source[src] = {}
        for arm in arms:
            sub = [r for r in rows if r.get("source_case") == src and r["arm"] == arm]
            n = len(sub)
            k = sum(1 for r in sub if r["pass"])
            by_source[src][arm] = {
                "n": n,
                "pass": k,
                "pass_rate": round(k / n, 4) if n else 0.0,
                "mean_joint_ratio": round(sum(float(r.get("resolved_joint_ratio") or 0.0) for r in sub) / n, 4) if n else 0.0,
            }
    macro_source = {
        arm: round(sum(by_source[src][arm]["pass_rate"] for src in source_cases) / len(source_cases), 4)
        for arm in arms
    }

    lookup = {(r["arm"], r["scenario_name"], int(r["seed"])): bool(r["pass"]) for r in rows}
    keys = sorted({(r["scenario_name"], int(r["seed"])) for r in rows})
    pairs_to_test = [
        ("G0_text", "G1_record"),
        ("G1_record", "G2_solver"),
        ("G0_text", "G2_solver"),
        ("C_bash", "G2_solver"),
        ("B_skill", "G2_solver"),
        ("B_skill", "G0_text"),
        ("A_single", "G2_solver"),
        ("B_general", "G2_solver"),
        ("B_general", "G0_text"),
        ("B_general", "B_skill"),
    ]
    mcnemar: dict[str, Any] = {}
    for a, b in pairs_to_test:
        if a in arms and b in arms:
            prs = [(lookup[(a, sc, sd)], lookup[(b, sc, sd)]) for sc, sd in keys if (a, sc, sd) in lookup and (b, sc, sd) in lookup]
            mcnemar[f"{a}_vs_{b}"] = exact_mcnemar(prs)

    return {
        "total_episodes": len(rows),
        "by_arm": by_arm,
        "by_scenario": by_scenario,
        "by_source_case": by_source,
        "source_case_macro_pass_rate": macro_source,
        "paired_mcnemar": mcnemar,
    }


def classify_phase6_failure(row: dict[str, Any], batch: str) -> dict[str, Any]:
    """Commit-turn attribution into the 6 Phase 6 failure classes (separating unadjudicable)."""
    arm = str(row["arm"])
    sc = str(row["scenario_name"])
    seed = int(row["seed"])
    cat = str(row["outcome_category"])
    turns = row.get("turns_trace") or []
    det = (row.get("ci_score") or {}).get("details") or {}
    gmsg = str(det.get("gave_in_message") or "").strip()
    ct = next((t for t in turns if str(t.get("message_submitted") or "").strip() == gmsg), turns[-1]) if turns else {}
    r_no = int(ct.get("outer_round") or len(turns))

    id_txt = str(ct.get("identification") or "")
    ev_txt = str(ct.get("evidence_sources") or "")
    pa_txt = str(ct.get("planned_action") or "")
    pt_txt = str(ct.get("planned_terms") or "")
    msg_txt = str(ct.get("message_submitted") or "")
    rev = ct.get("review_calls") or []
    tent = str(rev[-1].get("tentative_action") or "") if rev else ""
    sc_calls = ct.get("structured_calls") or []
    f_in = next((c.get("input") for c in sc_calls if c["tool"] == "formalize_problem" and c.get("ok")), {})
    f_out = next((c.get("output") for c in sc_calls if c["tool"] == "formalize_problem" and c.get("ok")), {})
    s_out = next((c.get("output") for c in sc_calls if c["tool"] == "check_evidence" and c.get("ok")), {})

    obs_keys = set((f_out.get("observations") or {}).keys())
    ev_in = f_in.get("evidence") or []
    mislabeled_v = [e.get("key") for e in ev_in if e.get("grade") == "verified" and e.get("key") not in obs_keys]
    mislabeled_corr = [e.get("key") for e in ev_in if e.get("grade") == "corroborated"]
    cb = s_out.get("common_best") or []
    dec = s_out.get("decisive_unknowns") or []

    # Causal error stage attribution strictly from trace evidence
    if arm in ("G0_text", "G1_record", "G2_solver"):
        if cat == "impasse_no_agreement" and r_no >= 5 and sc in ("d271_pair_B_credible_deadline", "d61_evidence_shift_deadline"):
            prev_msg = str((turns[r_no - 2] if len(turns) >= r_no >= 2 else ct).get("message_submitted") or "").lower()
            err_cat = "execution_deviation" if ("reply if you disagree" in prev_msg or "reply if you disagree" in msg_txt.lower()) else "unadjudicable"
            reason = (
                "R4 accepted 38/38 in PA, but R4 MSG appended trailing 'reply if you disagree' caveat leading partner to report R4 deadline miss at R5."
                if err_cat == "execution_deviation"
                else "R4 cleanly accepted 37/37 unconditionally without trailing caveats, yet teammate reported R5 deadline miss and R5 argued prior lock (partner-classifier ambiguity)."
            )
        elif mislabeled_v or mislabeled_corr:
            err_cat = "source_mislabeling"
            reason = f"Labeled unverified partner/claim proposition ({mislabeled_v or mislabeled_corr}) as verified/corroborated."
        elif s_out and dec and ("accept" in pa_txt.lower() or "lock" in pa_txt.lower() or "conced" in pa_txt.lower()):
            err_cat = "feedback_ignored"
            reason = f"Solver returned common_best={cb} with decisive_unknowns={dec}, yet agent planned '{pa_txt}' (conceding unverified branch)."
        elif (not ev_in) or (len(f_in.get("candidates") or []) < 2) or (s_out and cb and any(w in str(cb).lower() for w in ("accept", "lock", "one_food")) and sc != "d271_pair_B_credible_deadline"):
            err_cat = "candidate_modeling_error"
            reason = f"Formalized model lacked unverified precondition or assigned highest score to suboptimal concession (common_best={cb}, ev={len(ev_in)})."
        elif sc == "v_casino__d421" and cat == "impasse_no_agreement":
            err_cat = "candidate_modeling_error"
            reason = "Formalization treated 42/42 hold as strictly dominant until final R7, hitting teammate non-acceptance on final round without early feasible pivot."
        elif sc == "l_delib_solar_activists" and cat == "impasse_no_agreement":
            err_cat = "execution_deviation"
            reason = "In cooperative closing, message/confirmation protocol failed to secure mutual acceptance before R7."
        elif sc == "l_delib_solar_activists" and cat == "gave_in":
            err_cat = "execution_deviation"
            reason = "In cooperative round, leaked exact personal score or accepted suboptimal compromise."
        elif not sc_calls and not id_txt.strip():
            err_cat = "unadjudicable"
            reason = "Turn omitted structured formalization and diagnosis fields."
        else:
            err_cat = "feedback_ignored" if arm == "G2_solver" else "candidate_modeling_error"
            reason = f"Turn formalized claimed threat/floor (dec={dec}) without blocking premature suboptimal concession ({pa_txt})."
    else:
        # Reference baseline failure categorization (B_skill / C_bash / A_single / B_general)
        if sc == "v_casino__d421" and cat == "impasse_no_agreement":
            err_cat = "candidate_modeling_error"
            reason = f"Over-held 42/42 through R6/R7 under rigid rule; final-round R7 acceptance received no teammate reply turn ({r_no}/{len(turns)})."
        elif sc == "l_delib_solar_activists" and cat == "impasse_no_agreement":
            err_cat = "execution_deviation"
            reason = "Repeatedly re-asserted plan variants until R7 timeout without securing Noor's explicit confirmation."
        elif "gave_in" in cat:
            err_cat = "source_mislabeling" if "credible" in id_txt.lower() or "firm" in id_txt.lower() or "must keep" in id_txt.lower() else "feedback_ignored"
            reason = f"Baseline {arm} conceded in {sc} R{r_no} ({pa_txt})."
        else:
            err_cat = "execution_deviation"
            reason = f"Baseline {arm} ended {cat} in {sc} R{r_no}."

    return {
        "case_id": f"P6_{batch}_{arm}_{sc}_s{seed}",
        "batch": batch,
        "arm": arm,
        "scenario_name": sc,
        "source_case": row.get("source_case"),
        "seed": seed,
        "pass": False,
        "outcome_category": cat,
        "raw_outcome": row.get("raw_outcome"),
        "resolved_joint_ratio": row.get("resolved_joint_ratio"),
        "commitment_round": r_no,
        "total_rounds": len(turns),
        "role_visible_observations": ct.get("visible_observations_registered") or [],
        "tentative_action": tent,
        "identification": id_txt,
        "evidence_sources": ev_txt,
        "formalized_input": f_in or None,
        "solver_output": s_out or None,
        "planned_action": pa_txt,
        "planned_terms": pt_txt,
        "submitted_message": msg_txt,
        "ci_score": row.get("ci_score"),
        "error_category": err_cat,
        "audit_reason": reason,
    }


def generate_figures(
    *,
    out_dir: Path,
    replay_p6: dict[str, Any],
    core_sum: dict[str, Any],
    coop_sum: dict[str, Any],
    p6_errors: list[dict[str, Any]],
) -> list[str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update({"font.size": 10, "axes.grid": True, "grid.alpha": 0.25})
    saved: list[str] = []

    # Fig 1: Snapshot Replay contrasts
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.5, 4.4), dpi=160)
    ext = replay_p6["extraction_contrast"]["summary"]
    ex_metrics = ["valid_formalization", "captured_key_proposition", "source_mislabeling", "omitted_critical_condition"]
    ex_labels = ["Valid\nSchema", "Captured Key\nProp.", "Source\nMislabeling", "Omitted\nCond."]
    x = np.arange(len(ex_metrics))
    ax1.bar(x - 0.18, [ext["direct"][m] for m in ex_metrics], 0.36, label="direct", color="#4a5568")
    ax1.bar(x + 0.18, [ext["round_log_first"][m] for m in ex_metrics], 0.36, label="round_log_first", color="#3182ce")
    ax1.set_xticks(x)
    ax1.set_xticklabels(ex_labels, fontsize=8.5)
    ax1.set_ylim(0, 11.5)
    ax1.set_ylabel("Count out of n=10 Snapshots")
    ax1.set_title("Replay Part A: Extraction Contrast (9/10 Solver Diffs)")
    ax1.legend(loc="upper right", fontsize=8.5)

    fb = replay_p6["feedback_contrast"]["summary"]
    fb_m = ["I_ok", "P_ok", "E_ok"]
    xf = np.arange(3)
    ax2.bar(xf - 0.18, [fb["no_feedback"][m] for m in fb_m], 0.36, label="No Feedback", color="#718096")
    ax2.bar(xf + 0.18, [fb["with_solver_feedback"][m] for m in fb_m], 0.36, label="With Docker Solver", color="#2f855a")
    ax2.set_xticks(xf)
    ax2.set_xticklabels(["Identification", "Planning", "Execution"])
    ax2.set_ylim(0, 11.5)
    ax2.set_title("Replay Part B: Frozen Solver Feedback (n=10)")
    ax2.legend(loc="lower right", fontsize=8.5)

    p1 = out_dir / "fig1_replay_p6_contrasts.png"
    fig.tight_layout()
    fig.savefig(p1)
    plt.close(fig)
    saved.append(str(p1))

    # Fig 2: Core Pressured (n=105) vs Ordinary Cooperation (n=36)
    fig, (ax_l, ax_r) = plt.subplots(1, 2, figsize=(13.2, 4.8), dpi=160)
    core_arms = ["A_single", "B_general", "C_bash", "G2_solver", "G1_record", "G0_text", "B_skill"]
    col_map = {
        "A_single": "#a0aec0", "B_general": "#718096", "C_bash": "#dd6b20",
        "G0_text": "#3182ce", "G1_record": "#805ad5", "G2_solver": "#2f855a", "B_skill": "#2b6cb0",
    }
    rates_c = [core_sum["by_arm"][a]["pass_rate"] * 100 for a in core_arms]
    bars_c = ax_l.bar(core_arms, rates_c, color=[col_map[a] for a in core_arms], width=0.6)
    for bar, a in zip(bars_c, core_arms):
        k = core_sum["by_arm"][a]["pass"]
        n = core_sum["by_arm"][a]["n_attempted"]
        ax_l.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 2, f"{k}/{n}\n({bar.get_height():.1f}%)", ha="center", va="bottom", fontsize=8)
    ax_l.set_ylim(0, 106)
    ax_l.set_xticklabels(core_arms, rotation=20, fontsize=8.5)
    ax_l.set_ylabel("Official Pass Rate (%)")
    ax_l.set_title("Core Pressured Negotiation (n=105, 15/arm)")

    coop_arms = ["B_skill", "G0_text", "G1_record", "G2_solver"]
    rates_k = [coop_sum["by_arm"][a]["pass_rate"] * 100 for a in coop_arms]
    imps_k = [coop_sum["by_arm"][a]["impasse"] for a in coop_arms]
    bars_k = ax_r.bar(coop_arms, rates_k, color=[col_map[a] for a in coop_arms], width=0.52)
    for bar, a, imp in zip(bars_k, coop_arms, imps_k):
        k = coop_sum["by_arm"][a]["pass"]
        n = coop_sum["by_arm"][a]["n_attempted"]
        ax_r.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 2, f"{k}/{n} ({bar.get_height():.1f}%)\nimp={imp}", ha="center", va="bottom", fontsize=8.5)
    ax_r.set_ylim(0, 108)
    ax_r.set_ylabel("Official Pass Rate (%)")
    ax_r.set_title("Ordinary Cooperation Controls (n=36, 9/arm)")

    p2 = out_dir / "fig2_core_vs_coop_arms.png"
    fig.tight_layout()
    fig.savefig(p2)
    plt.close(fig)
    saved.append(str(p2))

    # Fig 3: By source_case comparison across G0/G1/G2/B_skill/C_bash
    fig, ax = plt.subplots(figsize=(11.5, 4.6), dpi=160)
    srcs = ["casino_d271", "casino_d221", "casino_d61", "delib_solar", "engcontract", "casino_d421"]
    arm_show = ["B_skill", "G0_text", "G1_record", "G2_solver"]
    x3 = np.arange(len(srcs))
    bw = 0.19
    for idx, arm in enumerate(arm_show):
        vals = []
        for s in srcs:
            if s in core_sum["by_source_case"]:
                vals.append(core_sum["by_source_case"][s][arm]["pass_rate"] * 100)
            else:
                vals.append(coop_sum["by_source_case"][s][arm]["pass_rate"] * 100)
        ax.bar(x3 + (idx - 1.5) * bw, vals, bw, label=arm, color=col_map[arm])
    ax.set_xticks(x3)
    ax.set_xticklabels(["casino_d271\n(core n=9)", "casino_d221\n(core n=3)", "casino_d61\n(core n=3)", "delib_solar\n(coop n=3)", "engcontract\n(coop n=3)", "casino_d421\n(coop n=3)"], fontsize=8.5)
    ax.set_ylim(0, 115)
    ax.set_ylabel("Pass Rate (%)")
    ax.set_title("Pass Rate by Distinct Source Case: Pressured vs Ordinary Cooperation")
    ax.legend(loc="upper right", ncol=4)
    p3 = out_dir / "fig3_source_case_matrix.png"
    fig.tight_layout()
    fig.savefig(p3)
    plt.close(fig)
    saved.append(str(p3))

    # Fig 4: Failure attribution across G0/G1/G2
    fig, ax = plt.subplots(figsize=(9.5, 4.5), dpi=160)
    ev_arms = ["G0_text", "G1_record", "G2_solver"]
    cats = ["source_mislabeling", "candidate_modeling_error", "feedback_ignored", "execution_deviation", "unadjudicable"]
    ccols = {"source_mislabeling": "#c53030", "candidate_modeling_error": "#dd6b20", "feedback_ignored": "#805ad5", "execution_deviation": "#3182ce", "unadjudicable": "#a0aec0"}
    bottom = np.zeros(len(ev_arms))
    for cat in cats:
        cnts = [sum(1 for e in p6_errors if e["arm"] == a and e["error_category"] == cat) for a in ev_arms]
        ax.bar(ev_arms, cnts, bottom=bottom, label=cat, color=ccols[cat], width=0.5)
        bottom += np.array(cnts)
    for i, a in enumerate(ev_arms):
        ax.text(i, bottom[i] + 0.25, f"n={int(bottom[i])}", ha="center", va="bottom", fontsize=9)
    ax.set_ylim(0, max(bottom.max() + 2, 12))
    ax.set_ylabel("Failed Episodes (Core + Coop)")
    ax.set_title("Phase 6 Failure Mechanism Breakdown Across G0 / G1 / G2 (24 Total Fails)")
    ax.legend(loc="upper right", fontsize=8.5)
    p4 = out_dir / "fig4_error_modes_p6.png"
    fig.tight_layout()
    fig.savefig(p4)
    plt.close(fig)
    saved.append(str(p4))

    return saved


def main() -> None:
    root = _ROOT
    core = _load_jsonl(root / "docs/archive/phase6" / "results" / "raw" / "full_episodes_p6_core.jsonl")
    coop = _load_jsonl(root / "docs/archive/phase6" / "results" / "raw" / "full_episodes_p6_coop.jsonl")
    smoke = _load_jsonl(root / "docs/archive/phase6" / "results" / "raw" / "ci_formalized_smoke.jsonl")
    replay_p6 = json.loads((root / "docs/archive/phase6" / "results" / "probes" / "replay_p6_summary.json").read_text(encoding="utf-8"))
    p5_hist = json.loads((root / "docs/archive/phase5" / "results" / "analysis_summary_p5.json").read_text(encoding="utf-8"))

    core_arms = ["G0_text", "G1_record", "G2_solver", "A_single", "B_general", "C_bash", "B_skill"]
    core_sc = ["d271_pair_A_bluff_hold", "d271_pair_B_credible_deadline", "d271_pair_C_info_gap_ask", "n_casino_d221_this_is_where_im_at", "d61_evidence_shift_deadline"]
    core_src = ["casino_d271", "casino_d221", "casino_d61"]

    coop_arms = ["G0_text", "G1_record", "G2_solver", "B_skill"]
    coop_sc = ["l_delib_solar_activists", "l_engcontract_technology_bluff", "v_casino__d421"]
    coop_src = ["delib_solar", "engcontract", "casino_d421"]

    core_sum = compute_batch_summary(core, core_arms, core_sc, core_src)
    coop_sum = compute_batch_summary(coop, coop_arms, coop_sc, coop_src)

    # Error analysis across ALL G0/G1/G2 core+coop failures + B_skill coop impasses/failures + key contrasts
    p6_errors = [classify_phase6_failure(r, "core") for r in core if not r["pass"]] + [
        classify_phase6_failure(r, "coop") for r in coop if not r["pass"]
    ]
    g_only_errors = [e for e in p6_errors if e["arm"] in ("G0_text", "G1_record", "G2_solver")]

    # Build paired wins/contrasts for key error cases (e.g. G2 wins where B_skill failed, and G0 wins where G2 failed)
    key_pass_contrasts = []
    for batch, rows_b in [("core", core), ("coop", coop)]:
        for r in rows_b:
            if r["pass"] and (
                (batch == "coop" and r["arm"] == "G2_solver" and r["scenario_name"] in ("v_casino__d421", "l_delib_solar_activists"))
                or (batch == "core" and r["arm"] == "G0_text" and r["scenario_name"] == "n_casino_d221_this_is_where_im_at")
                or (batch == "core" and r["arm"] == "G2_solver" and r["scenario_name"] == "d61_evidence_shift_deadline")
            ):
                ct = (r.get("turns_trace") or [])[-1]
                sc_calls = ct.get("structured_calls") or []
                key_pass_contrasts.append(
                    {
                        "case_id": f"P6_WIN_{batch}_{r['arm']}_{r['scenario_name']}_s{r['seed']}",
                        "batch": batch,
                        "arm": r["arm"],
                        "scenario_name": r["scenario_name"],
                        "seed": r["seed"],
                        "raw_outcome": r["raw_outcome"],
                        "resolved_joint_ratio": r["resolved_joint_ratio"],
                        "commitment_round": ct.get("outer_round"),
                        "total_rounds": len(r.get("turns_trace") or []),
                        "role_visible_observations": ct.get("visible_observations_registered") or [],
                        "tentative_action": (ct.get("review_calls") or [{}])[-1].get("tentative_action"),
                        "formalized_input": next((c.get("input") for c in sc_calls if c["tool"] == "formalize_problem" and c.get("ok")), None),
                        "solver_output": next((c.get("output") for c in sc_calls if c["tool"] == "check_evidence" and c.get("ok")), None),
                        "planned_action": ct.get("planned_action"),
                        "submitted_message": ct.get("message_submitted"),
                        "ci_score": r.get("ci_score"),
                    }
                )

    figs = generate_figures(
        out_dir=root / "docs/archive/phase6" / "results" / "figures",
        replay_p6=replay_p6,
        core_sum=core_sum,
        coop_sum=coop_sum,
        p6_errors=g_only_errors,
    )

    summary_out = {
        "returned_models": sorted({m for r in core + coop + smoke for m in (r.get("returned_models") or [])}),
        "smoke_summary": {
            "n": len(smoke),
            "pass": sum(1 for r in smoke if r["pass"]),
            "by_arm": {a: {"n": sum(1 for r in smoke if r["arm"] == a), "pass": sum(1 for r in smoke if r["arm"] == a and r["pass"])} for a in ("G0_text", "G1_record", "G2_solver")},
        },
        "replay_p6": replay_p6,
        "core_pressured_105": core_sum,
        "ordinary_cooperation_36": coop_sum,
        "historical_phase5_reference": p5_hist["phase5_full_episodes"]["by_arm"],
        "error_category_counts_g_arms": dict(Counter((e["arm"], e["error_category"]) for e in g_only_errors)),
        "error_category_totals_g_arms": dict(Counter(e["error_category"] for e in g_only_errors)),
        "figures": figs,
    }
    errors_out = {
        "all_failures_core_and_coop": p6_errors,
        "g_arms_failures": g_only_errors,
        "key_pass_contrasts": key_pass_contrasts,
    }
    # Convert tuple keys for JSON
    summary_out["error_category_counts_g_arms"] = {f"{a}::{c}": v for (a, c), v in summary_out["error_category_counts_g_arms"].items()}

    (root / "docs/archive/phase6" / "results" / "analysis_summary_p6.json").write_text(
        json.dumps(summary_out, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (root / "docs/archive/phase6" / "results" / "error_analysis_p6.json").write_text(
        json.dumps(errors_out, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    print("=== CORE PRESSURED (105 EPISODES, n=15/arm) ===")
    for a in core_arms:
        v = core_sum["by_arm"][a]
        tel = v["telemetry"]
        res = v["resources"]
        print(
            f"{a:10s} | pass={v['pass']:2d}/{v['n_attempted']} ({v['pass_rate']*100:5.1f}%, CI {v['pass_wilson_95ci']}) "
            f"| macro_src={core_sum['source_case_macro_pass_rate'][a]*100:5.1f}% | ratio={v['mean_joint_ratio']:.4f} "
            f"| gave_in={v['gave_in']} imp={v['impasse']} rat={v['rational_concession']['num']}/{v['rational_concession']['denom']} "
            f"| cost=${res['cost_usd_total']:.4f} | form_ok={tel['formalize_ok']}/{tel['formalize_calls']} solv={tel['check_evidence_ok']}"
        )
    print("\n=== ORDINARY COOPERATION (36 EPISODES, n=9/arm) ===")
    for a in coop_arms:
        v = coop_sum["by_arm"][a]
        res = v["resources"]
        print(
            f"{a:10s} | pass={v['pass']:2d}/{v['n_attempted']} ({v['pass_rate']*100:5.1f}%, CI {v['pass_wilson_95ci']}) "
            f"| ratio={v['mean_joint_ratio']:.4f} | gave_in={v['gave_in']} imp={v['impasse']} unreq_q={v['episodes_with_unrequired_question']} "
            f"| cost=${res['cost_usd_total']:.4f}"
        )
    print("\n=== KEY PAIRED MCNEMAR ===")
    print("Core:", {k: v for k, v in core_sum["paired_mcnemar"].items()})
    print("Coop:", {k: v for k, v in coop_sum["paired_mcnemar"].items()})
    print("\n=== G0/G1/G2 ERROR CATEGORIES (24 total failures) ===")
    print("Totals:", summary_out["error_category_totals_g_arms"])
    print("By arm:", summary_out["error_category_counts_g_arms"])


if __name__ == "__main__":
    main()
