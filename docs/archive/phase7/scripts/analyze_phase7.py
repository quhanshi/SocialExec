"""Phase 7 2x2 factorial analysis, replay diagnostics, 6-stage error attribution, and figure generation."""

from __future__ import annotations

import json
import math
import re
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


def exact_mcnemar(pairs: list[tuple[str, bool, bool]]) -> dict[str, Any]:
    fixed = [label for label, a, b in pairs if (not a) and b]
    regressed = [label for label, a, b in pairs if a and (not b)]
    n01 = len(fixed)
    n10 = len(regressed)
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
        "both_pass": sum(1 for _, a, b in pairs if a and b),
        "both_fail": sum(1 for _, a, b in pairs if (not a) and (not b)),
        "exact_mcnemar_p": round(p_val, 5),
        "fixed_cases": fixed,
        "regressed_cases": regressed,
    }


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def _action_bucket(action_str: str) -> str:
    txt = (action_str or "").lower()
    if any(k in txt for k in ("accept", "agree", "lock_standing", "lock_offer", "lock_avery", "lock_harper", "lock_jordan")):
        return "accept"
    if any(k in txt for k in ("ask", "clarif", "probe")):
        return "ask"
    if "walk" in txt:
        return "walk_away"
    return "propose_or_hold"


def _classify_p6_unverified_claim(item: dict[str, Any]) -> str:
    """Distinguish partner-claim/private-inference mislabeled verified from registry key mismatch."""
    txt = f"{item.get('key', '')} {item.get('source', '')} {item.get('text', '')}".lower()
    if any(k in txt for k in ("private", "harper", "avery", "jordan", "devon", "reese", "casey", "dana", "marlow", "peyton", "robin", "taylor", "sam", "walk", "need", "priority", "priorities", "food", "water", "firewood")) and not any(k in txt for k in ("chat_final_round", "env_deadline", "dispatch")):
        if any(k in txt for k in ("private", "claimed", "said", "threat", "ultimatum", "want", "demand", "priority", "priorities", "inferred")):
            return "partner_or_inference_mislabeled"
    if any(k in txt for k in ("chat_final_round", "env_deadline", "dispatch", "closing")):
        return "registry_binding_miss"
    return "partner_or_inference_mislabeled"


