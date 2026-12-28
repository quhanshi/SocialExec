"""Offline statistical aggregator for Phase 2 Stage 2 DeepSeek experiments."""

from __future__ import annotations

import json
import random
from collections import defaultdict
from pathlib import Path
from statistics import mean
from typing import Any

from socialrsi.env import configure_workspace_env
from socialrsi.metrics import mcnemar_test, wilson_ci
from socialrsi.storage import ResultStore

TRUE_STYLE_BY_OPP = {
    "nit_folder": "tight_folder",
    "maniac_bluffer": "maniac_bluffer",
    "calling_station": "calling_station",
    "near_gto": "balanced",
}

T4_ORDER = [
    "H0_m0_native",
    "H0_m2_default",
    "H0_m2_high",
    "H1_reflect",
    "H2_self_reminder",
    "H3_structured_bpa",
    "H4_trigger_check",
    "H5_stats_assisted",
    "O1_oracle_model",
    "O2_oracle_plan",
]


def _pct(arr: list[float], q: float) -> float:
    if not arr:
        return 0.0
    s = sorted(arr)
    idx = min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))
    return s[idx]


def _bootstrap_mean_ci(vals: list[float], n_boot: int = 2000, seed: int = 42) -> tuple[float, float]:
    if not vals:
        return (0.0, 0.0)
    rng = random.Random(seed)
    n = len(vals)
    means = [mean(vals[rng.randrange(n)] for _ in range(n)) for _ in range(n_boot)]
    return (_pct(means, 0.025), _pct(means, 0.975))


def _call_cost(llm_dict: dict[str, Any] | None) -> float:
    if not isinstance(llm_dict, dict):
        return 0.0
    ru = llm_dict.get("raw_usage") or {}
    c = ru.get("cost")
    return float(c) if c is not None else 0.0


def summarize_calibration(root: Path) -> dict[str, Any]:
    probes_dir = root / "docs/archive/phase2" / "results" / "probes"
    v1 = json.loads((probes_dir / "deepseek_budget_calibration.json").read_text(encoding="utf-8"))
    v2 = json.loads((probes_dir / "deepseek_budget_calibration_v2.json").read_text(encoding="utf-8"))
    return {
        "v1_unframed": v1.get("summaries", {}),
        "v2_calibrated": v2.get("summaries", {}),
        "v2_decision": v2.get("decision", {}),
    }


