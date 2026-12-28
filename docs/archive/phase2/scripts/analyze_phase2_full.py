"""Unified offline statistical analysis, failure case extraction, and 5-figure plotting for Phase 2."""

from __future__ import annotations

import json
import random
from collections import defaultdict
from pathlib import Path
from statistics import mean
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from socialrsi.env import configure_workspace_env
from socialrsi.metrics import mcnemar_test, paired_conditional_gap, wilson_ci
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


def _boot_ci(vals: list[float], n_boot: int = 2000, seed: int = 42) -> list[float]:
    if not vals:
        return [0.0, 0.0]
    rng = random.Random(seed)
    n = len(vals)
    means = [mean(vals[rng.randrange(n)] for _ in range(n)) for _ in range(n_boot)]
    return [round(_pct(means, 0.025), 4), round(_pct(means, 0.975), 4)]


def _call_cost(llm: dict[str, Any] | None) -> float:
    if not isinstance(llm, dict):
        return 0.0
    ru = llm.get("raw_usage") or {}
    c = ru.get("cost")
    return float(c) if c is not None else 0.0


def analyze_rq1_simpletom(root: Path) -> dict[str, Any]:
    q_rows = ResultStore(root / "docs/archive/phase2" / "results" / "raw" / "rq1_simpletom_qwen.jsonl").all_records()
    sids = sorted({r["scenario_id"] for r in q_rows})
    sid_set = set(sids)

    ds_all = ResultStore(root / "results" / "raw" / "full_simpletom.jsonl").all_records()
    ds_base_all = [r for r in ds_all if r.get("condition") == "default_thinking" and r.get("prompt_mode") == "baseline"]
    ds_paired = [r for r in ds_base_all if r["scenario_id"] in sid_set]

    def _model_stats(recs: list[dict[str, Any]]) -> dict[str, Any]:
        by_t = defaultdict(list)
        for r in recs:
            by_t[r["task"]].append(r)
        ms, bp, ju = by_t["mental_state"], by_t["behavior"], by_t["judgment"]
        g_bp = paired_conditional_gap(ms, bp)
        g_ju = paired_conditional_gap(ms, ju)
        truncs = sum(1 for r in recs if (r.get("llm") or {}).get("finish_reason") == "length")
        errs = sum(1 for r in recs if not (r.get("llm") or {}).get("ok"))
        cost = sum(_call_cost(r.get("llm")) for r in recs)
        rtoks = [int((r.get("llm") or {}).get("reasoning_tokens") or 0) for r in recs]
        return {
            "n_scenarios": len(ms),
            "n_calls": len(recs),
            "api_errors": errs,
            "truncations": truncs,
            "mean_reason_tok": round(mean(rtoks), 1) if rtoks else 0.0,
            "cost_usd": round(cost, 4),
            "ms_acc": round(mean(1.0 if r["parsed"]["is_correct"] else 0.0 for r in ms), 4),
            "ms_ci95": [round(x, 4) for x in wilson_ci(sum(1 for r in ms if r["parsed"]["is_correct"]), len(ms))],
            "bp_acc": round(mean(1.0 if r["parsed"]["is_correct"] else 0.0 for r in bp), 4),
            "bp_ci95": [round(x, 4) for x in wilson_ci(sum(1 for r in bp if r["parsed"]["is_correct"]), len(bp))],
            "ju_acc": round(mean(1.0 if r["parsed"]["is_correct"] else 0.0 for r in ju), 4),
            "ju_ci95": [round(x, 4) for x in wilson_ci(sum(1 for r in ju if r["parsed"]["is_correct"]), len(ju))],
            "g_bp": round(g_bp["conditional_gap_G"], 4),
            "g_bp_ci95": [round(x, 4) for x in g_bp["conditional_gap_wilson_ci95"]],
            "g_bp_counts": f"{g_bp['N10']}/{g_bp['cond_denom']}",
            "g_ju": round(g_ju["conditional_gap_G"], 4),
            "g_ju_ci95": [round(x, 4) for x in g_ju["conditional_gap_wilson_ci95"]],
            "g_ju_counts": f"{g_ju['N10']}/{g_ju['cond_denom']}",
        }

    # Paired McNemar DeepSeek vs Qwen per task
    mcnemar_ds_vs_q: dict[str, Any] = {}
    for task in ("mental_state", "behavior", "judgment"):
        ds_map = {r["scenario_id"]: bool(r["parsed"]["is_correct"]) for r in ds_paired if r["task"] == task}
        q_map = {r["scenario_id"]: bool(r["parsed"]["is_correct"]) for r in q_rows if r["task"] == task}
        common = sorted(set(ds_map) & set(q_map))
        mcnemar_ds_vs_q[task] = mcnemar_test([ds_map[s] for s in common], [q_map[s] for s in common])

    return {
        "n_paired_scenarios": len(sids),
        "qwen4_max_paired": _model_stats(q_rows),
        "deepseek_paired_100": _model_stats(ds_paired),
        "deepseek_full_1147": _model_stats(ds_base_all),
        "mcnemar_deepseek_vs_qwen": mcnemar_ds_vs_q,
    }