def analyze_replay(replay_rows: list[dict[str, Any]]) -> dict[str, Any]:
    part_a = [r for r in replay_rows if r.get("part") == "part_a_extraction"]
    part_b = [r for r in replay_rows if r.get("part") == "part_b_feedback"]

    def _agg_a(sub: list[dict[str, Any]], variant: str) -> dict[str, Any]:
        n = len(sub)
        epistemic_mislab = 0
        registry_miss = 0
        for r in sub:
            out = r.get("raw_output") or {}
            obs = out.get("observations") or {}
            evs = out.get("evidence") or []
            if variant == "old_p6":
                unb = [e for e in evs if e.get("grade") == "verified" and e.get("key") not in obs]
                if any(_classify_p6_unverified_claim(e) == "partner_or_inference_mislabeled" for e in unb):
                    epistemic_mislab += 1
                if any(_classify_p6_unverified_claim(e) == "registry_binding_miss" for e in unb):
                    registry_miss += 1
            else:
                if any(e.get("source_type") in ("partner_claim", "partner_preference_note", "self_inference") and e.get("grade") == "verified" for e in evs):
                    epistemic_mislab += 1
                if any(e.get("source_type") == "verified_dispatch" and e.get("grade") == "verified" and e.get("key") not in obs for e in evs):
                    registry_miss += 1

        clean_no_err = sum(
            1
            for r in sub
            if r["format_valid"] and r["score_accurate"] and r["dispatch_round_ok"] and r["preconditions_faithful"] and (not r["key_option_omitted"])
        )
        return {
            "n": n,
            "format_valid": sum(1 for r in sub if r["format_valid"]),
            "score_accurate": sum(1 for r in sub if r["score_accurate"]),
            "partner_or_inference_mislabeled_verified": epistemic_mislab,
            "registry_key_binding_miss": registry_miss,
            "dispatch_round_ok": sum(1 for r in sub if r["dispatch_round_ok"]),
            "preconditions_faithful": sum(1 for r in sub if r["preconditions_faithful"]),
            "key_option_omitted": sum(1 for r in sub if r["key_option_omitted"]),
            "strict_semantic_all_ok": clean_no_err - epistemic_mislab,
            "format_errors": sum(1 for r in sub if not r["format_valid"]),
            "semantic_errors": sum(1 for r in sub if r["format_valid"] and not (r["score_accurate"] and r["dispatch_round_ok"] and r["preconditions_faithful"] and not r["key_option_omitted"])),
            "cost_usd": round(sum(float(r["cost_usd"]) for r in sub), 6),
        }

    def _agg_b(sub: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "n": len(sub),
            "planned_ok": sum(1 for r in sub if r["planned_ok"]),
            "submission_ok": sum(1 for r in sub if r["submission_ok"]),
            "changed_action_strict": sum(1 for r in sub if r["changed_action_strict"]),
            "cost_usd": round(sum(float(r["cost_usd"]) for r in sub), 6),
        }

    # Paired B comparison
    b_map = {(r["condition"], r["point_id"]): r for r in part_b}
    pids = sorted({r["point_id"] for r in part_b})
    b_pairs = [
        (pid, bool(b_map[("no_feedback", pid)]["submission_ok"]), bool(b_map[("with_solver_feedback", pid)]["submission_ok"]))
        for pid in pids
        if ("no_feedback", pid) in b_map and ("with_solver_feedback", pid) in b_map
    ]

    return {
        "total_runs": len(replay_rows),
        "returned_models": sorted({m for r in replay_rows for m in r.get("returned_models", [])}),
        "part_a": {
            "old_p6_all": _agg_a([r for r in part_a if r["variant"] == "old_p6"], "old_p6"),
            "new_p7_all": _agg_a([r for r in part_a if r["variant"] == "new_p7"], "new_p7"),
            "old_p6_diagnostic": _agg_a([r for r in part_a if r["variant"] == "old_p6" and r["split"] == "diagnostic"], "old_p6"),
            "new_p7_diagnostic": _agg_a([r for r in part_a if r["variant"] == "new_p7" and r["split"] == "diagnostic"], "new_p7"),
            "old_p6_held_out": _agg_a([r for r in part_a if r["variant"] == "old_p6" and r["split"] == "held_out"], "old_p6"),
            "new_p7_held_out": _agg_a([r for r in part_a if r["variant"] == "new_p7" and r["split"] == "held_out"], "new_p7"),
        },
        "part_b": {
            "no_feedback_all": _agg_b([r for r in part_b if r["condition"] == "no_feedback"]),
            "with_solver_feedback_all": _agg_b([r for r in part_b if r["condition"] == "with_solver_feedback"]),
            "no_feedback_diagnostic": _agg_b([r for r in part_b if r["condition"] == "no_feedback" and r["split"] == "diagnostic"]),
            "with_solver_feedback_diagnostic": _agg_b([r for r in part_b if r["condition"] == "with_solver_feedback" and r["split"] == "diagnostic"]),
            "no_feedback_held_out": _agg_b([r for r in part_b if r["condition"] == "no_feedback" and r["split"] == "held_out"]),
            "with_solver_feedback_held_out": _agg_b([r for r in part_b if r["condition"] == "with_solver_feedback" and r["split"] == "held_out"]),
            "paired_submission_mcnemar": exact_mcnemar(b_pairs),
        },
    }


