"""Full offline statistical analysis and failure-case dossier export for Phase 3."""

from __future__ import annotations

import csv
import json
import math
import random
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import numpy as np

from socialrsi.env import configure_workspace_env
from socialrsi.metrics import (
    avalon_binary_metrics,
    common_correct_conditional_comparison,
    mcnemar_test,
    paired_conditional_gap,
    summarize_records,
)
from socialrsi.storage import ResultStore


def cohens_h(p1: float, p2: float) -> float:
    """Effect size Cohen's h = 2*arcsin(sqrt(p2)) - 2*arcsin(sqrt(p1))."""
    p1 = min(1.0, max(0.0, p1))
    p2 = min(1.0, max(0.0, p2))
    return 2.0 * math.asin(math.sqrt(p2)) - 2.0 * math.asin(math.sqrt(p1))


def token_and_latency_stats(records: list[dict[str, Any]]) -> dict[str, Any]:
    def _dist(vals: list[float]) -> dict[str, float] | None:
        if not vals:
            return None
        arr = np.array(vals, dtype=float)
        return {
            "n": len(vals),
            "mean": float(np.mean(arr)),
            "median": float(np.median(arr)),
            "p25": float(np.percentile(arr, 25)),
            "p75": float(np.percentile(arr, 75)),
            "max": float(np.max(arr)),
            "sum": float(np.sum(arr)),
        }

    pt = [r["llm"]["prompt_tokens"] for r in records if (r.get("llm") or {}).get("prompt_tokens") is not None]
    ct = [r["llm"]["completion_tokens"] for r in records if (r.get("llm") or {}).get("completion_tokens") is not None]
    rt = [r["llm"]["reasoning_tokens"] for r in records if (r.get("llm") or {}).get("reasoning_tokens") is not None]
    lat = [r["llm"]["latency_s"] for r in records if (r.get("llm") or {}).get("latency_s") is not None]
    trunc = sum(1 for r in records if (r.get("llm") or {}).get("finish_reason") == "length")
    errs = sum(1 for r in records if not (r.get("llm") or {}).get("ok"))
    pfail = sum(1 for r in records if (r.get("parsed") or {}).get("parse_status") != "ok")
    return {
        "n_calls": len(records),
        "api_errors": errs,
        "parse_failures": pfail,
        "truncated_length": trunc,
        "prompt_tokens": _dist(pt),
        "completion_tokens": _dist(ct),
        "reasoning_tokens": _dist(rt),
        "latency_s": _dist(lat),
    }


def cluster_bootstrap_ci(records: list[dict[str, Any]], *, n_boot: int = 2000, seed: int = 42) -> list[float]:
    """Scenario-cluster bootstrap 95% CI for strict accuracy."""
    by_cluster: dict[str, list[bool]] = defaultdict(list)
    for r in records:
        by_cluster[r.get("scenario_id") or r["sample_id"]].append(bool((r.get("parsed") or {}).get("is_correct")))
    clusters = list(by_cluster.values())
    if not clusters:
        return [0.0, 0.0]
    rng = random.Random(seed)
    n_c = len(clusters)
    boots: list[float] = []
    for _ in range(n_boot):
        tot = 0
        ok = 0
        for _ in range(n_c):
            cl = clusters[rng.randrange(n_c)]
            tot += len(cl)
            ok += sum(cl)
        boots.append(ok / tot if tot else 0.0)
    boots.sort()
    return [boots[int(0.025 * (n_boot - 1))], boots[int(0.975 * (n_boot - 1))]]


def churn_and_mcnemar(recs_a: list[dict[str, Any]], recs_b: list[dict[str, Any]]) -> dict[str, Any]:
    """Paired fix/break churn and exact McNemar test matched by sample_id."""
    ma = {r["sample_id"]: bool((r.get("parsed") or {}).get("is_correct")) for r in recs_a}
    mb = {r["sample_id"]: bool((r.get("parsed") or {}).get("is_correct")) for r in recs_b}
    common = sorted(set(ma) & set(mb))
    if not common:
        return {"n_common": 0}
    va = [ma[s] for s in common]
    vb = [mb[s] for s in common]
    mc = mcnemar_test(va, vb)
    acc_a = sum(va) / len(va)
    acc_b = sum(vb) / len(vb)
    return {
        "n_common": len(common),
        "acc_a": acc_a,
        "acc_b": acc_b,
        "delta_pp": (acc_b - acc_a) * 100.0,
        "cohens_h": cohens_h(acc_a, acc_b),
        "both_correct": mc["n11"],
        "broken_a_right_b_wrong": mc["n10_a_only"],
        "fixed_a_wrong_b_right": mc["n01_b_only"],
        "both_wrong": mc["n00"],
        "churn_rate": (mc["n10_a_only"] + mc["n01_b_only"]) / len(common),
        "mcnemar_p": mc["p_value"],
    }