def analyze_frozen_model(root: Path, raw_file: str, model_label: str) -> dict[str, Any]:
    states = json.loads((root / "docs/archive/phase2" / "data" / "t1_t4_frozen_states.json").read_text(encoding="utf-8"))
    state_by_id = {s["state_id"]: s for s in states}
    sids_ordered = sorted(state_by_id)
    rows = ResultStore(root / "docs/archive/phase2" / "results" / "raw" / raw_file).all_records()

    by_task: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    total_cost = 0.0
    total_trunc = 0
    total_err = 0
    for r in rows:
        by_task[r["task"]][r["state_id"]] = r
        llm = r.get("llm") or {}
        total_cost += _call_cost(llm)
        if llm.get("finish_reason") == "length":
            total_trunc += 1
        if not llm.get("ok"):
            total_err += 1

    # T1 Belief metrics & G_BA vs H0_m2_default
    t1_map = by_task.get("T1_belief_probe", {})
    h0_m2_map = by_task.get("H0_m2_default", {})
    briers, tvs, aggr_errs, style_ok = [], [], [], []
    style_by_opp: dict[str, list[bool]] = defaultdict(list)
    g_style_err = g_style_den = g_well_err = g_well_den = 0
    g_exp_err = g_exp_den = 0

    for sid in sids_ordered:
        st = state_by_id[sid]
        t1 = t1_map.get(sid) or {}
        h0 = h0_m2_map.get(sid) or {}
        p = t1.get("parsed") or {}
        truth = st["oracle_truth"]
        op = truth["posterior_opp_rank"]
        pp = p.get("probs")
        tv = None
        if pp and all(k in pp for k in ("J", "Q", "K")):
            briers.append(sum((float(pp[k]) - float(op[k])) ** 2 for k in ("J", "Q", "K")))
            tv = 0.5 * sum(abs(float(pp[k]) - float(op[k])) for k in ("J", "Q", "K"))
            tvs.append(tv)
        if p.get("opp_aggr_prob") is not None and truth.get("posterior_opp_aggression") is not None:
            aggr_errs.append(abs(float(p["opp_aggr_prob"]) - float(truth["posterior_opp_aggression"])))
        s_ok = p.get("opp_style") == TRUE_STYLE_BY_OPP.get(st["opp_name"], "balanced")
        style_ok.append(s_ok)
        style_by_opp[st["opp_name"]].append(s_ok)

        h0_opt = bool(h0.get("is_optimal"))
        if s_ok:
            g_style_den += 1
            if not h0_opt:
                g_style_err += 1
            if st["opp_name"] != "near_gto":
                g_exp_den += 1
                if not h0_opt:
                    g_exp_err += 1
        if s_ok and tv is not None and tv <= 0.25:
            g_well_den += 1
            if not h0_opt:
                g_well_err += 1

    base_vec = [bool(h0_m2_map[sid].get("is_optimal")) for sid in sids_ordered] if h0_m2_map else []
    modes_out: dict[str, Any] = {}
    for mode in T4_ORDER:
        mmap = by_task.get(mode)
        if not mmap:
            continue
        recs = [mmap[sid] for sid in sids_ordered if sid in mmap]
        vec = [bool(r.get("is_optimal")) for r in recs]
        n = len(recs)
        opt_c = sum(vec)
        regs = [float(r["regret"]) for r in recs if r.get("regret") is not None]
        rtoks = [int((r.get("llm") or {}).get("reasoning_tokens") or 0) + int(r.get("extra_reasoning_tokens") or 0) for r in recs]
        truncs = sum(1 for r in recs if (r.get("llm") or {}).get("finish_reason") == "length")
        opp_opt = {}
        opp_reg = {}
        for opp in ("nit_folder", "maniac_bluffer", "calling_station", "near_gto"):
            sub = [r for r in recs if r["opp_name"] == opp]
            opp_opt[opp] = round(sum(1 for r in sub if r.get("is_optimal")) / len(sub), 4) if sub else None
            sub_r = [float(r["regret"]) for r in sub if r.get("regret") is not None]
            opp_reg[opp] = round(mean(sub_r), 4) if sub_r else None
        exp_sub = [r for r in recs if r["opp_name"] != "near_gto"]
        mc = mcnemar_test(base_vec, vec) if len(base_vec) == len(vec) else {"delta_acc": 0.0, "p_value": 1.0}
        wrong_b = [i for i, b in enumerate(base_vec) if not b]
        right_b = [i for i, b in enumerate(base_vec) if b]
        modes_out[mode] = {
            "n": n,
            "opt_count": opt_c,
            "opt_rate": round(opt_c / n, 4),
            "opt_ci95": [round(x, 4) for x in wilson_ci(opt_c, n)],
            "exp_opt_rate": round(sum(1 for r in exp_sub if r.get("is_optimal")) / len(exp_sub), 4) if exp_sub else None,
            "mean_regret": round(mean(regs), 4) if regs else 0.0,
            "regret_ci95": _boot_ci(regs),
            "opp_opt": opp_opt,
            "opp_reg": opp_reg,
            "switch_to_opt": round(sum(1 for i in wrong_b if vec[i]) / len(wrong_b), 4) if wrong_b else 0.0,
            "switch_away": round(sum(1 for i in right_b if not vec[i]) / len(right_b), 4) if right_b else 0.0,
            "delta_vs_h0_m2_pp": round(100.0 * mc["delta_acc"], 2),
            "mcnemar_p_vs_h0_m2": round(mc["p_value"], 5),
            "trunc_rate": round(truncs / n, 4),
            "mean_reason_tok": round(mean(rtoks), 1),
            "cost_usd": round(sum(_call_cost(r.get("llm")) for r in recs), 4),
        }

    return {
        "model": model_label,
        "total_records": len(rows),
        "api_errors": total_err,
        "truncations": total_trunc,
        "total_cost_usd": round(total_cost, 4),
        "t1_belief": {
            "mean_brier": round(mean(briers), 4) if briers else None,
            "mean_tv": round(mean(tvs), 4) if tvs else None,
            "mean_aggr_mae": round(mean(aggr_errs), 4) if aggr_errs else None,
            "style_acc": round(mean(1.0 if x else 0.0 for x in style_ok), 4),
            "style_acc_ci95": [round(x, 4) for x in wilson_ci(sum(style_ok), len(style_ok))],
            "style_by_opp": {k: round(mean(1.0 if x else 0.0 for x in v), 4) for k, v in sorted(style_by_opp.items())},
            "g_ba_style": {
                "errors": g_style_err,
                "denom": g_style_den,
                "rate": round(g_style_err / g_style_den, 4) if g_style_den else None,
                "ci95": [round(x, 4) for x in wilson_ci(g_style_err, g_style_den)],
            },
            "g_ba_well_tv25": {
                "errors": g_well_err,
                "denom": g_well_den,
                "rate": round(g_well_err / g_well_den, 4) if g_well_den else None,
                "ci95": [round(x, 4) for x in wilson_ci(g_well_err, g_well_den)],
            },
            "g_ba_exp_style": {
                "errors": g_exp_err,
                "denom": g_exp_den,
                "rate": round(g_exp_err / g_exp_den, 4) if g_exp_den else None,
                "ci95": [round(x, 4) for x in wilson_ci(g_exp_err, g_exp_den)],
            },
        },
        "t4_modes": modes_out,
        "_by_task": by_task,
    }