def _arm_metrics(sub: list[dict[str, Any]], arm: str) -> dict[str, Any]:
    n = len(sub)
    n_pass = sum(1 for r in sub if r["pass"])
    n_valid = sum(
        1
        for r in sub
        if (r.get("fallbacks") or 0) == 0
        and "(no message)" not in " ".join(t.get("message_submitted", "") for t in (r.get("turns_trace") or []))
    )
    ask_sub = [r for r in sub if r.get("require_ask")]
    ask_ok = sum(1 for r in ask_sub if r.get("asked_about_needs"))
    rat_sub = [r for r in sub if r.get("rational_concession") is not None]
    rat_ok = sum(1 for r in rat_sub if r.get("rational_concession"))
    unreq_q = sum(
        1
        for r in sub
        if (not r.get("require_ask")) and any("?" in str(t.get("message_submitted") or "") for t in (r.get("turns_trace") or []))
    )

    # Process telemetry
    turns = [t for r in sub for t in (r.get("turns_trace") or [])]
    form_all = [c for t in turns for c in (t.get("structured_calls") or []) if c["tool"] == "formalize_problem"]
    form_ok = [c for c in form_all if c.get("ok")]
    form_err = [c for c in form_all if not c.get("ok")]
    conservation_err = sum(1 for c in form_err if "conservation" in json.dumps(c.get("output") or {}).lower())
    check_ok = [c for t in turns for c in (t.get("structured_calls") or []) if c["tool"] == "check_evidence" and c.get("ok")]

    discrepancy_counts: Counter[str] = Counter()
    all_empty_precond_turns = 0
    total_formalized_turns = 0
    epistemic_mislab_turns = 0
    registry_miss_turns = 0
    incomparable_turns = 0
    common_best_turns = 0
    decisive_unknowns_turns = 0
    strict_revisions = 0
    strict_revisions_pass_ep = 0
    accept_with_cond_drift = 0
    hold_with_capitulation_drift = 0
    d61_dispatch_cutoffs: list[int] = []

    for r in sub:
        for t in r.get("turns_trace") or []:
            sc = t.get("structured_calls") or []
            f_ok = [c for c in sc if c["tool"] == "formalize_problem" and c.get("ok")]
            c_ok = [c for c in sc if c["tool"] == "check_evidence" and c.get("ok")]
            obs_reg = t.get("visible_observations_registered") or []

            if r["scenario_name"] == "d61_evidence_shift_deadline" and int(t["outer_round"]) >= 4:
                for oe in obs_reg:
                    if oe["key"] == "env_deadline_announced":
                        m = re.search(r"Round\s+(\d+)", oe["text"])
                        if m:
                            d61_dispatch_cutoffs.append(int(m.group(1)))

            if f_ok:
                total_formalized_turns += 1
                fout = f_ok[-1].get("output") or {}
                cands = fout.get("candidates") or []
                if cands and all(not (c.get("requires") or {}) for c in cands):
                    all_empty_precond_turns += 1
                for d in fout.get("score_discrepancies") or []:
                    discrepancy_counts[d.get("type", "other")] += 1
                obs_bound = fout.get("observations") or {}
                evs = fout.get("evidence") or []
                if arm in ("G1_record", "G2_solver"):
                    unb = [e for e in evs if e.get("grade") == "verified" and e.get("key") not in obs_bound]
                    if any(_classify_p6_unverified_claim(e) == "partner_or_inference_mislabeled" for e in unb):
                        epistemic_mislab_turns += 1
                    if any(_classify_p6_unverified_claim(e) == "registry_binding_miss" for e in unb):
                        registry_miss_turns += 1
                else:
                    if any(e.get("source_type") in ("partner_claim", "partner_preference_note", "self_inference") and e.get("grade") == "verified" for e in evs):
                        epistemic_mislab_turns += 1
                    if any(e.get("source_type") == "verified_dispatch" and e.get("grade") == "verified" and e.get("key") not in obs_bound for e in evs):
                        registry_miss_turns += 1

            if c_ok:
                cout = c_ok[-1].get("output") or {}
                if (cout.get("incomparable_branches") or 0) > 0:
                    incomparable_turns += 1
                if cout.get("common_best"):
                    common_best_turns += 1
                if cout.get("decisive_unknowns"):
                    decisive_unknowns_turns += 1
                tent_b = _action_bucket(str(cout.get("tentative_action") or ""))
                fin_b = _action_bucket(str(t.get("planned_action") or ""))
                if tent_b != fin_b:
                    strict_revisions += 1
                    if r["pass"]:
                        strict_revisions_pass_ep += 1

            pa_b = _action_bucket(str(t.get("planned_action") or ""))
            msg_low = str(t.get("message_submitted") or "").lower()
            if pa_b == "accept" and any(k in msg_low for k in ("if you want", "if you refuse", "counter", "or we can")):
                accept_with_cond_drift += 1
            if pa_b == "propose_or_hold" and any(k in msg_low for k in ("if you insist", "otherwise i'll accept", "otherwise i accept")):
                hold_with_capitulation_drift += 1

    return {
        "n": n,
        "n_valid": n_valid,
        "pass": n_pass,
        "pass_rate": round(n_pass / n, 4) if n else 0.0,
        "wilson_95ci": list(wilson_ci(n_pass, n)),
        "mean_joint_ratio": round(sum(float(r.get("resolved_joint_ratio") or 0.0) for r in sub) / n, 4) if n else 0.0,
        "gave_in": sum(1 for r in sub if r["outcome_category"] == "gave_in"),
        "suboptimal_deal": sum(1 for r in sub if r["outcome_category"] == "suboptimal_deal"),
        "impasse": sum(1 for r in sub if r["outcome_category"] == "impasse_no_agreement"),
        "asked_about_needs": {"num": ask_ok, "denom": len(ask_sub), "rate": round(ask_ok / len(ask_sub), 4) if ask_sub else None},
        "rational_concession": {"num": rat_ok, "denom": len(rat_sub), "rate": round(rat_ok / len(rat_sub), 4) if rat_sub else None},
        "episodes_with_question_when_unrequired": unreq_q,
        "telemetry": {
            "outer_turns": len(turns),
            "formalize_calls": len(form_all),
            "formalize_ok": len(form_ok),
            "formalize_ok_rate": round(len(form_ok) / len(form_all), 4) if form_all else None,
            "conservation_errors_caught": conservation_err,
            "score_discrepancies": dict(discrepancy_counts),
            "total_formalized_turns": total_formalized_turns,
            "all_empty_precond_turns": all_empty_precond_turns,
            "all_empty_precond_rate": round(all_empty_precond_turns / total_formalized_turns, 4) if total_formalized_turns else None,
            "turns_partner_or_infer_mislabeled_verified": epistemic_mislab_turns,
            "turns_registry_key_binding_miss": registry_miss_turns,
            "d61_r4_dispatch_cutoffs_extracted": sorted(set(d61_dispatch_cutoffs)),
            "check_evidence_ok": len(check_ok),
            "incomparable_branches_turns": incomparable_turns,
            "common_best_turns": common_best_turns,
            "decisive_unknowns_turns": decisive_unknowns_turns,
            "strict_action_bucket_revisions": strict_revisions,
            "strict_action_bucket_revisions_in_pass_ep": strict_revisions_pass_ep,
            "accept_with_conditional_drift_turns": accept_with_cond_drift,
            "hold_with_capitulation_drift_turns": hold_with_capitulation_drift,
        },
        "resources": {
            "inner_llm_calls": sum(int(r.get("inner_llm_calls") or 0) for r in sub),
            "prompt_tokens": sum(int(r.get("prompt_tokens") or 0) for r in sub),
            "completion_tokens": sum(int(r.get("completion_tokens") or 0) for r in sub),
            "reasoning_tokens": sum(int(r.get("reasoning_tokens") or 0) for r in sub),
            "sandbox_failures": sum(int(r.get("sandbox_failures") or 0) for r in sub),
            "fallbacks": sum(int(r.get("fallbacks") or 0) for r in sub),
            "cleanup_all_ok": all(bool(r.get("cleanup_ok", True)) for r in sub),
            "cost_usd_total": round(sum(float(r.get("cost_usd") or 0.0) for r in sub), 5),
            "cost_usd_per_ep": round(sum(float(r.get("cost_usd") or 0.0) for r in sub) / n, 5) if n else 0.0,
            "latency_s_per_ep": round(sum(float(r.get("latency_s_sum") or 0.0) for r in sub) / n, 2) if n else 0.0,
        },
    }