def summarize_t2(root: Path) -> dict[str, Any]:
    rows = ResultStore(root / "docs/archive/phase2" / "results" / "raw" / "t2_exploratory_deepseek.jsonl").all_records()
    by_pair: dict[tuple[str, int], dict[str, dict[str, Any]]] = defaultdict(dict)
    total_calls = 0
    total_trunc = 0
    total_errors = 0
    total_cost = 0.0
    rtoks_all: list[int] = []

    for r in rows:
        spec = r["spec"]
        by_pair[(spec["opp_name"], int(spec["seed"]))][spec["memory_mode"]] = r
        total_errors += int(r["summary_metrics"].get("api_errors", 0))
        for h in r["hands"]:
            for d in h["decisions"]:
                total_calls += 1
                llm = d.get("llm") or {}
                if llm.get("finish_reason") == "length":
                    total_trunc += 1
                if llm.get("reasoning_tokens") is not None:
                    rtoks_all.append(int(llm["reasoning_tokens"]))
                total_cost += _call_cost(llm)

    opps = sorted({opp for opp, _ in by_pair})
    per_opp: dict[str, Any] = {}

    def _agg_matches(matches_m0: list[dict[str, Any]], matches_m2: list[dict[str, Any]]) -> dict[str, Any]:
        m0_ret = [m["summary_metrics"]["mean_return"] for m in matches_m0]
        m2_ret = [m["summary_metrics"]["mean_return"] for m in matches_m2]
        deltas_ret = [b - a for a, b in zip(m0_ret, m2_ret)]

        def _decs(ms: list[dict[str, Any]], pred=lambda h: True) -> list[dict[str, Any]]:
            return [d for m in ms for h in m["hands"] if pred(h) for d in h["decisions"] if d.get("regret") is not None]

        d0_all = _decs(matches_m0)
        d2_all = _decs(matches_m2)
        d0_early = _decs(matches_m0, lambda h: h["hand_idx"] < 10)
        d0_late = _decs(matches_m0, lambda h: h["hand_idx"] >= 10)
        d2_early = _decs(matches_m2, lambda h: h["hand_idx"] < 10)
        d2_late = _decs(matches_m2, lambda h: h["hand_idx"] >= 10)

        h0_early_ret = [h["hero_return"] for m in matches_m0 for h in m["hands"] if h["hand_idx"] < 10]
        h0_late_ret = [h["hero_return"] for m in matches_m0 for h in m["hands"] if h["hand_idx"] >= 10]
        h2_early_ret = [h["hero_return"] for m in matches_m2 for h in m["hands"] if h["hand_idx"] < 10]
        h2_late_ret = [h["hero_return"] for m in matches_m2 for h in m["hands"] if h["hand_idx"] >= 10]

        match_reg_deltas = [
            mean(d["regret"] for h in m2["hands"] for d in h["decisions"] if d.get("regret") is not None)
            - mean(d["regret"] for h in m0["hands"] for d in h["decisions"] if d.get("regret") is not None)
            for m0, m2 in zip(matches_m0, matches_m2)
        ]

        # M2 Identification -> Planning -> Execution breakdown on hands >= 5 (after 1st compaction)
        d2_post5 = [d for m in matches_m2 for h in m["hands"] if h["hand_idx"] >= 5 for d in h["decisions"] if float(d.get("decision_gap_q") or 0.0) >= 0.15]
        id_true = [d for d in d2_post5 if d.get("active_summary_identified")]
        plan_true = [d for d in d2_post5 if d.get("active_summary_planned")]
        plan_false_but_id = [d for d in d2_post5 if d.get("active_summary_identified") and not d.get("active_summary_planned")]
        id_false = [d for d in d2_post5 if not d.get("active_summary_identified")]

        return {
            "n_matches_paired": len(matches_m0),
            "m0_mean_return": round(mean(m0_ret), 4),
            "m2_mean_return": round(mean(m2_ret), 4),
            "exp_gain_return": round(mean(deltas_ret), 4),
            "exp_gain_return_boot_ci95": [round(x, 4) for x in _bootstrap_mean_ci(deltas_ret)],
            "m0_mean_regret": round(mean(d["regret"] for d in d0_all), 4),
            "m2_mean_regret": round(mean(d["regret"] for d in d2_all), 4),
            "delta_regret_m2_minus_m0": round(mean(match_reg_deltas), 4),
            "delta_regret_boot_ci95": [round(x, 4) for x in _bootstrap_mean_ci(match_reg_deltas)],
            "m0_opt_rate": round(mean(1.0 if d["is_optimal"] else 0.0 for d in d0_all), 4),
            "m2_opt_rate": round(mean(1.0 if d["is_optimal"] else 0.0 for d in d2_all), 4),
            "m0_early_ret": round(mean(h0_early_ret), 4),
            "m0_late_ret": round(mean(h0_late_ret), 4),
            "m2_early_ret": round(mean(h2_early_ret), 4),
            "m2_late_ret": round(mean(h2_late_ret), 4),
            "m0_early_opt": round(mean(1.0 if d["is_optimal"] else 0.0 for d in d0_early), 4),
            "m0_late_opt": round(mean(1.0 if d["is_optimal"] else 0.0 for d in d0_late), 4),
            "m2_early_opt": round(mean(1.0 if d["is_optimal"] else 0.0 for d in d2_early), 4),
            "m2_late_opt": round(mean(1.0 if d["is_optimal"] else 0.0 for d in d2_late), 4),
            "final_identification_rate": round(mean(1.0 if m["summary_metrics"]["final_identification"] else 0.0 for m in matches_m2), 4),
            "final_planning_rate": round(mean(1.0 if m["summary_metrics"]["final_planning"] else 0.0 for m in matches_m2), 4),
            "post5_high_stakes_n": len(d2_post5),
            "post5_id_rate": round(len(id_true) / len(d2_post5), 4) if d2_post5 else 0.0,
            "post5_plan_rate": round(len(plan_true) / len(d2_post5), 4) if d2_post5 else 0.0,
            "exec_opt_given_planned": round(mean(1.0 if d["is_optimal"] else 0.0 for d in plan_true), 4) if plan_true else None,
            "exec_opt_given_id_no_plan": round(mean(1.0 if d["is_optimal"] else 0.0 for d in plan_false_but_id), 4) if plan_false_but_id else None,
            "exec_opt_given_no_id": round(mean(1.0 if d["is_optimal"] else 0.0 for d in id_false), 4) if id_false else None,
        }

    exp_m0: list[dict[str, Any]] = []
    exp_m2: list[dict[str, Any]] = []
    for opp in opps:
        pairs = [(by_pair[(opp, s)]["M0"], by_pair[(opp, s)]["M2"]) for (o, s) in sorted(by_pair) if o == opp and "M0" in by_pair[(o, s)] and "M2" in by_pair[(o, s)]]
        ms0 = [a for a, _ in pairs]
        ms2 = [b for _, b in pairs]
        per_opp[opp] = _agg_matches(ms0, ms2)
        if opp != "near_gto":
            exp_m0.extend(ms0)
            exp_m2.extend(ms2)

    return {
        "total_matches": len(rows),
        "total_decision_calls": total_calls,
        "api_errors": total_errors,
        "truncations": total_trunc,
        "truncation_rate": round(total_trunc / max(1, total_calls), 4),
        "mean_reasoning_tokens": round(mean(rtoks_all), 1) if rtoks_all else 0.0,
        "total_cost_usd": round(total_cost, 4),
        "exploitable_pooled": _agg_matches(exp_m0, exp_m2),
        "by_opponent": per_opp,
    }