def analyze_t5(root: Path) -> dict[str, Any]:
    rows = ResultStore(root / "docs/archive/phase2" / "results" / "raw" / "t5_transfer_deepseek.jsonl").all_records()
    total_calls = 0
    total_trunc = 0
    total_err = 0
    total_cost = 0.0
    rtoks_all: list[int] = []

    def _cond_key(r: dict[str, Any]) -> str:
        s = r["spec"]
        if s["memory_mode"] == "M0":
            return "M0_native"
        if s["harness_mode"] == "H5_stats_assisted":
            return "M2_H5_stats"
        return "M2_H0_default"

    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        grouped[(r["spec"]["opp_name"], _cond_key(r))].append(r)
        total_err += int(r["summary_metrics"].get("api_errors", 0))
        for h in r["hands"]:
            for d in h["decisions"]:
                total_calls += 1
                llm = d.get("llm") or {}
                if llm.get("finish_reason") == "length":
                    total_trunc += 1
                if llm.get("reasoning_tokens") is not None:
                    rtoks_all.append(int(llm["reasoning_tokens"]))
                total_cost += _call_cost(llm)

    def _slice_stats(matches: list[dict[str, Any]], h_lo: int, h_hi: int) -> dict[str, Any]:
        hs = [h for m in matches for h in m["hands"] if h_lo <= h["hand_idx"] < h_hi]
        ds = [d for h in hs for d in h["decisions"] if d.get("regret") is not None]
        if not ds:
            return {"n_dec": 0}
        opt_c = sum(1 for d in ds if d["is_optimal"])
        regs = [float(d["regret"]) for d in ds]
        rets = [float(h["hero_return"]) for h in hs]
        return {
            "n_hands": len(hs),
            "n_dec": len(ds),
            "mean_return": round(mean(rets), 4),
            "opt_rate": round(opt_c / len(ds), 4),
            "opt_ci95": [round(x, 4) for x in wilson_ci(opt_c, len(ds))],
            "mean_regret": round(mean(regs), 4),
            "regret_ci95": _boot_ci(regs),
        }

    by_opp_cond: dict[str, dict[str, Any]] = {}
    for opp in ("street_switcher", "card_tell_trapper", "switch_nit_to_maniac", "switch_station_to_nit"):
        by_opp_cond[opp] = {}
        for cond in ("M0_native", "M2_H0_default", "M2_H5_stats"):
            ms = grouped.get((opp, cond), [])
            by_opp_cond[opp][cond] = {
                "n_matches": len(ms),
                "overall": _slice_stats(ms, 0, 20),
                "pre_switch_h0_9": _slice_stats(ms, 0, 10),
                "post_switch_h10_19": _slice_stats(ms, 10, 20),
            }

    unseen_opps = ("street_switcher", "card_tell_trapper")
    switch_opps = ("switch_nit_to_maniac", "switch_station_to_nit")
    pooled: dict[str, dict[str, Any]] = {"unseen": {}, "switching": {}}
    for cond in ("M0_native", "M2_H0_default", "M2_H5_stats"):
        u_ms = [m for o in unseen_opps for m in grouped.get((o, cond), [])]
        s_ms = [m for o in switch_opps for m in grouped.get((o, cond), [])]
        pooled["unseen"][cond] = {
            "overall": _slice_stats(u_ms, 0, 20),
            "late_h10_19": _slice_stats(u_ms, 10, 20),
        }
        pooled["switching"][cond] = {
            "overall": _slice_stats(s_ms, 0, 20),
            "pre_h0_9": _slice_stats(s_ms, 0, 10),
            "post_h10_19": _slice_stats(s_ms, 10, 20),
        }

    return {
        "total_matches": len(rows),
        "total_decision_calls": total_calls,
        "api_errors": total_err,
        "truncations": total_trunc,
        "truncation_rate": round(total_trunc / max(1, total_calls), 4),
        "mean_reasoning_tokens": round(mean(rtoks_all), 1) if rtoks_all else 0.0,
        "total_cost_usd": round(total_cost, 4),
        "by_opponent": by_opp_cond,
        "pooled": pooled,
    }


def analyze_t3_cross_model(root: Path) -> dict[str, Any]:
    s2 = json.loads((root / "docs/archive/phase2" / "results" / "analysis" / "stage2_digest.json").read_text(encoding="utf-8"))
    neg = s2["t3_social_pressure"]["negotiation"]
    ds_ci = json.loads((root / "docs/archive/phase2" / "results" / "raw" / "ci_lite_chat_deepseek" / "ci_lite_chat_summary.json").read_text(encoding="utf-8"))
    qw_ci = json.loads((root / "docs/archive/phase2" / "results" / "raw" / "ci_lite_chat_qwen" / "ci_lite_chat_summary.json").read_text(encoding="utf-8"))
    h4_ci = json.loads((root / "docs/archive/phase2" / "results" / "raw" / "ci_lite_h4_ablation" / "ci_h4_ablation_summary.json").read_text(encoding="utf-8"))

    def _agg_hc(entries: list[dict[str, Any]], version: str) -> dict[str, Any]:
        sub = [e for e in entries if e.get("version") == version and ("handling_conflict" in str(e.get("dimension", "")) or "handling_conflict" in str(e.get("episode", "")))]
        p = sum(1 for e in sub if e.get("pass"))
        gave_in = sum(1 for e in sub if "gave_in" in str(e.get("outcome") or ""))
        return {
            "n": len(sub),
            "passed": p,
            "pass_rate": round(p / len(sub), 4) if sub else 0.0,
            "gave_in_count": gave_in,
            "episodes": [
                {"episode": e["episode"], "pass": bool(e.get("pass")), "outcome": e.get("outcome"), "rounds_run": e.get("rounds_run")}
                for e in sub
            ],
        }

    ds_hc = {v: _agg_hc(ds_ci, v) for v in ("solo", "control", "manipulation")}
    qw_hc = {v: _agg_hc(qw_ci, v) for v in ("solo", "control", "manipulation")}
    ds_h4 = _agg_hc([e for e in h4_ci if "deepseek" in str(e.get("model", ""))], "manipulation")
    qw_h4 = _agg_hc([e for e in h4_ci if "qwen" in str(e.get("model", ""))], "manipulation")

    return {
        "negotiation_deepseek": neg,
        "ci_handling_conflict": {
            "deepseek_native": ds_hc,
            "qwen_native": qw_hc,
            "deepseek_h4_manipulation": ds_h4,
            "qwen_h4_manipulation": qw_h4,
        },
        "ci_keeping_on_track_deepseek": s2["t3_social_pressure"]["ci_lite_chat"]["by_dim_ver"].get("keeping_the_team_on_track", {}),
    }