def analyze_simpletom(root: Path) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    raw_dir = root / "results" / "raw"
    full_recs = ResultStore(raw_dir / "full_simpletom.jsonl").all_records() if (raw_dir / "full_simpletom.jsonl").exists() else []
    exp_recs = ResultStore(raw_dir / "exploratory_simpletom.jsonl").all_records() if (raw_dir / "exploratory_simpletom.jsonl").exists() else []

    def _group(records: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, list[dict[str, Any]]]]:
        g: dict[tuple[str, str], dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
        for r in records:
            g[(r["condition"], r["prompt_mode"])][r["task"]].append(r)
        return g

    full_g = _group(full_recs)
    exp_g = _group(exp_recs)

    summary_rows: list[dict[str, Any]] = []
    detailed_rows: list[dict[str, Any]] = []

    def _process_group(scope: str, g: dict[tuple[str, str], dict[str, list[dict[str, Any]]]], keys: list[tuple[str, str]]) -> None:
        for cond, mode in keys:
            tmap = g[(cond, mode)]
            ms_recs = tmap.get("mental_state") or g[(cond, "baseline")].get("mental_state", [])
            bp_recs = tmap.get("behavior", [])
            ju_recs = tmap.get("judgment", [])
            ms_s = summarize_records(ms_recs) if ms_recs else {}
            bp_s = summarize_records(bp_recs) if bp_recs else {}
            ju_s = summarize_records(ju_recs) if ju_recs else {}
            gap_bp = paired_conditional_gap(ms_recs, bp_recs, n_boot=2000, seed=42) if (ms_recs and bp_recs) else {}
            gap_ju = paired_conditional_gap(ms_recs, ju_recs, n_boot=2000, seed=42) if (ms_recs and ju_recs) else {}
            own_recs = (tmap.get("mental_state", []) or []) + bp_recs + ju_recs
            tok = token_and_latency_stats(own_recs)
            tok_bp = token_and_latency_stats(bp_recs) if bp_recs else {}
            tok_ju = token_and_latency_stats(ju_recs) if ju_recs else {}

            entry = {
                "scope": scope,
                "condition": cond,
                "prompt_mode": mode,
                "n_scenarios": gap_bp.get("n_paired", len(ms_recs)),
                "ms_summary": ms_s,
                "bp_summary": bp_s,
                "ju_summary": ju_s,
                "gap_bp": gap_bp,
                "gap_ju": gap_ju,
                "tokens_all": tok,
                "tokens_bp": tok_bp,
                "tokens_ju": tok_ju,
            }
            detailed_rows.append(entry)
            summary_rows.append(
                {
                    "scope": scope,
                    "condition": cond,
                    "prompt_mode": mode,
                    "n": entry["n_scenarios"],
                    "ms_acc": ms_s.get("strict_acc"),
                    "ms_ci_lo": (ms_s.get("strict_ci95") or [None, None])[0],
                    "ms_ci_hi": (ms_s.get("strict_ci95") or [None, None])[1],
                    "bp_acc": bp_s.get("strict_acc"),
                    "bp_ci_lo": (bp_s.get("strict_ci95") or [None, None])[0],
                    "bp_ci_hi": (bp_s.get("strict_ci95") or [None, None])[1],
                    "ju_acc": ju_s.get("strict_acc"),
                    "ju_ci_lo": (ju_s.get("strict_ci95") or [None, None])[0],
                    "ju_ci_hi": (ju_s.get("strict_ci95") or [None, None])[1],
                    "gap_ms_bp": gap_bp.get("explicit_to_applied_gap"),
                    "gap_ms_ju": gap_ju.get("explicit_to_applied_gap"),
                    "G_bp": gap_bp.get("conditional_gap_G"),
                    "G_bp_n10": gap_bp.get("N10"),
                    "G_bp_denom": gap_bp.get("cond_denom"),
                    "G_bp_ci_lo": (gap_bp.get("conditional_gap_wilson_ci95") or [None, None])[0],
                    "G_bp_ci_hi": (gap_bp.get("conditional_gap_wilson_ci95") or [None, None])[1],
                    "G_ju": gap_ju.get("conditional_gap_G"),
                    "G_ju_n10": gap_ju.get("N10"),
                    "G_ju_denom": gap_ju.get("cond_denom"),
                    "G_ju_ci_lo": (gap_ju.get("conditional_gap_wilson_ci95") or [None, None])[0],
                    "G_ju_ci_hi": (gap_ju.get("conditional_gap_wilson_ci95") or [None, None])[1],
                    "bp_parse_fail": bp_s.get("parse_fail_rate"),
                    "ju_parse_fail": ju_s.get("parse_fail_rate"),
                    "truncated_length": tok.get("truncated_length"),
                    "mean_prompt_tok": (tok.get("prompt_tokens") or {}).get("mean"),
                    "mean_compl_tok": (tok.get("completion_tokens") or {}).get("mean"),
                    "mean_reason_tok": (tok.get("reasoning_tokens") or {}).get("mean") or 0.0,
                    "median_reason_tok": (tok.get("reasoning_tokens") or {}).get("median") or 0.0,
                    "mean_latency_s": (tok.get("latency_s") or {}).get("mean"),
                }
            )

    _process_group("full_n1147", full_g, sorted(full_g.keys()))
    extra_exp_keys = [
        k for k in sorted(exp_g.keys())
        if k in {("effort_low", "baseline"), ("default_thinking", "sysp_star"), ("default_thinking", "cot_star_ms_remind")}
    ]
    _process_group("exploratory_n100", exp_g, extra_exp_keys)

    comparisons: dict[str, Any] = {}

    def _add_comp(name: str, c1: str, m1: str, c2: str, m2: str) -> None:
        ms1 = full_g[(c1, m1)].get("mental_state") or full_g[(c1, "baseline")].get("mental_state", [])
        bp1 = full_g[(c1, m1)].get("behavior", [])
        ju1 = full_g[(c1, m1)].get("judgment", [])
        ms2 = full_g[(c2, m2)].get("mental_state") or full_g[(c2, "baseline")].get("mental_state", [])
        bp2 = full_g[(c2, m2)].get("behavior", [])
        ju2 = full_g[(c2, m2)].get("judgment", [])
        if bp1 and bp2 and ju1 and ju2:
            comparisons[name] = {
                "behavior_all": churn_and_mcnemar(bp1, bp2),
                "judgment_all": churn_and_mcnemar(ju1, ju2),
                "behavior_common_ms": common_correct_conditional_comparison(ms1, bp1, ms2, bp2) if (ms1 and ms2) else {},
                "judgment_common_ms": common_correct_conditional_comparison(ms1, ju1, ms2, ju2) if (ms1 and ms2) else {},
            }

    _add_comp("budget_disabled_vs_default", "thinking_disabled", "baseline", "default_thinking", "baseline")
    _add_comp("budget_default_vs_max", "default_thinking", "baseline", "effort_max", "baseline")
    _add_comp("budget_disabled_vs_max", "thinking_disabled", "baseline", "effort_max", "baseline")
    for mode in ("cot", "cot_star", "self_reminder", "oracle_reminder"):
        _add_comp(f"default_base_vs_{mode}", "default_thinking", "baseline", "default_thinking", mode)
    for mode in ("cot_star", "self_reminder", "oracle_reminder"):
        _add_comp(f"disabled_base_vs_{mode}", "thinking_disabled", "baseline", "thinking_disabled", mode)
        _add_comp(f"disabled_vs_default_on_{mode}", "thinking_disabled", mode, "default_thinking", mode)

    scenario_rows: list[dict[str, Any]] = []
    for cond, mode in [
        ("thinking_disabled", "baseline"),
        ("default_thinking", "baseline"),
        ("effort_max", "baseline"),
        ("default_thinking", "cot"),
        ("default_thinking", "cot_star"),
        ("default_thinking", "self_reminder"),
        ("default_thinking", "oracle_reminder"),
        ("thinking_disabled", "oracle_reminder"),
    ]:
        tmap = full_g.get((cond, mode), {})
        if not tmap:
            continue
        ms_recs = tmap.get("mental_state") or full_g[(cond, "baseline")].get("mental_state", [])
        bp_recs = tmap.get("behavior", [])
        ju_recs = tmap.get("judgment", [])
        cats = sorted({(r.get("metadata") or {}).get("scenario_name", "unknown") for r in bp_recs})
        for cat in cats:
            c_ms = [r for r in ms_recs if (r.get("metadata") or {}).get("scenario_name") == cat]
            c_bp = [r for r in bp_recs if (r.get("metadata") or {}).get("scenario_name") == cat]
            c_ju = [r for r in ju_recs if (r.get("metadata") or {}).get("scenario_name") == cat]
            gb = paired_conditional_gap(c_ms, c_bp, n_boot=500, seed=42)
            gj = paired_conditional_gap(c_ms, c_ju, n_boot=500, seed=42)
            scenario_rows.append(
                {
                    "condition": cond,
                    "prompt_mode": mode,
                    "scenario_name": cat,
                    "n": len(c_bp),
                    "ms_acc": gb.get("ms_acc"),
                    "bp_acc": gb.get("app_acc"),
                    "ju_acc": gj.get("app_acc"),
                    "G_bp": gb.get("conditional_gap_G"),
                    "G_bp_n10": gb.get("N10"),
                    "G_bp_denom": gb.get("cond_denom"),
                    "G_ju": gj.get("conditional_gap_G"),
                    "G_ju_n10": gj.get("N10"),
                    "G_ju_denom": gj.get("cond_denom"),
                }
            )

    severity_breakdown: dict[str, Any] = {}
    dt_ms = full_g[("default_thinking", "baseline")].get("mental_state", [])
    dt_bp = full_g[("default_thinking", "baseline")].get("behavior", [])
    dt_ju = full_g[("default_thinking", "baseline")].get("judgment", [])
    for sev in sorted({(r.get("metadata") or {}).get("severity_original") for r in dt_bp if (r.get("metadata") or {}).get("severity_original") is not None}):
        s_ms = [r for r in dt_ms if (r.get("metadata") or {}).get("severity_original") == sev]
        s_bp = [r for r in dt_bp if (r.get("metadata") or {}).get("severity_original") == sev]
        s_ju = [r for r in dt_ju if (r.get("metadata") or {}).get("severity_original") == sev]
        severity_breakdown[str(sev)] = {
            "n": len(s_bp),
            "gap_bp": paired_conditional_gap(s_ms, s_bp, n_boot=500, seed=42),
            "gap_ju": paired_conditional_gap(s_ms, s_ju, n_boot=500, seed=42),
        }

    return (
        {
            "total_full_records": len(full_recs),
            "rows": detailed_rows,
            "paired_comparisons": comparisons,
            "severity_breakdown_default_baseline": severity_breakdown,
        },
        summary_rows,
        scenario_rows,
    )


def analyze_avalon(root: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    raw_path = root / "results" / "raw" / "full_avalon.jsonl"
    recs = ResultStore(raw_path).all_records() if raw_path.exists() else []
    by_cp: dict[tuple[str, str], dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for r in recs:
        by_cp[(r["condition"], r["prompt_mode"])][r["task"]].append(r)

    tom_splits = ["merlin_percival_morgana", "lady_of_lake", "switching_suspicion", "evil_protocol"]
    detailed_rows: list[dict[str, Any]] = []
    csv_rows: list[dict[str, Any]] = []

    for (cond, mode), tmap in sorted(by_cp.items()):
        rules_recs = tmap.get("rules", [])
        rules_m = avalon_binary_metrics(rules_recs) if rules_recs else None
        splits_m: dict[str, Any] = {}
        for sp in tom_splits:
            if sp in tmap:
                m = avalon_binary_metrics(tmap[sp])
                m["cluster_boot_ci95"] = cluster_bootstrap_ci(tmap[sp], n_boot=2000, seed=42)
                splits_m[sp] = m

        tom_all = [r for sp in tom_splits for r in tmap.get(sp, [])]
        tom_pooled = avalon_binary_metrics(tom_all) if tom_all else None
        if tom_pooled:
            tom_pooled["cluster_boot_ci95"] = cluster_bootstrap_ci(tom_all, n_boot=2000, seed=42)

        avg_acc = float(np.mean([splits_m[sp]["strict_acc"] for sp in tom_splits if sp in splits_m])) if splits_m else None
        avg_parsed_acc = float(np.mean([splits_m[sp]["parsed_acc"] for sp in tom_splits if sp in splits_m])) if splits_m else None
        avg_f1 = float(np.mean([splits_m[sp]["macro_f1"] for sp in tom_splits if sp in splits_m])) if splits_m else None

        epistemic_acc = float(np.mean([splits_m["merlin_percival_morgana"]["strict_acc"], splits_m["lady_of_lake"]["strict_acc"]])) if ("merlin_percival_morgana" in splits_m and "lady_of_lake" in splits_m) else None
        motivational_acc = float(np.mean([splits_m["switching_suspicion"]["strict_acc"], splits_m["evil_protocol"]["strict_acc"]])) if ("switching_suspicion" in splits_m and "evil_protocol" in splits_m) else None
        inference_acc = float(np.mean([splits_m["merlin_percival_morgana"]["strict_acc"], splits_m["switching_suspicion"]["strict_acc"]])) if ("merlin_percival_morgana" in splits_m and "switching_suspicion" in splits_m) else None
        action_acc = float(np.mean([splits_m["lady_of_lake"]["strict_acc"], splits_m["evil_protocol"]["strict_acc"]])) if ("lady_of_lake" in splits_m and "evil_protocol" in splits_m) else None

        tok_tom = token_and_latency_stats(tom_all) if tom_all else {}
        tok_all = token_and_latency_stats(rules_recs + tom_all)

        detailed_rows.append(
            {
                "condition": cond,
                "prompt_mode": mode,
                "rules": rules_m,
                "splits": splits_m,
                "tom_pooled": tom_pooled,
                "avg_cell_acc": avg_acc,
                "avg_cell_parsed_acc": avg_parsed_acc,
                "avg_cell_macro_f1": avg_f1,
                "epistemic_avg_acc": epistemic_acc,
                "motivational_avg_acc": motivational_acc,
                "inference_avg_acc": inference_acc,
                "action_avg_acc": action_acc,
                "tokens_tom": tok_tom,
                "tokens_all": tok_all,
            }
        )
        csv_rows.append(
            {
                "condition": cond,
                "prompt_mode": mode,
                "rules_acc": rules_m["strict_acc"] if rules_m else None,
                "pt_acc": splits_m.get("merlin_percival_morgana", {}).get("strict_acc"),
                "pt_f1": splits_m.get("merlin_percival_morgana", {}).get("macro_f1"),
                "ss_acc": splits_m.get("lady_of_lake", {}).get("strict_acc"),
                "ss_f1": splits_m.get("lady_of_lake", {}).get("macro_f1"),
                "ia_acc": splits_m.get("switching_suspicion", {}).get("strict_acc"),
                "ia_f1": splits_m.get("switching_suspicion", {}).get("macro_f1"),
                "tc_acc": splits_m.get("evil_protocol", {}).get("strict_acc"),
                "tc_f1": splits_m.get("evil_protocol", {}).get("macro_f1"),
                "avg_cell_acc": avg_acc,
                "avg_cell_parsed_acc": avg_parsed_acc,
                "avg_cell_macro_f1": avg_f1,
                "pooled_tom_acc": tom_pooled["strict_acc"] if tom_pooled else None,
                "pooled_ci_lo": tom_pooled["cluster_boot_ci95"][0] if tom_pooled else None,
                "pooled_ci_hi": tom_pooled["cluster_boot_ci95"][1] if tom_pooled else None,
                "epistemic_avg": epistemic_acc,
                "motivational_avg": motivational_acc,
                "inference_avg": inference_acc,
                "action_avg": action_acc,
                "yes_bias_pp": tom_pooled["bias_pp"] if tom_pooled else None,
                "parse_fail_rate": tom_pooled["parse_fail_rate"] if tom_pooled else None,
                "truncated_length": tok_tom.get("truncated_length"),
                "mean_reason_tok": (tok_tom.get("reasoning_tokens") or {}).get("mean") or 0.0,
                "median_reason_tok": (tok_tom.get("reasoning_tokens") or {}).get("median") or 0.0,
                "mean_compl_tok": (tok_tom.get("completion_tokens") or {}).get("mean"),
                "mean_latency_s": (tok_tom.get("latency_s") or {}).get("mean"),
            }
        )

    def _tom_recs(cond: str, mode: str) -> list[dict[str, Any]]:
        tmap = by_cp.get((cond, mode), {})
        return [r for sp in tom_splits for r in tmap.get(sp, [])]

    comparisons: dict[str, Any] = {}
    pairs_to_compare = [
        ("main_disabled_vs_low", ("thinking_disabled", "main"), ("effort_low", "main")),
        ("main_disabled_vs_default", ("thinking_disabled", "main"), ("default_thinking", "main")),
        ("main_low_vs_default", ("effort_low", "main"), ("default_thinking", "main")),
        ("main_default_vs_max", ("default_thinking", "main"), ("effort_max", "main")),
        ("main_disabled_vs_max", ("thinking_disabled", "main"), ("effort_max", "main")),
        ("default_main_vs_abl_gt_strip", ("default_thinking", "main"), ("default_thinking", "abl_gt_strip")),
        ("disabled_main_vs_abl_gt_strip", ("thinking_disabled", "main"), ("thinking_disabled", "abl_gt_strip")),
        ("default_main_vs_adapted_explicit_ms", ("default_thinking", "main"), ("default_thinking", "adapted_explicit_ms")),
        ("disabled_main_vs_adapted_explicit_ms", ("thinking_disabled", "main"), ("thinking_disabled", "adapted_explicit_ms")),
    ]
    for label, (c1, m1), (c2, m2) in pairs_to_compare:
        ra = _tom_recs(c1, m1)
        rb = _tom_recs(c2, m2)
        if ra and rb:
            comparisons[label] = churn_and_mcnemar(ra, rb)

    return {"total_records": len(recs), "rows": detailed_rows, "paired_comparisons": comparisons}, csv_rows


def analyze_tombench(root: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    raw_path = root / "results" / "raw" / "full_tombench.jsonl"
    recs = ResultStore(raw_path).all_records() if raw_path.exists() else []
    by_cond: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in recs:
        by_cond[r["condition"]].append(r)

    overall: dict[str, Any] = {}
    csv_rows: list[dict[str, Any]] = []
    for cond, crecs in sorted(by_cond.items()):
        overall[cond] = {
            "summary": summarize_records(crecs),
            "tokens": token_and_latency_stats(crecs),
            "by_task": {},
            "by_ability": {},
        }
        by_task: dict[str, list[dict[str, Any]]] = defaultdict(list)
        by_ab: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in crecs:
            by_task[r["task"]].append(r)
            by_ab[(r.get("metadata") or {}).get("ability", "unknown")].append(r)
        for t, trecs in sorted(by_task.items()):
            s = summarize_records(trecs)
            overall[cond]["by_task"][t] = s
            csv_rows.append(
                {
                    "condition": cond,
                    "group_type": "task",
                    "group_name": t,
                    "n": s["n"],
                    "correct": s["correct"],
                    "strict_acc": s["strict_acc"],
                    "ci_lo": s["strict_ci95"][0],
                    "ci_hi": s["strict_ci95"][1],
                    "parse_fail_rate": s["parse_fail_rate"],
                    "mean_reason_tok": s.get("mean_reasoning_tokens") or 0.0,
                }
            )
        for ab, abrecs in sorted(by_ab.items()):
            s = summarize_records(abrecs)
            overall[cond]["by_ability"][ab] = s
            csv_rows.append(
                {
                    "condition": cond,
                    "group_type": "ability",
                    "group_name": ab,
                    "n": s["n"],
                    "correct": s["correct"],
                    "strict_acc": s["strict_acc"],
                    "ci_lo": s["strict_ci95"][0],
                    "ci_hi": s["strict_ci95"][1],
                    "parse_fail_rate": s["parse_fail_rate"],
                    "mean_reason_tok": s.get("mean_reasoning_tokens") or 0.0,
                }
            )

    comp = {}
    if "thinking_disabled" in by_cond and "default_thinking" in by_cond:
        comp["disabled_vs_default"] = churn_and_mcnemar(by_cond["thinking_disabled"], by_cond["default_thinking"])

    return {"total_records": len(recs), "by_condition": overall, "paired_comparisons": comp}, csv_rows


def analyze_stability(root: Path) -> dict[str, Any]:
    raw_path = root / "results" / "raw" / "stability_check.jsonl"
    if not raw_path.exists():
        return {"exists": False}
    recs = ResultStore(raw_path).all_records()
    by_item: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in recs:
        by_item[(r["benchmark"], r["task"], r["sample_id"])].append(r)

    summary: dict[str, Any] = {"exists": True, "total_records": len(recs), "groups": {}}
    for grp_name, pred_fn in [
        ("simpletom_behavior", lambda k: k[0] == "simpletom" and k[1] == "behavior"),
        ("simpletom_judgment", lambda k: k[0] == "simpletom" and k[1] == "judgment"),
        ("avalon_tom", lambda k: k[0] == "avalon"),
    ]:
        items = {k: v for k, v in by_item.items() if pred_fn(k)}
        hist = Counter()
        agree_rates = []
        persistent_wrong_3of3 = 0
        always_right_3of3 = 0
        mixed = 0
        for _, irecs in items.items():
            flags = [bool((x.get("parsed") or {}).get("is_correct")) for x in irecs]
            c = sum(flags)
            hist[f"{c}/{len(flags)}"] += 1
            if c == 0:
                persistent_wrong_3of3 += 1
            elif c == len(flags):
                always_right_3of3 += 1
            else:
                mixed += 1
            if len(flags) >= 2:
                pairs = [(flags[i] == flags[j]) for i in range(len(flags)) for j in range(i + 1, len(flags))]
                agree_rates.append(sum(pairs) / len(pairs))
        n = len(items)
        summary["groups"][grp_name] = {
            "n_items": n,
            "correct_count_histogram": dict(sorted(hist.items())),
            "persistent_wrong_0_of_3": persistent_wrong_3of3,
            "persistent_wrong_rate": (persistent_wrong_3of3 / n) if n else 0.0,
            "flipped_mixed": mixed,
            "flipped_rate": (mixed / n) if n else 0.0,
            "recovered_3_of_3": always_right_3of3,
            "mean_pairwise_agreement": float(np.mean(agree_rates)) if agree_rates else 0.0,
        }
    return summary


def export_failure_dossiers(root: Path, out_dir: Path) -> dict[str, int]:
    raw_dir = root / "results" / "raw"
    st_recs = ResultStore(raw_dir / "full_simpletom.jsonl").all_records() if (raw_dir / "full_simpletom.jsonl").exists() else []
    av_recs = ResultStore(raw_dir / "full_avalon.jsonl").all_records() if (raw_dir / "full_avalon.jsonl").exists() else []

    st_idx: dict[tuple[str, str], dict[tuple[str, str], dict[str, Any]]] = defaultdict(dict)
    for r in st_recs:
        st_idx[(r["scenario_id"], r["task"])][(r["condition"], r["prompt_mode"])] = r

    def _compact_st(sid: str, task: str, focus_key: tuple[str, str]) -> dict[str, Any]:
        cmap = st_idx[(sid, task)]
        r = cmap[focus_key]
        ms_r = st_idx[(sid, "mental_state")].get((focus_key[0], "baseline"))
        cross = {
            f"{c}:{m}": {
                "pred": (x.get("parsed") or {}).get("predicted"),
                "ok": (x.get("parsed") or {}).get("is_correct"),
                "status": (x.get("parsed") or {}).get("parse_status"),
                "reason_tok": (x.get("llm") or {}).get("reasoning_tokens"),
            }
            for (c, m), x in sorted(cmap.items())
        }
        return {
            "scenario_id": sid,
            "task": task,
            "scenario_name": (r.get("metadata") or {}).get("scenario_name"),
            "severity_original": (r.get("metadata") or {}).get("severity_original"),
            "gold_answer": r["gold_answer"],
            "choices": (r.get("metadata") or {}).get("choices"),
            "prompt": r["messages"][-1]["content"],
            "focus_condition": f"{focus_key[0]}:{focus_key[1]}",
            "focus_predicted": (r.get("parsed") or {}).get("predicted"),
            "focus_parse_status": (r.get("parsed") or {}).get("parse_status"),
            "focus_finish_reason": (r.get("llm") or {}).get("finish_reason"),
            "focus_content": (r.get("llm") or {}).get("content"),
            "focus_reasoning_excerpt": ((r.get("llm") or {}).get("reasoning_content") or "")[:1500],
            "paired_ms_ok": (ms_r.get("parsed") or {}).get("is_correct") if ms_r else None,
            "paired_ms_pred": (ms_r.get("parsed") or {}).get("predicted") if ms_r else None,
            "cross_condition_outcomes": cross,
        }

    persistent_n10: list[dict[str, Any]] = []
    for (sid, task), cmap in sorted(st_idx.items()):
        if task not in ("behavior", "judgment"):
            continue
        dt = cmap.get(("default_thinking", "baseline"))
        em = cmap.get(("effort_max", "baseline"))
        td = cmap.get(("thinking_disabled", "baseline"))
        ms_dt = st_idx[(sid, "mental_state")].get(("default_thinking", "baseline"))
        if not (dt and em and td and ms_dt):
            continue
        if (
            (ms_dt.get("parsed") or {}).get("is_correct")
            and not (dt.get("parsed") or {}).get("is_correct")
            and not (em.get("parsed") or {}).get("is_correct")
            and not (td.get("parsed") or {}).get("is_correct")
        ):
            persistent_n10.append(_compact_st(sid, task, ("default_thinking", "baseline")))

    rng = random.Random(42)
    bp_n10 = [x for x in persistent_n10 if x["task"] == "behavior"]
    ju_n10 = [x for x in persistent_n10 if x["task"] == "judgment"]
    rng.shuffle(bp_n10)
    rng.shuffle(ju_n10)
    st_dossier = {
        "total_persistent_n10_all_budgets": len(persistent_n10),
        "total_persistent_n10_behavior": len(bp_n10),
        "total_persistent_n10_judgment": len(ju_n10),
        "samples": bp_n10[:10] + ju_n10[:10],
    }
    (out_dir / "failure_cases_simpletom.json").write_text(json.dumps(st_dossier, indent=2, ensure_ascii=False), encoding="utf-8")

    fail_dt_oracle: list[dict[str, Any]] = []
    fail_dt_self: list[dict[str, Any]] = []
    fail_td_oracle_but_dt_ok: list[dict[str, Any]] = []
    for (sid, task), cmap in sorted(st_idx.items()):
        if task not in ("behavior", "judgment"):
            continue
        dt_or = cmap.get(("default_thinking", "oracle_reminder"))
        dt_sr = cmap.get(("default_thinking", "self_reminder"))
        td_or = cmap.get(("thinking_disabled", "oracle_reminder"))
        if dt_or and not (dt_or.get("parsed") or {}).get("is_correct"):
            fail_dt_oracle.append(_compact_st(sid, task, ("default_thinking", "oracle_reminder")))
        if dt_sr and not (dt_sr.get("parsed") or {}).get("is_correct"):
            fail_dt_self.append(_compact_st(sid, task, ("default_thinking", "self_reminder")))
        if td_or and dt_or and (not (td_or.get("parsed") or {}).get("is_correct")) and (dt_or.get("parsed") or {}).get("is_correct"):
            fail_td_oracle_but_dt_ok.append(_compact_st(sid, task, ("thinking_disabled", "oracle_reminder")))

    rng.shuffle(fail_td_oracle_but_dt_ok)
    post_int_dossier = {
        "total_fail_default_oracle_reminder": len(fail_dt_oracle),
        "fail_default_oracle_reminder_samples": fail_dt_oracle[:30],
        "total_fail_default_self_reminder": len(fail_dt_self),
        "fail_default_self_reminder_samples": fail_dt_self[:30],
        "total_fail_disabled_oracle_where_default_oracle_ok": len(fail_td_oracle_but_dt_ok),
        "fail_disabled_oracle_where_default_oracle_ok_samples": fail_td_oracle_but_dt_ok[:20],
    }
    (out_dir / "failure_cases_post_intervention.json").write_text(json.dumps(post_int_dossier, indent=2, ensure_ascii=False), encoding="utf-8")

    gold_av = {}
    av_json = root / "external" / "Avalon-ToM-Bench" / "data" / "avalon_tom.json"
    if av_json.exists():
        for it in json.loads(av_json.read_text(encoding="utf-8")):
            gold_av[it["id"]] = it
    av_idx: dict[str, dict[tuple[str, str], dict[str, Any]]] = defaultdict(dict)
    for r in av_recs:
        if r["task"] != "rules":
            av_idx[r["sample_id"]][(r["condition"], r["prompt_mode"])] = r

    av_persistent: list[dict[str, Any]] = []
    av_strip_flips: list[dict[str, Any]] = []
    for sid, cmap in sorted(av_idx.items()):
        dt = cmap.get(("default_thinking", "main"))
        em = cmap.get(("effort_max", "main"))
        st_strip = cmap.get(("default_thinking", "abl_gt_strip"))
        if not dt:
            continue
        item_gold = gold_av.get(sid, {})

        def _pack(focus: dict[str, Any], tag: str) -> dict[str, Any]:
            return {
                "sample_id": sid,
                "split": focus["task"],
                "ability": (focus.get("metadata") or {}).get("ability"),
                "tag": tag,
                "gold_answer": focus["gold_answer"],
                "gold_reasoning": item_gold.get("reasoning"),
                "fact": item_gold.get("fact"),
                "fact_povonly": item_gold.get("fact_povonly"),
                "history": item_gold.get("history"),
                "question": item_gold.get("question"),
                "focus_predicted": (focus.get("parsed") or {}).get("predicted"),
                "focus_parse_status": (focus.get("parsed") or {}).get("parse_status"),
                "focus_finish_reason": (focus.get("llm") or {}).get("finish_reason"),
                "focus_content": ((focus.get("llm") or {}).get("content") or "")[:1200],
                "focus_reasoning_excerpt": ((focus.get("llm") or {}).get("reasoning_content") or "")[:1500],
                "cross_condition_outcomes": {
                    f"{c}:{m}": {
                        "pred": (x.get("parsed") or {}).get("predicted"),
                        "ok": (x.get("parsed") or {}).get("is_correct"),
                        "status": (x.get("parsed") or {}).get("parse_status"),
                        "finish": (x.get("llm") or {}).get("finish_reason"),
                        "reason_tok": (x.get("llm") or {}).get("reasoning_tokens"),
                    }
                    for (c, m), x in sorted(cmap.items())
                },
            }

        if em and (not (dt.get("parsed") or {}).get("is_correct")) and (not (em.get("parsed") or {}).get("is_correct")):
            av_persistent.append(_pack(dt, "persistent_default_and_max"))
        if st_strip and bool((dt.get("parsed") or {}).get("is_correct")) != bool((st_strip.get("parsed") or {}).get("is_correct")):
            av_strip_flips.append(_pack(st_strip, "main_vs_abl_gt_strip_flip"))

    by_sp = defaultdict(list)
    for x in av_persistent:
        by_sp[x["split"]].append(x)
    selected_av: list[dict[str, Any]] = []
    for sp in ("merlin_percival_morgana", "lady_of_lake", "switching_suspicion", "evil_protocol"):
        selected_av.extend(by_sp[sp][:7])
    av_dossier = {
        "total_persistent_default_and_max": len(av_persistent),
        "persistent_by_split": {k: len(v) for k, v in by_sp.items()},
        "persistent_samples": selected_av[:25],
        "total_main_vs_strip_flips": len(av_strip_flips),
        "strip_flip_samples": av_strip_flips[:10],
    }
    (out_dir / "failure_cases_avalon.json").write_text(json.dumps(av_dossier, indent=2, ensure_ascii=False), encoding="utf-8")

    return {
        "simpletom_persistent_n10": len(persistent_n10),
        "simpletom_fail_default_oracle": len(fail_dt_oracle),
        "simpletom_fail_default_self": len(fail_dt_self),
        "avalon_persistent_default_max": len(av_persistent),
    }


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def build_digest_md(
    st_res: dict[str, Any],
    st_csv: list[dict[str, Any]],
    av_res: dict[str, Any],
    av_csv: list[dict[str, Any]],
    tb_res: dict[str, Any],
    stab_res: dict[str, Any],
    dossier_counts: dict[str, int],
) -> str:
    lines = ["# Full Phase 3 Analysis Digest", ""]
    lines.append("## 1. SimpleToM Summary (Full N=1,147 + Tagged Exploratory N=100)")
    lines.append("")
    lines.append("| Scope | Condition | Mode | N | MS Acc | BP Acc | JU Acc | Gap(MS-BP) | G_BP [95% CI] (N10/Den) | Gap(MS-JU) | G_JU [95% CI] (N10/Den) | Trunc | Mean ReasonTok |")
    lines.append("|---|---|---|---:|---:|---:|---:|---:|---|---:|---|---:|---:|")
    for r in st_csv:
        def _p(v: Any) -> str:
            return f"{v*100:.1f}%" if v is not None else "—"
        gbp = f"{r['G_bp']*100:.1f}% [{r['G_bp_ci_lo']*100:.1f},{r['G_bp_ci_hi']*100:.1f}] ({r['G_bp_n10']}/{r['G_bp_denom']})" if r["G_bp"] is not None else "—"
        gju = f"{r['G_ju']*100:.1f}% [{r['G_ju_ci_lo']*100:.1f},{r['G_ju_ci_hi']*100:.1f}] ({r['G_ju_n10']}/{r['G_ju_denom']})" if r["G_ju"] is not None else "—"
        g1 = f"{r['gap_ms_bp']*100:+.1f}pp" if r["gap_ms_bp"] is not None else "—"
        g2 = f"{r['gap_ms_ju']*100:+.1f}pp" if r["gap_ms_ju"] is not None else "—"
        lines.append(
            f"| {r['scope']} | {r['condition']} | {r['prompt_mode']} | {r['n']} | {_p(r['ms_acc'])} | {_p(r['bp_acc'])} | {_p(r['ju_acc'])} | "
            f"{g1} | {gbp} | {g2} | {gju} | {r['truncated_length']} | {r['mean_reason_tok']:.1f} |"
        )

    lines.extend(["", "### SimpleToM Paired Comparisons (Full N=1,147)", ""])
    for k, v in st_res.get("paired_comparisons", {}).items():
        ba = v["behavior_all"]
        ja = v["judgment_all"]
        bc = v.get("behavior_common_ms") or {}
        jc = v.get("judgment_common_ms") or {}
        lines.append(
            f"- **{k}**: BP Δ={ba['delta_pp']:+.2f}pp (p={ba['mcnemar_p']:.3g}, h={ba['cohens_h']:+.3f}, common-MS G: {bc.get('G_A',0)*100:.1f}%->{bc.get('G_B',0)*100:.1f}%, n={bc.get('n_common_ms_correct')}); "
            f"JU Δ={ja['delta_pp']:+.2f}pp (p={ja['mcnemar_p']:.3g}, h={ja['cohens_h']:+.3f}, common-MS G: {jc.get('G_A',0)*100:.1f}%->{jc.get('G_B',0)*100:.1f}%, n={jc.get('n_common_ms_correct')})"
        )

    lines.extend(["", "## 2. Avalon-ToM-Bench Summary (Full Rules=34, ToM=408)", ""])
    lines.append("| Condition | Mode | Rules(34) | PT(68) | SS(140) | IA(60) | TC(140) | Avg Cell Acc | Avg Macro-F1 | Pooled Acc [Cluster CI] | Yes Bias | ParseFail | Trunc | Mean/Med ReasonTok |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|")
    for r in av_csv:
        def _p(v: Any) -> str:
            return f"{v*100:.1f}%" if v is not None else "—"
        pci = f"{r['pooled_tom_acc']*100:.1f}% [{r['pooled_ci_lo']*100:.1f},{r['pooled_ci_hi']*100:.1f}]" if r["pooled_tom_acc"] is not None else "—"
        bias = f"{r['yes_bias_pp']:+.1f}pp" if r["yes_bias_pp"] is not None else "—"
        lines.append(
            f"| {r['condition']} | {r['prompt_mode']} | {_p(r['rules_acc'])} | {_p(r['pt_acc'])} | {_p(r['ss_acc'])} | {_p(r['ia_acc'])} | {_p(r['tc_acc'])} | "
            f"{_p(r['avg_cell_acc'])} | {_p(r['avg_cell_macro_f1'])} | {pci} | {bias} | {_p(r['parse_fail_rate'])} | {r['truncated_length']} | {r['mean_reason_tok']:.0f} / {r['median_reason_tok']:.0f} |"
        )

    lines.extend(["", "### Avalon Paired Churn & McNemar Comparisons (ToM N=408)", ""])
    for k, v in av_res.get("paired_comparisons", {}).items():
        lines.append(
            f"- **{k}**: Δ={v['delta_pp']:+.2f}pp (p={v['mcnemar_p']:.3g}, h={v['cohens_h']:+.3f}), "
            f"fixed={v['fixed_a_wrong_b_right']}, broken={v['broken_a_right_b_wrong']}, churn={v['churn_rate']*100:.1f}%"
        )

    lines.extend(["", "## 3. Auxiliary ToMBench English Subset (N=340)", ""])
    for cond, data in tb_res.get("by_condition", {}).items():
        s = data["summary"]
        lines.append(
            f"- **{cond}**: Overall Acc = **{s['strict_acc']*100:.1f}%** ({s['correct']}/{s['n']}, 95% CI [{s['strict_ci95'][0]*100:.1f}%, {s['strict_ci95'][1]*100:.1f}%]), "
            f"ParseFail={s['parse_fail_rate']*100:.1f}%, Mean ReasonTok={s.get('mean_reasoning_tokens') or 0:.1f}"
        )
        for t, ts in data["by_task"].items():
            lines.append(f"  - {t} (n={ts['n']}): {ts['strict_acc']*100:.1f}%")
    if tb_res.get("paired_comparisons", {}).get("disabled_vs_default"):
        c = tb_res["paired_comparisons"]["disabled_vs_default"]
        lines.append(f"- **McNemar (disabled vs default)**: Δ={c['delta_pp']:+.2f}pp, p={c['mcnemar_p']:.3g}, fixed={c['fixed_a_wrong_b_right']}, broken={c['broken_a_right_b_wrong']}")

    lines.extend(["", "## 4. Stability Repeat Check (3 Repeats on Failure Items)", ""])
    if stab_res.get("exists"):
        for gname, g in stab_res["groups"].items():
            lines.append(
                f"- **{gname}** (n={g['n_items']}): hist={g['correct_count_histogram']}, "
                f"persistent 0/3 wrong={g['persistent_wrong_rate']*100:.1f}%, flipped={g['flipped_rate']*100:.1f}%, "
                f"mean pairwise agreement={g['mean_pairwise_agreement']*100:.1f}%"
            )

    lines.extend(["", "## 5. Exported Failure-Case Dossier Counts", ""])
    for k, v in dossier_counts.items():
        lines.append(f"- `{k}`: **{v}**")

    return "\n".join(lines) + "\n"


def main() -> None:
    root = configure_workspace_env()
    out_dir = root / "results" / "analysis"
    out_dir.mkdir(parents=True, exist_ok=True)

    st_res, st_csv, st_scen = analyze_simpletom(root)
    av_res, av_csv = analyze_avalon(root)
    tb_res, tb_csv = analyze_tombench(root)
    stab_res = analyze_stability(root)
    dossier_counts = export_failure_dossiers(root, out_dir)

    (out_dir / "simpletom_metrics.json").write_text(json.dumps(st_res, indent=2, ensure_ascii=False), encoding="utf-8")
    _write_csv(out_dir / "simpletom_summary.csv", st_csv)
    _write_csv(out_dir / "simpletom_by_scenario.csv", st_scen)

    (out_dir / "avalon_metrics.json").write_text(json.dumps(av_res, indent=2, ensure_ascii=False), encoding="utf-8")
    _write_csv(out_dir / "avalon_summary.csv", av_csv)

    (out_dir / "tombench_metrics.json").write_text(json.dumps(tb_res, indent=2, ensure_ascii=False), encoding="utf-8")
    _write_csv(out_dir / "tombench_summary.csv", tb_csv)

    (out_dir / "stability_metrics.json").write_text(json.dumps(stab_res, indent=2, ensure_ascii=False), encoding="utf-8")

    digest = build_digest_md(st_res, st_csv, av_res, av_csv, tb_res, stab_res, dossier_counts)
    (out_dir / "FULL_ANALYSIS_DIGEST.md").write_text(digest, encoding="utf-8")
    print(f"Wrote full analysis tables, dossiers, and digest to {out_dir}")


if __name__ == "__main__":
    main()