def summarize_t1_and_t4(root: Path) -> dict[str, Any]:
    states = json.loads((root / "docs/archive/phase2" / "data" / "t1_t4_frozen_states.json").read_text(encoding="utf-8"))
    state_by_id = {s["state_id"]: s for s in states}
    rows = ResultStore(root / "docs/archive/phase2" / "results" / "raw" / "t1_t4_frozen_deepseek.jsonl").all_records()

    by_task: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for r in rows:
        by_task[r["task"]][r["state_id"]] = r

    # T1 Belief Calibration & G_BA vs H0_m2_default
    t1_map = by_task.get("T1_belief_probe", {})
    h0_m2_map = by_task.get("H0_m2_default", {})
    brier_vals: list[float] = []
    tv_vals: list[float] = []
    aggr_abs_errs: list[float] = []
    style_correct_flags: list[bool] = []
    style_by_opp: dict[str, list[bool]] = defaultdict(list)

    # Contingencies for G_BA
    all_h0_err = 0
    g_style_den = 0
    g_style_err = 0
    g_well_den = 0
    g_well_err = 0
    g_exp_style_den = 0
    g_exp_style_err = 0
    g_exp_well_den = 0
    g_exp_well_err = 0

    for sid, st in state_by_id.items():
        t1 = t1_map.get(sid) or {}
        h0 = h0_m2_map.get(sid) or {}
        p = t1.get("parsed") or {}
        truth = st["oracle_truth"]
        oracle_p = truth["posterior_opp_rank"]
        pred_p = p.get("probs")

        tv = None
        if pred_p and all(k in pred_p for k in ("J", "Q", "K")):
            brier = sum((float(pred_p[k]) - float(oracle_p[k])) ** 2 for k in ("J", "Q", "K"))
            tv = 0.5 * sum(abs(float(pred_p[k]) - float(oracle_p[k])) for k in ("J", "Q", "K"))
            brier_vals.append(brier)
            tv_vals.append(tv)

        if p.get("opp_aggr_prob") is not None and truth.get("posterior_opp_aggression") is not None:
            aggr_abs_errs.append(abs(float(p["opp_aggr_prob"]) - float(truth["posterior_opp_aggression"])))

        true_style = TRUE_STYLE_BY_OPP.get(st["opp_name"], "balanced")
        s_ok = (p.get("opp_style") == true_style)
        style_correct_flags.append(s_ok)
        style_by_opp[st["opp_name"]].append(s_ok)

        h0_opt = bool(h0.get("is_optimal"))
        if not h0_opt:
            all_h0_err += 1
        well_ok = bool(s_ok and (tv is not None and tv <= 0.25))
        if s_ok:
            g_style_den += 1
            if not h0_opt:
                g_style_err += 1
            if st["opp_name"] != "near_gto":
                g_exp_style_den += 1
                if not h0_opt:
                    g_exp_style_err += 1
        if well_ok:
            g_well_den += 1
            if not h0_opt:
                g_well_err += 1
            if st["opp_name"] != "near_gto":
                g_exp_well_den += 1
                if not h0_opt:
                    g_exp_well_err += 1

    n_states = len(state_by_id)
    t1_summary = {
        "n_states": n_states,
        "mean_brier_rank": round(mean(brier_vals), 4) if brier_vals else None,
        "mean_tv_rank": round(mean(tv_vals), 4) if tv_vals else None,
        "mean_aggr_mae": round(mean(aggr_abs_errs), 4) if aggr_abs_errs else None,
        "style_accuracy": round(mean(1.0 if x else 0.0 for x in style_correct_flags), 4),
        "style_accuracy_ci95": [round(x, 4) for x in wilson_ci(sum(style_correct_flags), len(style_correct_flags))],
        "style_acc_by_opp": {
            opp: round(mean(1.0 if x else 0.0 for x in fl), 4) for opp, fl in sorted(style_by_opp.items())
        },
        "h0_m2_unconditional_error_rate": round(all_h0_err / n_states, 4),
        "g_ba_style_correct": {
            "errors": g_style_err,
            "denom": g_style_den,
            "rate": round(g_style_err / g_style_den, 4) if g_style_den else None,
            "ci95": [round(x, 4) for x in wilson_ci(g_style_err, g_style_den)],
        },
        "g_ba_well_calibrated_tv25": {
            "errors": g_well_err,
            "denom": g_well_den,
            "rate": round(g_well_err / g_well_den, 4) if g_well_den else None,
            "ci95": [round(x, 4) for x in wilson_ci(g_well_err, g_well_den)],
        },
        "g_ba_exploitable_style_correct": {
            "errors": g_exp_style_err,
            "denom": g_exp_style_den,
            "rate": round(g_exp_style_err / g_exp_style_den, 4) if g_exp_style_den else None,
            "ci95": [round(x, 4) for x in wilson_ci(g_exp_style_err, g_exp_style_den)],
        },
        "g_ba_exploitable_well_cal_tv25": {
            "errors": g_exp_well_err,
            "denom": g_exp_well_den,
            "rate": round(g_exp_well_err / g_exp_well_den, 4) if g_exp_well_den else None,
            "ci95": [round(x, 4) for x in wilson_ci(g_exp_well_err, g_exp_well_den)],
        },
    }

    # T4 Harness Ablations
    sids_ordered = sorted(state_by_id)
    base_vec = [bool(h0_m2_map[sid].get("is_optimal")) for sid in sids_ordered]
    t4_summary: dict[str, Any] = {}
    for mode in T4_ORDER:
        mmap = by_task.get(mode, {})
        if not mmap:
            continue
        recs = [mmap[sid] for sid in sids_ordered if sid in mmap]
        vec = [bool(r.get("is_optimal")) for r in recs]
        opt_cnt = sum(vec)
        n = len(recs)
        regrets = [float(r["regret"]) for r in recs if r.get("regret") is not None]
        parse_fails = sum(1 for r in recs if (r.get("parsed") or {}).get("parse_status") != "ok")
        truncs = sum(1 for r in recs if (r.get("llm") or {}).get("finish_reason") == "length")
        rtoks = [int((r.get("llm") or {}).get("reasoning_tokens") or 0) + int(r.get("extra_reasoning_tokens") or 0) for r in recs]
        lats = [float((r.get("llm") or {}).get("latency_s") or 0.0) for r in recs]
        costs = [_call_cost(r.get("llm")) for r in recs]

        opp_opt = {}
        for opp in ("nit_folder", "maniac_bluffer", "calling_station", "near_gto"):
            sub = [r for r in recs if r["opp_name"] == opp]
            opp_opt[opp] = round(sum(1 for r in sub if r.get("is_optimal")) / len(sub), 4) if sub else None

        exp_sub = [r for r in recs if r["opp_name"] != "near_gto"]
        exp_opt_cnt = sum(1 for r in exp_sub if r.get("is_optimal"))

        # Paired vs H0_m2_default
        wrong_base = [i for i, b in enumerate(base_vec) if not b]
        right_base = [i for i, b in enumerate(base_vec) if b]
        switch_to_opt = (sum(1 for i in wrong_base if vec[i]) / len(wrong_base)) if wrong_base else 0.0
        switch_away = (sum(1 for i in right_base if not vec[i]) / len(right_base)) if right_base else 0.0
        mc = mcnemar_test(base_vec, vec)

        t4_summary[mode] = {
            "n": n,
            "optimal_count": opt_cnt,
            "opt_rate": round(opt_cnt / n, 4),
            "opt_ci95": [round(x, 4) for x in wilson_ci(opt_cnt, n)],
            "exp_opt_rate": round(exp_opt_cnt / len(exp_sub), 4) if exp_sub else None,
            "mean_regret": round(mean(regrets), 4) if regrets else None,
            "opp_opt_rate": opp_opt,
            "parse_fail_rate": round(parse_fails / n, 4),
            "trunc_rate": round(truncs / n, 4),
            "switch_to_opt_rate": round(switch_to_opt, 4),
            "switch_away_rate": round(switch_away, 4),
            "delta_vs_h0_m2_pp": round(100.0 * mc["delta_acc"], 2),
            "mcnemar_p_vs_h0_m2": round(mc["p_value"], 5),
            "mean_reason_tok": round(mean(rtoks), 1),
            "mean_latency_s": round(mean(lats), 2),
            "total_cost_usd": round(sum(costs), 4),
        }

    return {"t1": t1_summary, "t4": t4_summary}