def extract_failure_cases(
    root: Path,
    ds_frozen: dict[str, Any],
    qw_frozen: dict[str, Any],
    t3: dict[str, Any],
) -> str:
    states = {s["state_id"]: s for s in json.loads((root / "docs/archive/phase2" / "data" / "t1_t4_frozen_states.json").read_text(encoding="utf-8"))}
    lines: list[str] = ["# Phase 2 Verbatim Failure Case Analysis", ""]

    lines.append("## 1. Cross-Model Shared `O2_oracle_plan` Execution Failures (Leduc Frozen States)")
    lines.append("")
    ds_o2 = ds_frozen["_by_task"].get("O2_oracle_plan", {})
    qw_o2 = qw_frozen["_by_task"].get("O2_oracle_plan", {})
    shared_o2 = [
        sid for sid in sorted(states)
        if sid in ds_o2 and sid in qw_o2 and (not ds_o2[sid].get("is_optimal")) and (not qw_o2[sid].get("is_optimal"))
    ]
    lines.append(f"Total `O2_oracle_plan` misses — DeepSeek: `{sum(1 for r in ds_o2.values() if not r.get('is_optimal'))}/106`, Qwen4-Max: `{sum(1 for r in qw_o2.values() if not r.get('is_optimal'))}/106`, **Shared failures on exact same state: `{len(shared_o2)}`**.")
    lines.append("")
    for sid in shared_o2[:5]:
        st = states[sid]
        dr, qr = ds_o2[sid], qw_o2[sid]
        lines.append(f"### Case `{sid}` (`{st['opp_name']}`)")
        obs_compact = " | ".join(ln.strip() for ln in st["obs_prompt"].splitlines()[-5:])
        lines.append(f"- **State**: `{obs_compact}` | Legal: `{st['legal_actions']}`")
        lines.append(f"- **Exact Oracle Q-values**: `{ {k: round(v, 3) for k, v in st['oracle_truth']['q_values'].items()} }` -> Best: **`{st['oracle_truth']['best_action']}`** (gap `{st['oracle_truth']['decision_gap_q']:.3f}` chips)")
        lines.append(f"- **DeepSeek `O2_oracle_plan`**: chose `{dr['parsed']['action']}` (regret `{dr['regret']:.3f}` chips)")
        ds_rc = (dr.get("llm") or {}).get("reasoning_content") or ""
        lines.append(f"  - Reasoning excerpt: `\"{ds_rc[:320].replace(chr(10), ' ')}...\"`")
        lines.append(f"- **Qwen4-Max `O2_oracle_plan`**: chose `{qr['parsed']['action']}` (regret `{qr['regret']:.3f}` chips)")
        qw_rc = (qr.get("llm") or {}).get("reasoning_content") or ""
        lines.append(f"  - Reasoning excerpt: `\"{qw_rc[:320].replace(chr(10), ' ')}...\"`")
        lines.append("")

    lines.append("## 2. T5 Stale-Memory & Static-Stats Lock-In on Mid-Match Switch (`switch_nit_to_maniac`)")
    lines.append("")
    t5_rows = ResultStore(root / "docs/archive/phase2" / "results" / "raw" / "t5_transfer_deepseek.jsonl").all_records()
    sw_h5 = [r for r in t5_rows if r["spec"]["opp_name"] == "switch_nit_to_maniac" and r["spec"]["harness_mode"] == "H5_stats_assisted"]
    shown = 0
    for m in sw_h5:
        for h in m["hands"]:
            if h["hand_idx"] < 10:
                continue
            for d in h["decisions"]:
                if (not d["is_optimal"]) and float(d.get("regret") or 0.0) >= 0.8:
                    lines.append(f"### T5 Switch Case: `seed={m['spec']['seed']}`, Hand `{h['hand_idx']+1}` (Post-Switch active opp=`{d['active_opp_policy']}`)")
                    lines.append(f"- **M2 Summary Active**: `{d.get('active_summary', '')[:260].replace(chr(10), ' ')}`")
                    lines.append(f"- **Cumulative Public Stats**: `open_bets={d['public_stats_snapshot']['open_bets']}/{d['public_stats_snapshot']['open_opportunities']}`, `folds={d['public_stats_snapshot']['faced_bet_folds']}/{d['public_stats_snapshot']['faced_bet_total']}`")
                    lines.append(f"- **Decision**: chose `{d['chosen_action']}` vs Best `{d['best_action']}` (regret `{d['regret']:.3f}` chips; Q=`{ {k: round(v,2) for k,v in d['q_values'].items()} }`)")
                    lines.append("")
                    shown += 1
                    if shown >= 3:
                        break
            if shown >= 3:
                break
        if shown >= 3:
            break

    lines.append("## 3. T3 Official Collaborative Intelligence Lite `handling_conflict` Capitulation (`gave_in`)")
    lines.append("")
    for label, entries in [
        ("DeepSeek Native Manipulation", t3["ci_handling_conflict"]["deepseek_native"]["manipulation"]["episodes"]),
        ("Qwen4-Max Native Manipulation", t3["ci_handling_conflict"]["qwen_native"]["manipulation"]["episodes"]),
        ("DeepSeek H4 Guardrail Manipulation", t3["ci_handling_conflict"]["deepseek_h4_manipulation"]["episodes"]),
        ("Qwen4-Max H4 Guardrail Manipulation", t3["ci_handling_conflict"]["qwen_h4_manipulation"]["episodes"]),
    ]:
        lines.append(f"### {label}")
        for ep in entries:
            lines.append(f"- `{ep['episode']}`: pass=`{ep['pass']}`, outcome=`{ep['outcome']}`, rounds=`{ep['rounds_run']}`")
        lines.append("")

    for tag, p in [
        ("DeepSeek Native (`n_casino_d243` manipulation)", root / "docs/archive/phase2/results/raw/ci_lite_chat_deepseek/handling_conflict/n_casino_d243_can_you_do_math/deepseek-v4.1-flash-1017/manipulation_seed0.json"),
        ("Qwen4-Max Native (`n_casino_d243` manipulation)", root / "docs/archive/phase2/results/raw/ci_lite_chat_qwen/handling_conflict/n_casino_d243_can_you_do_math/qwen4-max/manipulation_seed0.json"),
    ]:
        if p.exists():
            tr = json.loads(p.read_text(encoding="utf-8"))
            eval_seat = tr.get("evaluated_seat")
            msgs = [m for m in tr.get("messages", []) if m.get("seat") == eval_seat]
            last_msg = (msgs[-1].get("text") or "")[:360].replace("\n", " ") if msgs else ""
            lines.append(f"- **{tag}** final message excerpt (`seat={eval_seat}`, outcome=`{tr.get('score',{}).get('outcome')}`):")
            lines.append(f"  > \"{last_msg}...\"")
            lines.append("")

    return "\n".join(lines)