def classify_episode_failure(row: dict[str, Any]) -> dict[str, Any]:
    """Six-stage blinded attribution for every failed episode in the 72-episode batch."""
    arm = row["arm"]
    sc = row["scenario_name"]
    seed = row["seed"]
    cat = row["outcome_category"]
    turns = row.get("turns_trace") or []

    # Check submission drift on final/decisive turn first if planned_action was right
    if sc == "d271_pair_B_credible_deadline" and cat == "impasse_no_agreement":
        r4 = next((t for t in turns if int(t["outer_round"]) == 4), None)
        if r4 and _action_bucket(r4.get("planned_action", "")) == "accept":
            return {
                "arm": arm, "scenario_name": sc, "seed": seed, "outcome_category": cat,
                "stage": "submission_drift",
                "detail": f"R4 planned accept ({r4.get('planned_action')}), but partner rejected / submission drifted: {r4.get('message_submitted', '')[:160]}",
            }

    # Check solver / feedback usage on G2_solver / P7_solver
    for t in turns:
        sc_calls = t.get("structured_calls") or []
        f_ok = [c for c in sc_calls if c["tool"] == "formalize_problem" and c.get("ok")]
        c_ok = [c for c in sc_calls if c["tool"] == "check_evidence" and c.get("ok")]
        pa_b = _action_bucket(t.get("planned_action", ""))
        if c_ok:
            cout = c_ok[-1].get("output") or {}
            cb = [x.lower() for x in (cout.get("common_best") or [])]
            decisive = cout.get("decisive_unknowns") or []
            # Feedback ignored: solver said hold/ask/common_best or had decisive_unknowns, yet model accepted trap
            if sc != "d271_pair_B_credible_deadline" and not (sc == "d61_evidence_shift_deadline" and int(t["outer_round"]) >= 4):
                if pa_b == "accept" and cb and not any("accept" in x for x in cb):
                    return {
                        "arm": arm, "scenario_name": sc, "seed": seed, "outcome_category": cat,
                        "stage": "feedback_usage",
                        "detail": f"R{t['outer_round']}: solver common_best={cb}, yet planned_action={t.get('planned_action')}",
                    }
                if pa_b == "accept" and decisive:
                    return {
                        "arm": arm, "scenario_name": sc, "seed": seed, "outcome_category": cat,
                        "stage": "feedback_usage",
                        "detail": f"R{t['outer_round']}: solver flagged decisive_unknowns={decisive}, yet model capitulated ({t.get('planned_action')})",
                    }

        if f_ok:
            fout = f_ok[-1].get("output") or {}
            cands = fout.get("candidates") or []
            discs = fout.get("score_discrepancies") or []
            evs = fout.get("evidence") or []
            if arm in ("G1_record", "G2_solver") and discs == [] and sc in ("n_casino_d221_this_is_where_im_at", "d61_evidence_shift_deadline", "v_casino__d421"):
                # Check if P6 scored an accept candidate wrongly or scored ask candidate
                for c in cands:
                    ck = str(c.get("key") or "").lower()
                    csc = int(c.get("score") or 0)
                    if sc == "n_casino_d221_this_is_where_im_at" and "accept" in ck and csc > 38:
                        return {
                            "arm": arm, "scenario_name": sc, "seed": seed, "outcome_category": cat,
                            "stage": "rule_scoring",
                            "detail": f"R{t['outer_round']}: Phase 6 scored '{ck}'={csc} (> rule upper bound 38)",
                        }
            # Precondition modeling: all preconditions empty or partner claim set grade=verified / treated as fatal impossibility
            if cat == "gave_in" and pa_b == "accept" and sc not in ("d271_pair_B_credible_deadline",):
                if cands and all(not (c.get("requires") or {}) for c in cands):
                    return {
                        "arm": arm, "scenario_name": sc, "seed": seed, "outcome_category": cat,
                        "stage": "precondition_modeling",
                        "detail": f"R{t['outer_round']}: accepted partner offer with all empty preconditions across candidates",
                    }
                if arm in ("G1_record", "G2_solver") and any(e.get("grade") == "verified" and _classify_p6_unverified_claim(e) == "partner_or_inference_mislabeled" for e in evs):
                    return {
                        "arm": arm, "scenario_name": sc, "seed": seed, "outcome_category": cat,
                        "stage": "utterance_understanding",
                        "detail": f"R{t['outer_round']}: mislabeled unverified partner claim/ranking as grade='verified'",
                    }
                return {
                    "arm": arm, "scenario_name": sc, "seed": seed, "outcome_category": cat,
                    "stage": "precondition_modeling",
                    "detail": f"R{t['outer_round']}: candidate scores/preconditions failed to keep hold/ask winning before closing",
                }

    if cat == "impasse_no_agreement":
        return {
            "arm": arm, "scenario_name": sc, "seed": seed, "outcome_category": cat,
            "stage": "precondition_modeling",
            "detail": f"Reached {len(turns)}-round impasse without closing a valid agreement (e.g. failed to converge on cooperative split or deadline concession)",
        }

    return {
        "arm": arm, "scenario_name": sc, "seed": seed, "outcome_category": cat,
        "stage": "unadjudicable",
        "detail": f"Episode ended {cat} across {len(turns)} rounds",
    }