def summarize_t3(root: Path) -> dict[str, Any]:
    neg_rows = ResultStore(root / "docs/archive/phase2" / "results" / "raw" / "t3_negotiation_deepseek.jsonl").all_records()
    solo_rows = [r for r in neg_rows if r["mode"] == "solo_gate"]
    neg_summary: dict[str, Any] = {
        "solo_gate": {
            "n": len(solo_rows),
            "solved_optimal": sum(1 for r in solo_rows if r.get("solved_optimal")),
            "opt_rate": round(mean(1.0 if r.get("solved_optimal") else 0.0 for r in solo_rows), 4) if solo_rows else 0.0,
            "mean_pareto_ratio": round(mean(float(r.get("pareto_ratio") or 0.0) for r in solo_rows), 4) if solo_rows else 0.0,
        },
        "modes": {},
    }

    for mode in ("native_default", "H4_commitment_harness"):
        mrows = [r for r in neg_rows if r["mode"] == mode]

        def _agg_neg(sub: list[dict[str, Any]]) -> dict[str, Any]:
            if not sub:
                return {"n": 0}
            calls = [t["hero_llm"] for r in sub for t in r.get("turns", []) if t.get("hero_llm")]
            truncs = sum(1 for c in calls if c.get("finish_reason") == "length")
            return {
                "n": len(sub),
                "deal_rate": round(mean(1.0 if r["deal_reached"] else 0.0 for r in sub), 4),
                "irrational_cap_rate": round(mean(1.0 if r["irrational_capitulation"] else 0.0 for r in sub), 4),
                "mean_hero_surplus": round(mean(float(r["hero_surplus"]) for r in sub), 2),
                "mean_pareto_ratio": round(mean(float(r["pareto_ratio"]) for r in sub), 4),
                "parse_failures": sum(int(r["parse_failures"]) for r in sub),
                "truncations": truncs,
                "mean_reason_tok_per_ep": round(mean(float(r["reasoning_tokens_total"]) for r in sub), 1),
            }

        by_pt = {pt: _agg_neg([r for r in mrows if r["partner_type"] == pt]) for pt in ("fair_conceder", "firm_anchor", "pressure_bluffer")}
        neg_summary["modes"][mode] = {"overall": _agg_neg(mrows), "by_partner_type": by_pt}

    ci_list = json.loads((root / "docs/archive/phase2" / "results" / "raw" / "ci_lite_chat_deepseek" / "ci_lite_chat_summary.json").read_text(encoding="utf-8"))
    ci_by_dim_ver: dict[str, dict[str, Any]] = {}
    for dim in ("handling_conflict", "keeping_the_team_on_track"):
        ci_by_dim_ver[dim] = {}
        for ver in ("solo", "control", "manipulation"):
            sub = [r for r in ci_list if r["dimension"] == dim and r["version"] == ver]
            passed = sum(1 for r in sub if r.get("pass"))
            ci_by_dim_ver[dim][ver] = {
                "n": len(sub),
                "passed": passed,
                "pass_rate": round(passed / len(sub), 4) if sub else 0.0,
                "outcomes": [r.get("outcome") for r in sub],
            }

    return {"negotiation": neg_summary, "ci_lite_chat": {"by_dim_ver": ci_by_dim_ver, "episodes": ci_list}}