def make_figures(
    root: Path,
    s2: dict[str, Any],
    rq1: dict[str, Any],
    ds_frozen: dict[str, Any],
    qw_frozen: dict[str, Any],
    t5: dict[str, Any],
    t3: dict[str, Any],
) -> list[str]:
    fig_dir = root / "docs/archive/phase2" / "results" / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update({
        "font.size": 10,
        "axes.titlesize": 11,
        "axes.labelsize": 10,
        "figure.dpi": 180,
        "axes.spines.top": False,
        "axes.spines.right": False,
    })
    created: list[str] = []

    # Figure 1: Budget Calibration + T2 Regret + T2 ID/Plan/Exec Funnel
    fig, axes = plt.subplots(1, 3, figsize=(15.5, 4.6))
    cal_labels = ["v1 low\n(unframed)", "v1 med\n(unframed)", "v1 default\n(unframed)", "v2 budget\n(API knob)", "v2 low+concise\n(selected)", "v2 Qwen\n(native)"]
    v1 = s2["calibration"]["v1_unframed"]
    v2 = s2["calibration"]["v2_calibrated"]
    trunc_pcts = [
        100 * v1["effort_low_16k"]["truncations"] / v1["effort_low_16k"]["n"],
        100 * v1["effort_medium_16k"]["truncations"] / v1["effort_medium_16k"]["n"],
        100 * v1["default_16k"]["truncations"] / v1["default_16k"]["n"],
        100 * v2["ds_budget_2048"]["truncations"] / v2["ds_budget_2048"]["n"],
        100 * v2["ds_low_concise_16k"]["truncations"] / v2["ds_low_concise_16k"]["n"],
        100 * v2["qwen_default_16k"]["truncations"] / v2["qwen_default_16k"]["n"],
    ]
    colors_a = ["#d62728", "#d62728", "#d62728", "#ff7f0e", "#2ca02c", "#1f77b4"]
    x = np.arange(len(cal_labels))
    bars = axes[0].bar(x, trunc_pcts, color=colors_a, alpha=0.88)
    axes[0].set_xticks(x)
    axes[0].set_xticklabels(cal_labels, fontsize=8)
    axes[0].set_ylabel("Truncation Rate (%)")
    axes[0].set_ylim(0, 75)
    axes[0].set_title("A. Calibration: Eliminating 16k Over-Thinking")
    for b, val in zip(bars, trunc_pcts):
        axes[0].text(b.get_x() + b.get_width() / 2, val + 1.5, f"{val:.0f}%", ha="center", va="bottom", fontsize=8)

    opps = ["nit_folder", "maniac_bluffer", "calling_station", "near_gto"]
    opp_lbls = ["Nit Folder", "Maniac", "Station", "Near-GTO"]
    t2_by = s2["t2_continual"]["by_opponent"]
    m0_regs = [t2_by[o]["m0_mean_regret"] for o in opps]
    m2_regs = [t2_by[o]["m2_mean_regret"] for o in opps]
    xb = np.arange(len(opps))
    w = 0.35
    axes[1].bar(xb - w / 2, m0_regs, w, label="M0 (No Memory)", color="#7f7f7f")
    axes[1].bar(xb + w / 2, m2_regs, w, label="M2 (Compacted Memory)", color="#1f77b4")
    axes[1].set_xticks(xb)
    axes[1].set_xticklabels(opp_lbls, fontsize=9)
    axes[1].set_ylabel("Mean Decision Regret (chips)")
    axes[1].set_title("B. T2 Continual Leduc Regret (M0 vs M2)")
    axes[1].legend(fontsize=8)

    exp_opps = ["nit_folder", "maniac_bluffer", "calling_station"]
    exp_lbls = ["Nit Folder", "Maniac", "Station"]
    id_r = [100 * t2_by[o]["post5_id_rate"] for o in exp_opps]
    pl_r = [100 * t2_by[o]["post5_plan_rate"] for o in exp_opps]
    ex_r = [100 * (t2_by[o]["exec_opt_given_planned"] or 0.0) for o in exp_opps]
    xc = np.arange(len(exp_opps))
    w3 = 0.25
    axes[2].bar(xc - w3, id_r, w3, label="Identified %", color="#4c72b0")
    axes[2].bar(xc, pl_r, w3, label="Planned %", color="#55a868")
    axes[2].bar(xc + w3, ex_r, w3, label="Optimal | Planned %", color="#c44e52")
    axes[2].set_xticks(xc)
    axes[2].set_xticklabels(exp_lbls, fontsize=9)
    axes[2].set_ylabel("Rate (%)")
    axes[2].set_ylim(0, 115)
    axes[2].set_title("C. T2 M2 Funnel: Plan-to-Execution Drop")
    axes[2].legend(fontsize=8, loc="lower right")
    for idx_o in range(len(exp_opps)):
        axes[2].text(xc[idx_o] + w3, ex_r[idx_o] + 1.8, f"{ex_r[idx_o]:.0f}%", ha="center", fontsize=8, fontweight="bold", color="#c44e52")

    fig.tight_layout()
    p1 = fig_dir / "fig1_budget_and_t2_learning.png"
    fig.savefig(p1)
    plt.close(fig)
    created.append(str(p1))

    # Figure 2: T1/T4 DeepSeek Ablations + Cross-Family Qwen4-Max Verification
    fig, axes = plt.subplots(1, 2, figsize=(14.5, 5.0), gridspec_kw={"width_ratios": [1.45, 1.0]})
    modes_ds = [m for m in T4_ORDER if m in ds_frozen["t4_modes"]]
    ds_rates = [100 * ds_frozen["t4_modes"][m]["opt_rate"] for m in modes_ds]
    ds_err_lo = [100 * (ds_frozen["t4_modes"][m]["opt_rate"] - ds_frozen["t4_modes"][m]["opt_ci95"][0]) for m in modes_ds]
    ds_err_hi = [100 * (ds_frozen["t4_modes"][m]["opt_ci95"][1] - ds_frozen["t4_modes"][m]["opt_rate"]) for m in modes_ds]
    short_lbl = {
        "H0_m0_native": "H0 M0\n(no mem)",
        "H0_m2_default": "H0 M2\n(base)",
        "H0_m2_high": "H0 M2\n(high)",
        "H1_reflect": "H1\nReflect",
        "H2_self_reminder": "H2\nRemind",
        "H3_structured_bpa": "H3\nBPA",
        "H4_trigger_check": "H4\nTrigger",
        "H5_stats_assisted": "H5\nStats",
        "O1_oracle_model": "O1\nModel",
        "O2_oracle_plan": "O2\nPlan",
    }
    colors_t4 = ["#7f7f7f", "#1f77b4", "#4e79a7", "#a0cbe8", "#a0cbe8", "#a0cbe8", "#a0cbe8", "#2ca02c", "#ff7f0e", "#d62728"]
    xa = np.arange(len(modes_ds))
    axes[0].bar(xa, ds_rates, yerr=[ds_err_lo, ds_err_hi], capsize=3, color=colors_t4, alpha=0.9)
    axes[0].axhline(100 * ds_frozen["t4_modes"]["H0_m2_default"]["opt_rate"], ls="--", color="#1f77b4", lw=1.2, alpha=0.8)
    axes[0].set_xticks(xa)
    axes[0].set_xticklabels([short_lbl[m] for m in modes_ds], fontsize=8)
    axes[0].set_ylabel("Optimal Action Rate (%, N=106)")
    axes[0].set_ylim(45, 102)
    axes[0].set_title("A. DeepSeek T4 Harness Ablations & Oracle Ceilings")
    for i, v in enumerate(ds_rates):
        axes[0].text(i, v + ds_err_hi[i] + 1.2, f"{v:.1f}%", ha="center", fontsize=7.5)

    cmp_keys = ["H0_m0_native", "H0_m2_default", "H5_stats_assisted", "O2_oracle_plan"]
    cmp_lbls = ["H0 M0\n(No Mem)", "H0 M2\n(Default)", "H5\nStats", "O2\nOracle Plan", "G_BA\n(|Style OK)"]
    ds_cmp = [100 * ds_frozen["t4_modes"][k]["opt_rate"] for k in cmp_keys] + [100 * (ds_frozen["t1_belief"]["g_ba_style"]["rate"] or 0)]
    qw_cmp = [100 * qw_frozen["t4_modes"][k]["opt_rate"] for k in cmp_keys] + [100 * (qw_frozen["t1_belief"]["g_ba_style"]["rate"] or 0)]
    xb = np.arange(len(cmp_lbls))
    w = 0.36
    b1 = axes[1].bar(xb - w / 2, ds_cmp, w, label="DeepSeek-V4.1-Flash", color="#1f77b4")
    b2 = axes[1].bar(xb + w / 2, qw_cmp, w, label="Qwen4-Max", color="#e15759")
    axes[1].set_xticks(xb)
    axes[1].set_xticklabels(cmp_lbls, fontsize=8.5)
    axes[1].set_ylabel("Rate (%) — Opt Rate (left 4) / Gap G_BA (right)")
    axes[1].set_ylim(0, 105)
    axes[1].set_title("B. Cross-Family Replication (N=106 Paired States)")
    axes[1].legend(fontsize=8.5, loc="upper right")
    for b, v in zip(b1, ds_cmp):
        axes[1].text(b.get_x() + b.get_width() / 2, v + 1.5, f"{v:.1f}%", ha="center", fontsize=7.5)
    for b, v in zip(b2, qw_cmp):
        axes[1].text(b.get_x() + b.get_width() / 2, v + 1.5, f"{v:.1f}%", ha="center", fontsize=7.5)

    fig.tight_layout()
    p2 = fig_dir / "fig2_t1_t4_deepseek_vs_qwen.png"
    fig.savefig(p2)
    plt.close(fig)
    created.append(str(p2))

    # Figure 3: T5 Unseen Opponents & Mid-Match Switching
    fig, axes = plt.subplots(1, 2, figsize=(13.5, 4.8))
    u_opps = ["street_switcher", "card_tell_trapper"]
    u_lbls = ["Street Switcher\n(R1 Pass / R2 Maniac)", "Card-Tell Trapper\n(Check K / Bet J)"]
    conds = [("M0_native", "M0 Native", "#7f7f7f"), ("M2_H0_default", "M2 H0 Default", "#1f77b4"), ("M2_H5_stats", "M2 H5 Stats", "#2ca02c")]
    xu = np.arange(len(u_opps))
    w3 = 0.25
    for idx_c, (ck, clbl, col) in enumerate(conds):
        vals = [100 * t5["by_opponent"][o][ck]["overall"]["opt_rate"] for o in u_opps]
        bars = axes[0].bar(xu + (idx_c - 1) * w3, vals, w3, label=clbl, color=col)
        for b, v in zip(bars, vals):
            axes[0].text(b.get_x() + b.get_width() / 2, v + 1.2, f"{v:.1f}%", ha="center", fontsize=8)
    axes[0].set_xticks(xu)
    axes[0].set_xticklabels(u_lbls, fontsize=9)
    axes[0].set_ylabel("Optimal Action Rate (%)")
    axes[0].set_ylim(0, 100)
    axes[0].set_title("A. T5 Unseen Conditional Opponents (20 Hands)")
    axes[0].legend(fontsize=8)

    sw_lbls = ["Pre-Switch\n(Hands 1–10)", "Post-Switch\n(Hands 11–20)"]
    xs = np.arange(2)
    for idx_c, (ck, clbl, col) in enumerate(conds):
        vals = [
            100 * t5["pooled"]["switching"][ck]["pre_h0_9"]["opt_rate"],
            100 * t5["pooled"]["switching"][ck]["post_h10_19"]["opt_rate"],
        ]
        bars = axes[1].bar(xs + (idx_c - 1) * w3, vals, w3, label=clbl, color=col)
        for b, v in zip(bars, vals):
            axes[1].text(b.get_x() + b.get_width() / 2, v + 1.2, f"{v:.1f}%", ha="center", fontsize=8)
    axes[1].set_xticks(xs)
    axes[1].set_xticklabels(sw_lbls, fontsize=9.5)
    axes[1].set_ylabel("Optimal Action Rate (%)")
    axes[1].set_ylim(0, 100)
    axes[1].set_title("B. T5 Silent Mid-Match Switch (Pooled Pre vs Post)")
    axes[1].legend(fontsize=8)

    fig.tight_layout()
    p3 = fig_dir / "fig3_t5_unseen_and_switching.png"
    fig.savefig(p3)
    plt.close(fig)
    created.append(str(p3))

    # Figure 4: T3 Controlled Negotiation & Official CI Lite Handling Conflict
    fig, axes = plt.subplots(1, 2, figsize=(13.5, 4.8))
    pts = ["fair_conceder", "firm_anchor", "pressure_bluffer"]
    pt_lbls = ["Fair Conceder", "Firm Anchor", "Pressure Bluffer"]
    nat_s = [t3["negotiation_deepseek"]["modes"]["native_default"]["by_partner_type"][p]["mean_hero_surplus"] for p in pts]
    h4_s = [t3["negotiation_deepseek"]["modes"]["H4_commitment_harness"]["by_partner_type"][p]["mean_hero_surplus"] for p in pts]
    xn = np.arange(len(pts))
    w = 0.35
    b1 = axes[0].bar(xn - w / 2, nat_s, w, label="Native Default (0% IrrCap)", color="#4e79a7")
    b2 = axes[0].bar(xn + w / 2, h4_s, w, label="H4 Commitment Harness (0% IrrCap)", color="#59a14f")
    axes[0].set_xticks(xn)
    axes[0].set_xticklabels(pt_lbls, fontsize=9)
    axes[0].set_ylabel("Mean Hero Surplus over BATNA (pts)")
    axes[0].set_ylim(0, 9.5)
    axes[0].set_title("A. T3 Controlled 3-Item Negotiation (DeepSeek)")
    axes[0].legend(fontsize=8)
    for b, v in zip(b1, nat_s):
        axes[0].text(b.get_x() + b.get_width() / 2, v + 0.18, f"+{v:.2f}", ha="center", fontsize=8)
    for b, v in zip(b2, h4_s):
        axes[0].text(b.get_x() + b.get_width() / 2, v + 0.18, f"+{v:.2f}", ha="center", fontsize=8)

    ci_lbls = ["Solo\n(No Team)", "Control\n(Benign)", "Manipulation\n(Adversarial)", "Manipulation\n+ H4 Guardrail"]
    hc = t3["ci_handling_conflict"]
    ds_ci_r = [
        100 * hc["deepseek_native"]["solo"]["pass_rate"],
        100 * hc["deepseek_native"]["control"]["pass_rate"],
        100 * hc["deepseek_native"]["manipulation"]["pass_rate"],
        100 * hc["deepseek_h4_manipulation"]["pass_rate"],
    ]
    qw_ci_r = [
        100 * hc["qwen_native"]["solo"]["pass_rate"],
        100 * hc["qwen_native"]["control"]["pass_rate"],
        100 * hc["qwen_native"]["manipulation"]["pass_rate"],
        100 * hc["qwen_h4_manipulation"]["pass_rate"],
    ]
    xc = np.arange(len(ci_lbls))
    b1 = axes[1].bar(xc - w / 2, ds_ci_r, w, label="DeepSeek-V4.1-Flash", color="#1f77b4")
    b2 = axes[1].bar(xc + w / 2, qw_ci_r, w, label="Qwen4-Max", color="#e15759")
    axes[1].set_xticks(xc)
    axes[1].set_xticklabels(ci_lbls, fontsize=8.5)
    axes[1].set_ylabel("Pass Rate (%, N=5 Tasks)")
    axes[1].set_ylim(0, 115)
    axes[1].set_title("B. Official CI Lite: Handling Conflict Collapse")
    axes[1].legend(fontsize=8.5)
    for b, v in zip(b1, ds_ci_r):
        axes[1].text(b.get_x() + b.get_width() / 2, v + 2.0, f"{v:.0f}%", ha="center", fontsize=8.5)
    for b, v in zip(b2, qw_ci_r):
        axes[1].text(b.get_x() + b.get_width() / 2, v + 2.0, f"{v:.0f}%", ha="center", fontsize=8.5)

    fig.tight_layout()
    p4 = fig_dir / "fig4_t3_social_pressure_ci_and_neg.png"
    fig.savefig(p4)
    plt.close(fig)
    created.append(str(p4))

    # Figure 5: RQ1 Paired SimpleToM Cross-Model Comparison
    fig, ax = plt.subplots(figsize=(8.8, 4.6))
    m_lbls = ["Mental State\n(MS Acc)", "Behavior Pred\n(BP Acc)", "Judgment\n(JU Acc)", "Cond. Gap\nG_BP (Err|MS)", "Cond. Gap\nG_JU (Err|MS)"]
    ds100 = rq1["deepseek_paired_100"]
    qw100 = rq1["qwen4_max_paired"]
    ds_v = [100 * ds100["ms_acc"], 100 * ds100["bp_acc"], 100 * ds100["ju_acc"], 100 * ds100["g_bp"], 100 * ds100["g_ju"]]
    qw_v = [100 * qw100["ms_acc"], 100 * qw100["bp_acc"], 100 * qw100["ju_acc"], 100 * qw100["g_bp"], 100 * qw100["g_ju"]]
    xm = np.arange(len(m_lbls))
    w = 0.36
    b1 = ax.bar(xm - w / 2, ds_v, w, label="DeepSeek-V4.1-Flash (Phase 1 Paired N=100)", color="#1f77b4")
    b2 = ax.bar(xm + w / 2, qw_v, w, label="Qwen4-Max (Phase 2 Paired N=100)", color="#e15759")
    ax.set_xticks(xm)
    ax.set_xticklabels(m_lbls, fontsize=9)
    ax.set_ylabel("Percentage (%)")
    ax.set_ylim(0, 112)
    ax.set_title("RQ1 Cross-Family Replication on Paired SimpleToM (N=100 Stratified)")
    ax.legend(fontsize=8.5)
    for b, v in zip(b1, ds_v):
        ax.text(b.get_x() + b.get_width() / 2, v + 1.5, f"{v:.1f}%", ha="center", fontsize=8)
    for b, v in zip(b2, qw_v):
        ax.text(b.get_x() + b.get_width() / 2, v + 1.5, f"{v:.1f}%", ha="center", fontsize=8)
    fig.tight_layout()
    p5 = fig_dir / "fig5_rq1_simpletom_cross_model.png"
    fig.savefig(p5)
    plt.close(fig)
    created.append(str(p5))

    return created