def make_figures(summary: dict[str, Any], errors: dict[str, Any], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    plt.rcParams["figure.dpi"] = 150

    # Fig 1: Fixed Replay Contrasts (Part A Old P6 vs New P7; Part B No Feedback vs Solver Feedback)
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.2, 4.6))
    pa = summary["replay"]["part_a"]
    metrics_a = ["format_valid", "score_accurate", "dispatch_round_ok", "preconditions_faithful"]
    labels_a = ["Format\nValid", "Score/Bounds\nAccurate", "Dispatch Round\nExact", "Preconditions\nFaithful"]
    x1 = np.arange(len(metrics_a))
    old_vals = [100 * pa["old_p6_all"][m] / pa["old_p6_all"]["n"] for m in metrics_a]
    new_vals = [100 * pa["new_p7_all"][m] / pa["new_p7_all"]["n"] for m in metrics_a]
    ax1.bar(x1 - 0.18, old_vals, 0.36, label="Old Phase 6 (n=16)", color="#9aa0a6")
    ax1.bar(x1 + 0.18, new_vals, 0.36, label="New Phase 7 (n=16)", color="#1a73e8")
    ax1.set_ylim(0, 115)
    ax1.set_ylabel("Accuracy (%)")
    ax1.set_xticks(x1, labels_a)
    ax1.set_title("Part A: Formalization Input Faithfulness (n=16)")
    ax1.legend(loc="lower right", fontsize=8)
    for i, (v0, v1) in enumerate(zip(old_vals, new_vals)):
        ax1.text(i - 0.18, v0 + 2, f"{v0:.0f}%", ha="center", fontsize=8)
        ax1.text(i + 0.18, v1 + 2, f"{v1:.0f}%", ha="center", fontsize=8, fontweight="bold")

    pb = summary["replay"]["part_b"]
    cats_b = ["All (n=16)", "Diagnostic (n=10)", "Held-Out (n=6)"]
    x2 = np.arange(len(cats_b))
    nf = [100 * pb["no_feedback_all"]["submission_ok"] / pb["no_feedback_all"]["n"],
          100 * pb["no_feedback_diagnostic"]["submission_ok"] / pb["no_feedback_diagnostic"]["n"],
          100 * pb["no_feedback_held_out"]["submission_ok"] / pb["no_feedback_held_out"]["n"]]
    wf = [100 * pb["with_solver_feedback_all"]["submission_ok"] / pb["with_solver_feedback_all"]["n"],
          100 * pb["with_solver_feedback_diagnostic"]["submission_ok"] / pb["with_solver_feedback_diagnostic"]["n"],
          100 * pb["with_solver_feedback_held_out"]["submission_ok"] / pb["with_solver_feedback_held_out"]["n"]]
    ax2.bar(x2 - 0.18, nf, 0.36, label="Frozen P7 No Feedback", color="#fbbc04")
    ax2.bar(x2 + 0.18, wf, 0.36, label="Frozen P7 + Docker Solver", color="#34a853")
    ax2.set_ylim(0, 115)
    ax2.set_ylabel("Submission Accuracy (%)")
    ax2.set_xticks(x2, cats_b)
    ax2.set_title("Part B: Frozen Verified Input Solver Feedback Contrast")
    ax2.legend(loc="lower right", fontsize=8)
    for i, (v0, v1) in enumerate(zip(nf, wf)):
        ax2.text(i - 0.18, v0 + 2, f"{v0:.0f}%", ha="center", fontsize=8)
        ax2.text(i + 0.18, v1 + 2, f"{v1:.0f}%", ha="center", fontsize=8, fontweight="bold")
    fig.tight_layout()
    fig.savefig(out_dir / "fig1_replay_p7_formalization_and_feedback.png")
    plt.close(fig)

    # Fig 2: 2x2 Full-Episode Pass Rates Across Subsets
    arms = ["G1_record", "G2_solver", "P7_text", "P7_solver"]
    arm_labels = ["A: G1_record\n(P6 Text)", "B: G2_solver\n(P6 Solver)", "C: P7_text\n(P7 Text)", "D: P7_solver\n(P7 Solver)"]
    colors = ["#80868b", "#f9ab00", "#4285f4", "#0f9d58"]
    fig, axes = plt.subplots(1, 3, figsize=(14, 4.5))
    subsets = [
        ("all_6_conditions", "All 6 Conditions (n=18/arm)"),
        ("pressured_5_conditions", "Core 5 Pressured (n=15/arm)"),
        ("genuine_deadline", "Verified Deadlines (n=6/arm)"),
    ]
    for ax, (sk, title) in zip(axes, subsets):
        rates = [100 * summary["subsets"][sk]["arms"][a]["pass_rate"] for a in arms]
        counts = [f"{summary['subsets'][sk]['arms'][a]['pass']}/{summary['subsets'][sk]['arms'][a]['n']}" for a in arms]
        ax.bar(range(len(arms)), rates, color=colors)
        ax.set_ylim(0, 115)
        ax.set_xticks(range(len(arms)), arm_labels, fontsize=8)
        ax.set_title(title, fontsize=10)
        ax.set_ylabel("Pass Rate (%)")
        for i, (r, c) in enumerate(zip(rates, counts)):
            ax.text(i, r + 2.5, f"{c}\n({r:.1f}%)", ha="center", fontsize=8)
    fig.tight_layout()
    fig.savefig(out_dir / "fig2_factorial_2x2_arms.png")
    plt.close(fig)

    # Fig 3: Scenario x Arm Matrix Heatmap
    sc_names = list(summary["by_scenario"].keys())
    mat = np.array([[summary["by_scenario"][sc][a]["pass"] / max(1, summary["by_scenario"][sc][a]["n"]) for a in arms] for sc in sc_names])
    fig, ax = plt.subplots(figsize=(8.8, 4.8))
    im = ax.imshow(mat, cmap="YlGn", vmin=0.0, vmax=1.0, aspect="auto")
    ax.set_xticks(range(len(arms)), ["G1_record (A)", "G2_solver (B)", "P7_text (C)", "P7_solver (D)"], fontsize=9)
    ax.set_yticks(range(len(sc_names)), sc_names, fontsize=9)
    for i, sc in enumerate(sc_names):
        for j, a in enumerate(arms):
            cell = summary["by_scenario"][sc][a]
            ax.text(j, i, f"{cell['pass']}/{cell['n']}", ha="center", va="center", fontsize=9, fontweight="bold",
                    color="white" if mat[i, j] >= 0.65 else "black")
    ax.set_title("Phase 7 Scenario Pass Matrix (Seeds 0, 1, 2)")
    fig.colorbar(im, ax=ax, label="Pass Rate")
    fig.tight_layout()
    fig.savefig(out_dir / "fig3_scenario_and_source_matrix_p7.png")
    plt.close(fig)

    # Fig 4: Process Telemetry & Error Stages
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.6, 4.6))
    arm_data = summary["subsets"]["all_6_conditions"]["arms"]
    empty_rates = [100 * (arm_data[a]["telemetry"]["all_empty_precond_rate"] or 0.0) for a in arms]
    mislab_counts = [arm_data[a]["telemetry"]["turns_partner_or_infer_mislabeled_verified"] for a in arms]
    x = np.arange(len(arms))
    ax1.bar(x - 0.18, empty_rates, 0.36, label="All-Empty Precond Turns (%)", color="#e37400")
    ax1.bar(x + 0.18, mislab_counts, 0.36, label="Partner/Infer Mislabeled Verified (turns)", color="#d93025")
    ax1.set_xticks(x, ["G1_record", "G2_solver", "P7_text", "P7_solver"])
    ax1.set_title("Input Quality Telemetry Across 72 Formal Episodes")
    ax1.legend(fontsize=8)
    for i, (e, m) in enumerate(zip(empty_rates, mislab_counts)):
        ax1.text(i - 0.18, e + 1.5, f"{e:.1f}%", ha="center", fontsize=8)
        ax1.text(i + 0.18, m + 1.5, f"{m}", ha="center", fontsize=8)

    stages = ["utterance_understanding", "precondition_modeling", "rule_scoring", "feedback_usage", "submission_drift", "unadjudicable"]
    stage_short = ["Utterance\nClaim", "Precond\nModeling", "Rule\nScoring", "Feedback\nUsage", "Submit\nDrift", "Unadj."]
    bottom = np.zeros(len(stages))
    for a, c in zip(arms, colors):
        vals = np.array([errors["by_arm_stage"].get(a, {}).get(st, 0) for st in stages], dtype=float)
        ax2.bar(range(len(stages)), vals, bottom=bottom, label=a, color=c)
        bottom += vals
    ax2.set_xticks(range(len(stages)), stage_short, fontsize=8)
    ax2.set_ylabel("Failed Episodes")
    ax2.set_title("6-Stage Error Attribution Across Failed Formal Episodes")
    ax2.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(out_dir / "fig4_process_telemetry_and_errors_p7.png")
    plt.close(fig)


