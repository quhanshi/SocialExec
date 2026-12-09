"""Summarize smoke test, exploratory SimpleToM/Avalon runs, and Phase 3 token projections."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np

from socialrsi.env import configure_workspace_env
from socialrsi.metrics import (
    avalon_binary_metrics,
    common_correct_conditional_comparison,
    paired_conditional_gap,
    summarize_records,
)
from socialrsi.storage import ResultStore


def _token_stats(records: list[dict[str, Any]]) -> dict[str, Any]:
    rt = [r["llm"]["reasoning_tokens"] for r in records if (r.get("llm") or {}).get("reasoning_tokens") is not None]
    ct = [r["llm"]["completion_tokens"] for r in records if (r.get("llm") or {}).get("completion_tokens") is not None]
    pt = [r["llm"]["prompt_tokens"] for r in records if (r.get("llm") or {}).get("prompt_tokens") is not None]
    trunc = sum(1 for r in records if (r.get("llm") or {}).get("finish_reason") == "length")
    errs = sum(1 for r in records if not (r.get("llm") or {}).get("ok"))

    def _dist(vals: list[int | float]) -> dict[str, float] | None:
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
        }

    return {
        "prompt_tokens": _dist(pt),
        "completion_tokens": _dist(ct),
        "reasoning_tokens": _dist(rt),
        "truncated_length_count": trunc,
        "api_error_count": errs,
    }


def summarize_smoke_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"exists": False}
    recs = ResultStore(path).all_records()
    groups: dict[tuple[str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in recs:
        groups[(r["condition"], r["benchmark"], r["prompt_mode"], r["task"])].append(r)
    out = {}
    for (cond, bench, mode, task), grp in sorted(groups.items()):
        key = f"{cond} | {bench}:{mode} | {task}"
        out[key] = avalon_binary_metrics(grp) if bench == "avalon" else summarize_records(grp)
    return {
        "exists": True,
        "total_records": len(recs),
        "api_errors": sum(1 for r in recs if not (r.get("llm") or {}).get("ok")),
        "parse_failures": sum(1 for r in recs if (r.get("parsed") or {}).get("parse_status") != "ok"),
        "truncated_length": sum(1 for r in recs if (r.get("llm") or {}).get("finish_reason") == "length"),
        "groups": out,
    }


def summarize_simpletom_exploratory(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"exists": False}
    recs = ResultStore(path).all_records()
    by_cp: dict[tuple[str, str], dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for r in recs:
        by_cp[(r["condition"], r["prompt_mode"])][r["task"]].append(r)

    rows: list[dict[str, Any]] = []
    for (cond, mode), task_map in sorted(by_cp.items()):
        # Use baseline mental_state for the same condition when intervention only ran behavior+judgment
        ms_recs = task_map.get("mental_state") or by_cp[(cond, "baseline")].get("mental_state", [])
        bp_recs = task_map.get("behavior", [])
        ju_recs = task_map.get("judgment", [])

        ms_sum = summarize_records(ms_recs) if ms_recs else {}
        bp_sum = summarize_records(bp_recs) if bp_recs else {}
        ju_sum = summarize_records(ju_recs) if ju_recs else {}
        gap_bp = paired_conditional_gap(ms_recs, bp_recs) if (ms_recs and bp_recs) else {}
        gap_ju = paired_conditional_gap(ms_recs, ju_recs) if (ms_recs and ju_recs) else {}
        all_mode_recs = (task_map.get("mental_state", []) or []) + bp_recs + ju_recs
        tok = _token_stats(all_mode_recs)

        rows.append(
            {
                "condition": cond,
                "prompt_mode": mode,
                "ms_source": "self" if task_map.get("mental_state") else "baseline",
                "ms_acc": ms_sum.get("strict_acc"),
                "bp_acc": bp_sum.get("strict_acc"),
                "ju_acc": ju_sum.get("strict_acc"),
                "ms_parse_fail": ms_sum.get("parse_fail_rate"),
                "bp_parse_fail": bp_sum.get("parse_fail_rate"),
                "ju_parse_fail": ju_sum.get("parse_fail_rate"),
                "gap_bp": gap_bp,
                "gap_ju": gap_ju,
                "tokens": tok,
            }
        )

    # Common-correct subset comparisons across reasoning budgets vs thinking_disabled
    budget_conds = ["effort_low", "default_thinking", "effort_max"]
    common_comparisons: dict[str, Any] = {}
    base_ms = by_cp[("thinking_disabled", "baseline")].get("mental_state", [])
    base_bp = by_cp[("thinking_disabled", "baseline")].get("behavior", [])
    base_ju = by_cp[("thinking_disabled", "baseline")].get("judgment", [])
    if base_ms and base_bp and base_ju:
        for c in budget_conds:
            c_ms = by_cp[(c, "baseline")].get("mental_state", [])
            c_bp = by_cp[(c, "baseline")].get("behavior", [])
            c_ju = by_cp[(c, "baseline")].get("judgment", [])
            if c_ms and c_bp and c_ju:
                common_comparisons[f"thinking_disabled_vs_{c}"] = {
                    "behavior": common_correct_conditional_comparison(base_ms, base_bp, c_ms, c_bp),
                    "judgment": common_correct_conditional_comparison(base_ms, base_ju, c_ms, c_ju),
                }

    return {
        "exists": True,
        "total_records": len(recs),
        "rows": rows,
        "common_correct_comparisons": common_comparisons,
    }


def summarize_avalon_exploratory(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"exists": False}
    recs = ResultStore(path).all_records()
    by_cp: dict[tuple[str, str], dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for r in recs:
        by_cp[(r["condition"], r["prompt_mode"])][r["task"]].append(r)

    tom_splits = ["merlin_percival_morgana", "lady_of_lake", "switching_suspicion", "evil_protocol"]
    rows: list[dict[str, Any]] = []
    for (cond, mode), task_map in sorted(by_cp.items()):
        rules_recs = task_map.get("rules", [])
        rules_m = avalon_binary_metrics(rules_recs) if rules_recs else None
        split_m = {sp: avalon_binary_metrics(task_map[sp]) for sp in tom_splits if sp in task_map}
        tom_all = [r for sp in tom_splits for r in task_map.get(sp, [])]
        tom_m = avalon_binary_metrics(tom_all) if tom_all else None
        avg_cell_acc = float(np.mean([m["strict_acc"] for m in split_m.values()])) if split_m else None
        avg_cell_f1 = float(np.mean([m["macro_f1"] for m in split_m.values()])) if split_m else None
        all_recs = rules_recs + tom_all
        rows.append(
            {
                "condition": cond,
                "prompt_mode": mode,
                "rules": rules_m,
                "splits": split_m,
                "tom_pooled": tom_m,
                "avg_cell_acc": avg_cell_acc,
                "avg_cell_macro_f1": avg_cell_f1,
                "tokens": _token_stats(all_recs),
            }
        )
    return {"exists": True, "total_records": len(recs), "rows": rows}


def project_phase3_tokens(st_sum: dict[str, Any], av_sum: dict[str, Any]) -> dict[str, Any]:
    """Project Phase 3 full-scale call counts & tokens using observed exploratory means."""
    st_means: dict[str, tuple[float, float, float]] = {}
    for row in st_sum.get("rows", []):
        key = f"{row['condition']}:{row['prompt_mode']}"
        pt = (row["tokens"].get("prompt_tokens") or {}).get("mean") or 120.0
        ct = (row["tokens"].get("completion_tokens") or {}).get("mean") or 300.0
        rt = (row["tokens"].get("reasoning_tokens") or {}).get("mean") or 0.0
        st_means[key] = (pt, ct, rt)

    av_means: dict[str, tuple[float, float, float]] = {}
    for row in av_sum.get("rows", []):
        key = f"{row['condition']}:{row['prompt_mode']}"
        pt = (row["tokens"].get("prompt_tokens") or {}).get("mean") or 1300.0
        ct = (row["tokens"].get("completion_tokens") or {}).get("mean") or 800.0
        rt = (row["tokens"].get("reasoning_tokens") or {}).get("mean") or 0.0
        av_means[key] = (pt, ct, rt)

    def _est(calls: int, means: tuple[float, float, float]) -> dict[str, Any]:
        pt, ct, rt = means
        return {
            "calls": calls,
            "est_prompt_tokens": int(round(calls * pt)),
            "est_completion_tokens": int(round(calls * ct)),
            "est_reasoning_tokens": int(round(calls * rt)),
            "est_total_tokens": int(round(calls * (pt + ct))),
        }

    projections = {
        "simpletom_full_baseline_default_thinking_3441": _est(3441, st_means.get("default_thinking:baseline", (120, 350, 320))),
        "simpletom_full_baseline_thinking_disabled_3441": _est(3441, st_means.get("thinking_disabled:baseline", (95, 20, 0))),
        "simpletom_full_baseline_effort_max_3441": _est(3441, st_means.get("effort_max:baseline", (120, 500, 460))),
        "simpletom_full_intervention_2294_default_self_rem": _est(2294, st_means.get("default_thinking:self_reminder", (170, 350, 320))),
        "simpletom_full_intervention_2294_default_oracle": _est(2294, st_means.get("default_thinking:oracle_reminder", (170, 350, 320))),
        "simpletom_full_intervention_2294_default_cot_star": _est(2294, st_means.get("default_thinking:cot_star", (150, 500, 300))),
        "avalon_full_main_default_thinking_442": _est(442, av_means.get("default_thinking:main", (1300, 900, 850))),
        "avalon_full_main_thinking_disabled_442": _est(442, av_means.get("thinking_disabled:main", (1280, 180, 0))),
        "avalon_full_main_effort_max_442": _est(442, av_means.get("effort_max:main", (1300, 1200, 1150))),
        "avalon_full_abl_gt_strip_default_408": _est(408, av_means.get("default_thinking:abl_gt_strip", (1250, 900, 850))),
        "tombench_en_subset_340_default": _est(340, (250.0, 400.0, 350.0)),
    }
    return projections


def format_markdown(smoke: dict[str, Any], st: dict[str, Any], av: dict[str, Any], proj: dict[str, Any]) -> str:
    lines = ["# Phase 1 Smoke & Exploratory Summary", ""]
    lines.append("## 1. Smoke Test Summary")
    if smoke.get("exists"):
        lines.append(
            f"- Total records: **{smoke['total_records']}**, API errors: **{smoke['api_errors']}**, "
            f"Parse failures: **{smoke['parse_failures']}**, Length truncations: **{smoke['truncated_length']}**"
        )
        lines.append("")
        lines.append("| Group | N | Strict Acc | Parse Fail | Mean Reason Tok |")
        lines.append("|---|---:|---:|---:|---:|")
        for grp, m in smoke["groups"].items():
            rt = f"{m['mean_reasoning_tokens']:.1f}" if m.get("mean_reasoning_tokens") is not None else "—"
            lines.append(f"| {grp} | {m['n']} | {m['strict_acc']*100:.1f}% | {m['parse_fail_rate']*100:.1f}% | {rt} |")
    lines.append("")

    lines.append("## 2. SimpleToM Exploratory (N=100 paired scenarios)")
    if st.get("exists"):
        lines.append(
            "| Condition | Prompt Mode | MS Acc | BP Acc | JU Acc | Gap(MS-BP) | G_BP [95% CI] (denom) | Gap(MS-JU) | G_JU [95% CI] (denom) | ParseFail(BP/JU) | ReasonTok (mean / med [IQR]) | Trunc |"
        )
        lines.append("|---|---|---:|---:|---:|---:|---|---:|---|---|---|---:|")
        for r in st["rows"]:
            ms_s = f"{r['ms_acc']*100:.1f}%" if r["ms_acc"] is not None else "—"
            bp_s = f"{r['bp_acc']*100:.1f}%" if r["bp_acc"] is not None else "—"
            ju_s = f"{r['ju_acc']*100:.1f}%" if r["ju_acc"] is not None else "—"
            gbp = r["gap_bp"]
            gju = r["gap_ju"]
            gbp_diff = f"{gbp['explicit_to_applied_gap']*100:+.1f}pp" if gbp else "—"
            gju_diff = f"{gju['explicit_to_applied_gap']*100:+.1f}pp" if gju else "—"
            gbp_c = (
                f"{gbp['conditional_gap_G']*100:.1f}% [{gbp['conditional_gap_wilson_ci95'][0]*100:.1f},{gbp['conditional_gap_wilson_ci95'][1]*100:.1f}] ({gbp['N10']}/{gbp['cond_denom']})"
                if gbp and gbp.get("cond_denom")
                else "—"
            )
            gju_c = (
                f"{gju['conditional_gap_G']*100:.1f}% [{gju['conditional_gap_wilson_ci95'][0]*100:.1f},{gju['conditional_gap_wilson_ci95'][1]*100:.1f}] ({gju['N10']}/{gju['cond_denom']})"
                if gju and gju.get("cond_denom")
                else "—"
            )
            pf = f"{(r['bp_parse_fail'] or 0)*100:.1f}% / {(r['ju_parse_fail'] or 0)*100:.1f}%"
            rt_d = r["tokens"].get("reasoning_tokens")
            rt_s = f"{rt_d['mean']:.0f} / {rt_d['median']:.0f} [{rt_d['p25']:.0f},{rt_d['p75']:.0f}]" if rt_d else "0"
            lines.append(
                f"| {r['condition']} | {r['prompt_mode']} | {ms_s} | {bp_s} | {ju_s} | "
                f"{gbp_diff} | {gbp_c} | {gju_diff} | {gju_c} | {pf} | {rt_s} | {r['tokens']['truncated_length_count']} |"
            )

        if st.get("common_correct_comparisons"):
            lines.append("")
            lines.append("### Common-Correct Subset Comparisons vs `thinking_disabled`")
            lines.append("")
            for name, comp in st["common_correct_comparisons"].items():
                b = comp["behavior"]
                j = comp["judgment"]
                lines.append(
                    f"- **{name}**: Behavior (n_common_ms={b.get('n_common_ms_correct')}): "
                    f"G_disabled={b.get('G_A',0)*100:.1f}% -> G_think={b.get('G_B',0)*100:.1f}% "
                    f"(McNemar p={b.get('mcnemar_app_A_vs_B',{}).get('p_value', 1.0):.4g}); "
                    f"Judgment (n_common_ms={j.get('n_common_ms_correct')}): "
                    f"G_disabled={j.get('G_A',0)*100:.1f}% -> G_think={j.get('G_B',0)*100:.1f}% "
                    f"(McNemar p={j.get('mcnemar_app_A_vs_B',{}).get('p_value', 1.0):.4g})"
                )
    lines.append("")

    lines.append("## 3. Avalon-ToM-Bench Exploratory (Rules=34, ToM=100)")
    if av.get("exists"):
        lines.append(
            "| Condition | Mode | Rules(34) | PT(25) | SS(25) | IA(25) | TC(25) | Avg ToM Acc | Avg Macro-F1 | Yes Bias | ParseFail | ReasonTok (mean/med) | Trunc |"
        )
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|")
        for r in av["rows"]:
            ru = f"{r['rules']['strict_acc']*100:.1f}%" if r["rules"] else "—"
            sp = r["splits"]
            def _sp(k: str) -> str:
                return f"{sp[k]['strict_acc']*100:.1f}%" if k in sp else "—"
            avg_a = f"{r['avg_cell_acc']*100:.1f}%" if r["avg_cell_acc"] is not None else "—"
            avg_f = f"{r['avg_cell_macro_f1']*100:.1f}%" if r["avg_cell_macro_f1"] is not None else "—"
            tp = r["tom_pooled"]
            bias = f"{tp['bias_pp']:+.1f}pp" if tp else "—"
            pf = f"{tp['parse_fail_rate']*100:.1f}%" if tp else "—"
            rt_d = r["tokens"].get("reasoning_tokens")
            rt_s = f"{rt_d['mean']:.0f} / {rt_d['median']:.0f}" if rt_d else "0"
            lines.append(
                f"| {r['condition']} | {r['prompt_mode']} | {ru} | "
                f"{_sp('merlin_percival_morgana')} | {_sp('lady_of_lake')} | {_sp('switching_suspicion')} | {_sp('evil_protocol')} | "
                f"{avg_a} | {avg_f} | {bias} | {pf} | {rt_s} | {r['tokens']['truncated_length_count']} |"
            )
    lines.append("")

    lines.append("## 4. Phase 3 Full-Scale Call & Token Projections")
    lines.append("")
    lines.append("| Run Slice | Calls | Est Prompt Tok | Est Compl Tok | Est Reason Tok | Est Total Tok |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    for k, v in proj.items():
        lines.append(
            f"| {k} | {v['calls']} | {v['est_prompt_tokens']:,} | {v['est_completion_tokens']:,} | "
            f"{v['est_reasoning_tokens']:,} | {v['est_total_tokens']:,} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    root = configure_workspace_env()
    raw_dir = root / "results" / "raw"
    out_dir = root / "results" / "probes"
    out_dir.mkdir(parents=True, exist_ok=True)

    smoke = summarize_smoke_file(raw_dir / "smoke_test.jsonl")
    st = summarize_simpletom_exploratory(raw_dir / "exploratory_simpletom.jsonl")
    av = summarize_avalon_exploratory(raw_dir / "exploratory_avalon.jsonl")
    proj = project_phase3_tokens(st, av)

    payload = {"smoke": smoke, "simpletom_exploratory": st, "avalon_exploratory": av, "phase3_projections": proj}
    (out_dir / "exploratory_summary.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    md = format_markdown(smoke, st, av, proj)
    (out_dir / "exploratory_summary.md").write_text(md, encoding="utf-8")
    print(f"Wrote exploratory summary to {out_dir / 'exploratory_summary.md'}")


if __name__ == "__main__":
    main()