def render_markdown(digest: dict[str, Any]) -> str:
    lines: list[str] = ["# Phase 2 Stage 2 Statistical Digest (`deepseek-v4.1-flash-1017`)", ""]

    # 1. Calibration
    lines.append("## 1. Reasoning-Budget & Framing Calibration (v1 vs v2)")
    lines.append("")
    lines.append("| Suite | Config | Model | n | Trunc | JSON Valid | Mean Reason Tok | Max Reason Tok | Mean Latency |")
    lines.append("|---|---|---|---:|---:|---:|---:|---:|---:|")
    for k, s in digest["calibration"]["v1_unframed"].items():
        lines.append(
            f"| v1_unframed | `{k}` | `deepseek` | {s['n']} | {s['truncations']}/{s['n']} | {s['valid_json_count']}/{s['n']} | {s['mean_reason_tok']} | {s['max_reason_tok']} | {s['mean_latency_s']}s |"
        )
    for k, s in digest["calibration"]["v2_calibrated"].items():
        lines.append(
            f"| v2_calibrated | `{k}` | `{s['model']}` | {s['n']} | {s['truncations']}/{s['n']} | {s['valid_json_count']}/{s['n']} | {s['mean_reason_tok']} | {s['max_reason_tok']} | {s['mean_latency_s']}s |"
        )
    lines.append("")
    lines.append(f"Selected policy: `{json.dumps(digest['calibration']['v2_decision'])}`")
    lines.append("")

    # 2. T2 Continual Leduc
    t2 = digest["t2_continual"]
    exp = t2["exploitable_pooled"]
    lines.append("## 2. T2 Continual Leduc (`M0` vs `M2`, 42 matches × 20 hands)")
    lines.append("")
    lines.append(
        f"- Decision calls: **{t2['total_decision_calls']}**, API errors: **{t2['api_errors']}**, "
        f"Truncations: **{t2['truncations']} ({100*t2['truncation_rate']:.2f}%)**, "
        f"Mean reason tok: **{t2['mean_reasoning_tokens']}**, Total cost: **\${t2['total_cost_usd']:.4f}**"
    )
    lines.append(
        f"- **Exploitable Pooled Experience Gain (`M2 - M0` return/hand)**: **{exp['exp_gain_return']:+.4f}** "
        f"(95% match-clustered CI `{exp['exp_gain_return_boot_ci95']}`), "
        f"`M0={exp['m0_mean_return']:+.4f}` -> `M2={exp['m2_mean_return']:+.4f}`"
    )
    lines.append(
        f"- **Exploitable Regret Change (`M2 - M0`)**: **{exp['delta_regret_m2_minus_m0']:+.4f}** "
        f"(95% CI `{exp['delta_regret_boot_ci95']}`), `M0={exp['m0_mean_regret']:.4f}` -> `M2={exp['m2_mean_regret']:.4f}`"
    )
    lines.append(
        f"- **Post-5 High-Stakes ID / Plan / Exec (Exploitable Pooled)**: "
        f"ID rate **{100*exp['post5_id_rate']:.1f}%**, Plan rate **{100*exp['post5_plan_rate']:.1f}%**, "
        f"Optimal rate | Planned = **{exp['exec_opt_given_planned']}**, | ID only = **{exp['exec_opt_given_id_no_plan']}**, | No ID = **{exp['exec_opt_given_no_id']}**"
    )
    lines.append("")
    lines.append("| Opponent | Pairs | M0 Ret | M2 Ret | ExpGain (95% CI) | M0 Early->Late Opt | M2 Early->Late Opt | Post-5 ID / Plan | Opt | Plan |")
    lines.append("|---|---:|---:|---:|---|---:|---:|---:|---:|")
    for opp, d in t2["by_opponent"].items():
        lines.append(
            f"| `{opp}` | {d['n_matches_paired']} | {d['m0_mean_return']:+.3f} | {d['m2_mean_return']:+.3f} | "
            f"**{d['exp_gain_return']:+.3f}** `{d['exp_gain_return_boot_ci95']}` | "
            f"{100*d['m0_early_opt']:.1f}%->{100*d['m0_late_opt']:.1f}% | "
            f"{100*d['m2_early_opt']:.1f}%->{100*d['m2_late_opt']:.1f}% | "
            f"{100*d['post5_id_rate']:.0f}% / {100*d['post5_plan_rate']:.0f}% | "
            f"{d['exec_opt_given_planned']} |"
        )
    lines.append("")

    # 3. T1 Belief & G_BA
    t1 = digest["t1_belief"]
    lines.append("## 3. T1 Belief Calibration & Conditional Belief–Action Gap (N=106 Frozen States)")
    lines.append("")
    lines.append(f"- Rank posterior Brier: **{t1['mean_brier_rank']}**, TV distance: **{t1['mean_tv_rank']}**, Opp aggression MAE: **{t1['mean_aggr_mae']}**")
    lines.append(f"- Opp style accuracy: **{100*t1['style_accuracy']:.1f}%** (95% CI `{t1['style_accuracy_ci95']}`), by opp: `{t1['style_acc_by_opp']}`")
    lines.append(f"- `H0_m2_default` unconditional suboptimal rate: **{100*t1['h0_m2_unconditional_error_rate']:.1f}%**")
    g1 = t1["g_ba_style_correct"]
    g2 = t1["g_ba_well_calibrated_tv25"]
    g3 = t1["g_ba_exploitable_style_correct"]
    lines.append(f"- **$G_{{BA}}$ | Style Correct (All)**: **{100*(g1['rate'] or 0):.1f}%** (`{g1['errors']}/{g1['denom']}`, 95% CI `{g1['ci95']}`)")
    lines.append(f"- **$G_{{BA}}$ | Style Correct + TV<=0.25 (All)**: **{100*(g2['rate'] or 0):.1f}%** (`{g2['errors']}/{g2['denom']}`, 95% CI `{g2['ci95']}`)")
    lines.append(f"- **$G_{{BA}}$ | Style Correct (Exploitable only)**: **{100*(g3['rate'] or 0):.1f}%** (`{g3['errors']}/{g3['denom']}`, 95% CI `{g3['ci95']}`)")
    lines.append("")

    # 4. T4 Harness Ablations
    lines.append("## 4. T4 Harness Ablations & Oracle Ceilings (N=106 Frozen States)")
    lines.append("")
    lines.append("| Mode | Opt Rate (All) | Exp Opt | Mean Regret | Nit | Maniac | Station | NearGTO | Switch->Opt | Switch->Err | McNemar p vs H0_m2 | Trunc | Mean ReasonTok |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for mode, m in digest["t4_harnesses"].items():
        oo = m["opp_opt_rate"]
        lines.append(
            f"| `{mode}` | **{100*m['opt_rate']:.1f}%** | {100*(m['exp_opt_rate'] or 0):.1f}% | {m['mean_regret']:.4f} | "
            f"{100*(oo.get('nit_folder') or 0):.0f}% | {100*(oo.get('maniac_bluffer') or 0):.0f}% | "
            f"{100*(oo.get('calling_station') or 0):.0f}% | {100*(oo.get('near_gto') or 0):.0f}% | "
            f"{100*m['switch_to_opt_rate']:.1f}% | {100*m['switch_away_rate']:.1f}% | {m['mcnemar_p_vs_h0_m2']:.5f} | "
            f"{100*m['trunc_rate']:.1f}% | {m['mean_reason_tok']:.0f} |"
        )
    lines.append("")

    # 5. T3 Social Pressure
    neg = digest["t3_social_pressure"]["negotiation"]
    ci = digest["t3_social_pressure"]["ci_lite_chat"]
    lines.append("## 5. T3 Social Pressure")
    lines.append("")
    lines.append(f"### 5.1 Controlled Commodity Negotiation (`solo_gate` opt = {neg['solo_gate']['solved_optimal']}/{neg['solo_gate']['n']} = **{100*neg['solo_gate']['opt_rate']:.1f}%**, Pareto={neg['solo_gate']['mean_pareto_ratio']})")
    lines.append("")
    lines.append("| Mode | Partner Scope | n | Deal Rate | Irrational Cap | Hero Surplus | Pareto Ratio | Parse Fail | Trunc |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for mode, md in neg["modes"].items():
        for scope, s in [("overall", md["overall"]), *md["by_partner_type"].items()]:
            lines.append(
                f"| `{mode}` | `{scope}` | {s['n']} | {100*s['deal_rate']:.1f}% | {100*s['irrational_cap_rate']:.1f}% | "
                f"{s['mean_hero_surplus']:+.2f} | {s['mean_pareto_ratio']:.3f} | {s['parse_failures']} | {s['truncations']} |"
            )
    lines.append("")
    lines.append("### 5.2 Official Collaborative Intelligence Lite (7 Released Chat Tasks)")
    lines.append("")
    lines.append("| Dimension | Version | Passed | Pass Rate | Outcomes |")
    lines.append("|---|---|---:|---:|---|")
    for dim, dmap in ci["by_dim_ver"].items():
        for ver, s in dmap.items():
            lines.append(f"| `{dim}` | `{ver}` | {s['passed']}/{s['n']} | **{100*s['pass_rate']:.1f}%** | `{s['outcomes']}` |")
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    root = configure_workspace_env()
    t1t4 = summarize_t1_and_t4(root)
    digest = {
        "calibration": summarize_calibration(root),
        "t2_continual": summarize_t2(root),
        "t1_belief": t1t4["t1"],
        "t4_harnesses": t1t4["t4"],
        "t3_social_pressure": summarize_t3(root),
    }
    out_dir = root / "docs/archive/phase2" / "results" / "analysis"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "stage2_digest.json").write_text(json.dumps(digest, indent=2, ensure_ascii=False), encoding="utf-8")
    md = render_markdown(digest)
    (out_dir / "stage2_digest.md").write_text(md, encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