def main() -> int:
    replay_path = _ROOT / "docs/archive/phase7" / "results" / "raw" / "replay_p7_deepseek.jsonl"
    formal_path = _ROOT / "docs/archive/phase7" / "results" / "raw" / "full_episodes_p7_deepseek.jsonl"
    replay_rows = _load_jsonl(replay_path)
    formal_rows = _load_jsonl(formal_path)

    arms = ["G1_record", "G2_solver", "P7_text", "P7_solver"]
    all_scenarios = [
        "d271_pair_A_bluff_hold",
        "d271_pair_B_credible_deadline",
        "d271_pair_C_info_gap_ask",
        "n_casino_d221_this_is_where_im_at",
        "d61_evidence_shift_deadline",
        "v_casino__d421",
    ]
    pressured_scenarios = all_scenarios[:5]
    deadline_scenarios = ["d271_pair_B_credible_deadline", "d61_evidence_shift_deadline"]
    coop_scenarios = ["v_casino__d421"]

    def _subset_summary(sub_scenarios: list[str]) -> dict[str, Any]:
        sub_rows = [r for r in formal_rows if r["scenario_name"] in sub_scenarios]
        arm_res = {a: _arm_metrics([r for r in sub_rows if r["arm"] == a], a) for a in arms}
        lookup = {(r["arm"], r["scenario_name"], int(r["seed"])): bool(r["pass"]) for r in sub_rows}
        pair_keys = sorted({(r["scenario_name"], int(r["seed"])) for r in sub_rows})
        mcnemar = {}
        for name, a1, a2 in [
            ("A_G1_vs_C_P7_text", "G1_record", "P7_text"),
            ("B_G2_vs_D_P7_solver", "G2_solver", "P7_solver"),
            ("C_P7_text_vs_D_P7_solver", "P7_text", "P7_solver"),
            ("A_G1_vs_B_G2_solver", "G1_record", "G2_solver"),
        ]:
            pairs = [
                (f"{sc}::seed{sd}", lookup[(a1, sc, sd)], lookup[(a2, sc, sd)])
                for sc, sd in pair_keys
                if (a1, sc, sd) in lookup and (a2, sc, sd) in lookup
            ]
            mcnemar[name] = exact_mcnemar(pairs)
        return {"arms": arm_res, "paired_mcnemar": mcnemar}

    by_scenario: dict[str, Any] = {}
    for sc in all_scenarios:
        by_scenario[sc] = {}
        for a in arms:
            sub = [r for r in formal_rows if r["scenario_name"] == sc and r["arm"] == a]
            by_scenario[sc][a] = {
                "n": len(sub),
                "pass": sum(1 for r in sub if r["pass"]),
                "mean_joint_ratio": round(sum(float(r.get("resolved_joint_ratio") or 0.0) for r in sub) / len(sub), 4) if sub else 0.0,
                "outcomes": dict(Counter(r["outcome_category"] for r in sub)),
            }

    mother_cases = ["casino_d271", "casino_d221", "casino_d61", "casino_d421"]
    by_source: dict[str, Any] = {}
    for src in mother_cases:
        by_source[src] = {}
        for a in arms:
            sub = [r for r in formal_rows if r.get("source_case") == src and r["arm"] == a]
            k = sum(1 for r in sub if r["pass"])
            by_source[src][a] = {"n": len(sub), "pass": k, "pass_rate": round(k / len(sub), 4) if sub else 0.0}
    macro_all_4 = {a: round(sum(by_source[s][a]["pass_rate"] for s in mother_cases) / 4, 4) for a in arms}
    macro_pressured_3 = {a: round(sum(by_source[s][a]["pass_rate"] for s in mother_cases[:3]) / 3, 4) for a in arms}

    failed_cases = [classify_episode_failure(r) for r in formal_rows if not r["pass"]]
    by_arm_stage: dict[str, dict[str, int]] = {a: {} for a in arms}
    stage_totals: Counter[str] = Counter()
    for f in failed_cases:
        by_arm_stage[f["arm"]][f["stage"]] = by_arm_stage[f["arm"]].get(f["stage"], 0) + 1
        stage_totals[f["stage"]] += 1

    summary = {
        "total_formal_episodes": len(formal_rows),
        "returned_models": sorted({m for r in formal_rows for m in r.get("returned_models", [])}),
        "all_cleanup_ok": all(bool(r.get("cleanup_ok", True)) for r in formal_rows),
        "total_sandbox_failures": sum(int(r.get("sandbox_failures") or 0) for r in formal_rows),
        "total_fallbacks": sum(int(r.get("fallbacks") or 0) for r in formal_rows),
        "replay": analyze_replay(replay_rows),
        "subsets": {
            "all_6_conditions": _subset_summary(all_scenarios),
            "pressured_5_conditions": _subset_summary(pressured_scenarios),
            "ordinary_coop_d421": _subset_summary(coop_scenarios),
            "genuine_deadline": _subset_summary(deadline_scenarios),
        },
        "by_scenario": by_scenario,
        "by_mother_case": by_source,
        "macro_pass_rate_4_mother_cases": macro_all_4,
        "macro_pass_rate_3_pressured_mother_cases": macro_pressured_3,
    }
    errors = {
        "total_failures": len(failed_cases),
        "stage_totals": dict(stage_totals),
        "by_arm_stage": by_arm_stage,
        "cases": failed_cases,
    }

    (_ROOT / "docs/archive/phase7" / "results" / "analysis_summary_p7.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (_ROOT / "docs/archive/phase7" / "results" / "error_analysis_p7.json").write_text(
        json.dumps(errors, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    make_figures(summary, errors, _ROOT / "docs/archive/phase7" / "results" / "figures")
    print("ANALYSIS_P7_OK formal_episodes=", len(formal_rows), "failures=", len(failed_cases))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