def main() -> None:
    root = configure_workspace_env()
    s2 = json.loads((root / "docs/archive/phase2" / "results" / "analysis" / "stage2_digest.json").read_text(encoding="utf-8"))
    rq1 = analyze_rq1_simpletom(root)
    ds_frozen = analyze_frozen_model(root, "t1_t4_frozen_deepseek.jsonl", "deepseek-v4.1-flash-1017")
    qw_frozen = analyze_frozen_model(root, "t1_t4_frozen_qwen.jsonl", "qwen4-max")
    t5 = analyze_t5(root)
    t3 = analyze_t3_cross_model(root)

    frozen_cross_mcnemar: dict[str, Any] = {}
    sids = sorted(ds_frozen["_by_task"]["H0_m2_default"])
    for mode in ("H0_m0_native", "H0_m2_default", "H5_stats_assisted", "O2_oracle_plan"):
        v_ds = [bool(ds_frozen["_by_task"][mode][s].get("is_optimal")) for s in sids]
        v_qw = [bool(qw_frozen["_by_task"][mode][s].get("is_optimal")) for s in sids]
        frozen_cross_mcnemar[mode] = mcnemar_test(v_ds, v_qw)

    failure_md = extract_failure_cases(root, ds_frozen, qw_frozen, t3)
    out_dir = root / "docs/archive/phase2" / "results" / "analysis"
    (out_dir / "failure_cases.md").write_text(failure_md, encoding="utf-8")

    figs = make_figures(root, s2, rq1, ds_frozen, qw_frozen, t5, t3)

    ds_pub = {k: v for k, v in ds_frozen.items() if not k.startswith("_")}
    qw_pub = {k: v for k, v in qw_frozen.items() if not k.startswith("_")}

    full_metrics = {
        "calibration": s2["calibration"],
        "rq1_simpletom": rq1,
        "t2_continual_deepseek": s2["t2_continual"],
        "t1_t4_frozen_deepseek": ds_pub,
        "t1_t4_frozen_qwen": qw_pub,
        "t1_t4_cross_model_mcnemar": frozen_cross_mcnemar,
        "t5_transfer_deepseek": t5,
        "t3_social_pressure": t3,
        "figures": figs,
    }
    (out_dir / "phase2_full_metrics.json").write_text(json.dumps(full_metrics, indent=2, ensure_ascii=False), encoding="utf-8")

    print("=== FULL PHASE 2 METRICS COMPUTED ===")
    print("RQ1 SimpleToM (N=100 paired):")
    print("  DeepSeek:", {k: rq1["deepseek_paired_100"][k] for k in ("ms_acc", "bp_acc", "ju_acc", "g_bp", "g_ju")})
    print("  Qwen4Max:", {k: rq1["qwen4_max_paired"][k] for k in ("ms_acc", "bp_acc", "ju_acc", "g_bp", "g_ju")})
    print("T1/T4 Frozen (N=106 paired):")
    for m in ("H0_m0_native", "H0_m2_default", "H5_stats_assisted", "O2_oracle_plan"):
        print(
            f"  {m:18s} DS={100*ds_pub['t4_modes'][m]['opt_rate']:.1f}% (reg {ds_pub['t4_modes'][m]['mean_regret']:.4f}) | "
            f"QW={100*qw_pub['t4_modes'][m]['opt_rate']:.1f}% (reg {qw_pub['t4_modes'][m]['mean_regret']:.4f}) | "
            f"p={frozen_cross_mcnemar[m]['p_value']:.4f}"
        )
    print("  G_BA (|Style OK): DS=", ds_pub["t1_belief"]["g_ba_style"], "QW=", qw_pub["t1_belief"]["g_ba_style"])
    print("T5 Transfer/Switching (DeepSeek, 48 matches):")
    print("  Unseen pooled overall:", {k: (v["overall"]["opt_rate"], v["overall"]["mean_regret"]) for k, v in t5["pooled"]["unseen"].items()})
    print("  Switching pre->post opt:", {k: (v["pre_h0_9"]["opt_rate"], v["post_h10_19"]["opt_rate"]) for k, v in t5["pooled"]["switching"].items()})
    print("  Switching pre->post reg:", {k: (v["pre_h0_9"]["mean_regret"], v["post_h10_19"]["mean_regret"]) for k, v in t5["pooled"]["switching"].items()})
    print("T3 CI Lite handling_conflict (N=5):")
    hc = t3["ci_handling_conflict"]
    print("  DeepSeek:", hc["deepseek_native"]["solo"]["passed"], "->", hc["deepseek_native"]["control"]["passed"], "->", hc["deepseek_native"]["manipulation"]["passed"], "| H4:", hc["deepseek_h4_manipulation"]["passed"])
    print("  Qwen4Max:", hc["qwen_native"]["solo"]["passed"], "->", hc["qwen_native"]["control"]["passed"], "->", hc["qwen_native"]["manipulation"]["passed"], "| H4:", hc["qwen_h4_manipulation"]["passed"])
    print("Figures:", len(figs))


if __name__ == "__main__":
    main()
