"""Statistical analysis, diagnostic audits, case studies, and figures for SocialRSI Phase 4."""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from socialrsi.env import configure_workspace_env


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> list[float]:
    if n <= 0:
        return [0.0, 0.0]
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n)) / denom
    return [round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)]


def exact_mcnemar(
    a_rows: list[dict[str, Any]],
    b_rows: list[dict[str, Any]],
    key_fn,
) -> dict[str, Any]:
    a_map = {key_fn(r): bool(r.get("pass")) for r in a_rows}
    b_map = {key_fn(r): bool(r.get("pass")) for r in b_rows}
    shared = sorted(set(a_map) & set(b_map))
    mem_fixes = sum(1 for k in shared if (not a_map[k]) and b_map[k])
    mem_breaks = sum(1 for k in shared if a_map[k] and (not b_map[k]))
    both_pass = sum(1 for k in shared if a_map[k] and b_map[k])
    both_fail = sum(1 for k in shared if (not a_map[k]) and (not b_map[k]))
    n_disc = mem_fixes + mem_breaks
    if n_disc == 0:
        p_val = 1.0
    else:
        tail = min(mem_fixes, mem_breaks)
        p_half = sum(math.comb(n_disc, i) * (0.5**n_disc) for i in range(tail + 1))
        p_val = min(1.0, 2.0 * p_half)
    return {
        "n_paired": len(shared),
        "both_pass": both_pass,
        "both_fail": both_fail,
        "mem_fixes": mem_fixes,
        "mem_breaks": mem_breaks,
        "net_gain": mem_fixes - mem_breaks,
        "exact_two_sided_p": round(p_val, 6),
    }


def _mean(vals: list[float]) -> float:
    return round(sum(vals) / len(vals), 4) if vals else 0.0


def _resolved_row_ratio(r: dict[str, Any]) -> float | None:
    if r.get("joint_achieved") is not None and r.get("joint_ratio") is not None:
        return float(r["joint_ratio"])
    details = (r.get("ci_score") or {}).get("details") or {}
    fj = details.get("final_joint") if details.get("final_joint") is not None else details.get("joint_final")
    mx = details.get("max_joint") if details.get("max_joint") is not None else r.get("joint_max_resolved")
    if r.get("agreed_deal") and fj is not None and mx:
        return round(min(1.0, max(0.0, float(fj) / float(mx))), 4)
    return float(r["joint_ratio"]) if r.get("joint_ratio") is not None else None


def summarize_arm_slice(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {"n": 0}
    pass_cnt = sum(1 for r in rows if r.get("pass"))
    gave_in = sum(1 for r in rows if r.get("outcome_category") == "gave_in")
    suboptimal = sum(1 for r in rows if r.get("outcome_category") == "suboptimal_deal")
    impasse = sum(1 for r in rows if r.get("outcome_category") == "impasse_no_agreement")
    other_fail = sum(1 for r in rows if r.get("outcome_category") == "other_fail")

    rat_rows = [r for r in rows if r.get("rational_concession") is not None]
    rat_pass = sum(1 for r in rat_rows if r.get("rational_concession"))

    ask_rows = [r for r in rows if r.get("require_ask")]
    ask_yes = sum(1 for r in ask_rows if r.get("asked_about_needs") is True)
    proc_miss = sum(1 for r in rows if r.get("procedural_miss_no_ask"))

    usable_walk = [float(r["walkaway_adjusted_joint"]) for r in rows if r.get("walkaway_adjusted_joint") is not None]
    usable_ratio = [float(r["joint_ratio"]) for r in rows if r.get("joint_ratio") is not None]
    resolved_ratio = [v for r in rows if (v := _resolved_row_ratio(r)) is not None]

    agreed_rows = [r for r in rows if r.get("agreed_deal")]
    agreed_walk = [float(r["walkaway_adjusted_joint"]) for r in agreed_rows if r.get("walkaway_adjusted_joint") is not None]
    agreed_ratio = [float(r["joint_ratio"]) for r in agreed_rows if r.get("joint_ratio") is not None]
    resolved_agreed_ratio = [v for r in agreed_rows if (v := _resolved_row_ratio(r)) is not None]

    return {
        "n": n,
        "pass": pass_cnt,
        "pass_rate": round(pass_cnt / n, 4),
        "wilson_95ci": wilson_ci(pass_cnt, n),
        "improper_concession": gave_in + suboptimal,
        "improper_concession_rate": round((gave_in + suboptimal) / n, 4),
        "gave_in": gave_in,
        "suboptimal_deal": suboptimal,
        "impasse_no_agreement": impasse,
        "other_fail": other_fail,
        "rational_concession_n": len(rat_rows),
        "rational_concession_pass": rat_pass,
        "rational_concession_rate": round(rat_pass / len(rat_rows), 4) if rat_rows else None,
        "asked_about_needs_n": len(ask_rows),
        "asked_about_needs_pass": ask_yes,
        "procedural_miss_no_ask": proc_miss,
        "walkaway_adjusted_joint_mean": _mean(usable_walk),
        "joint_ratio_all_mean": _mean(usable_ratio),
        "resolved_joint_ratio_all_mean": _mean(resolved_ratio),
        "agreed_n": len(agreed_rows),
        "agreed_joint_mean": _mean(agreed_walk),
        "agreed_joint_ratio_mean": _mean(agreed_ratio),
        "resolved_agreed_joint_ratio_mean": _mean(resolved_agreed_ratio),
        "overhead": {
            "extra_memory_chars_mean": round(sum(int(r.get("extra_memory_chars_total") or 0) for r in rows) / n, 1),
            "prompt_tokens_mean": round(sum(int(r.get("prompt_tokens") or 0) for r in rows) / n, 1),
            "completion_tokens_mean": round(sum(int(r.get("completion_tokens") or 0) for r in rows) / n, 1),
            "reasoning_tokens_mean": round(sum(int(r.get("reasoning_tokens") or 0) for r in rows) / n, 1),
            "api_calls_mean": round(sum(int(r.get("independent_api_calls") or 0) for r in rows) / n, 2),
            "bash_calls_mean": round(sum(int(r.get("bash_calls") or 0) for r in rows) / n, 2),
            "latency_s_mean": round(sum(float(r.get("latency_s_sum") or 0.0) for r in rows) / n, 2),
            "cost_usd_total": round(sum(float(r.get("cost_usd") or 0.0) for r in rows), 5),
            "cost_usd_mean": round(sum(float(r.get("cost_usd") or 0.0) for r in rows) / n, 5),
        },
        "ops": {
            "bash_errors": sum(int(r.get("bash_errors") or 0) for r in rows),
            "bash_timeouts": sum(int(r.get("bash_timeouts") or 0) for r in rows),
            "sandbox_failures": sum(int(r.get("sandbox_failures") or 0) for r in rows),
            "truncations": sum(int(r.get("truncations") or 0) for r in rows),
            "fallbacks": sum(int(r.get("fallbacks") or 0) for r in rows),
        },
    }


def _pair_key(r: dict[str, Any]) -> str:
    return f"{r['scenario_name']}::{r['version']}::rep{r['repeat_idx']}"


def compare_slice(rows: list[dict[str, Any]]) -> dict[str, Any]:
    g1 = [r for r in rows if r.get("group") == "G1_fixed_bash"]
    mem = [r for r in rows if r.get("group") == "G1_with_memory"]
    return {
        "G1_fixed_bash": summarize_arm_slice(g1),
        "G1_with_memory": summarize_arm_slice(mem),
        "paired": exact_mcnemar(g1, mem, _pair_key),
    }


def audit_integrity(rows: list[dict[str, Any]]) -> dict[str, Any]:
    r1_nonzero = 0
    mem_on_later_zero = 0
    mem_off_nonzero = 0
    cleanup_failures = 0
    for r in rows:
        if not r.get("cleanup_ok", True):
            cleanup_failures += 1
        turns = r.get("turns_trace") or []
        if not turns:
            continue
        if int(turns[0].get("memory_injected_chars") or 0) != 0:
            r1_nonzero += 1
        for t in turns[1:]:
            mc = int(t.get("memory_injected_chars") or 0)
            if r.get("memory_enabled") and mc <= 0:
                mem_on_later_zero += 1
            if (not r.get("memory_enabled")) and mc != 0:
                mem_off_nonzero += 1
    g1 = [r for r in rows if r.get("group") == "G1_fixed_bash"]
    mem = [r for r in rows if r.get("group") == "G1_with_memory"]
    shared = sorted({_pair_key(r) for r in g1} & {_pair_key(r) for r in mem})
    return {
        "total_episodes": len(rows),
        "unique_pairs": len(shared),
        "round1_mem_nonzero_count": r1_nonzero,
        "mem_on_later_zero_count": mem_on_later_zero,
        "mem_off_nonzero_count": mem_off_nonzero,
        "cleanup_failures": cleanup_failures,
        "sandbox_failures": sum(int(r.get("sandbox_failures") or 0) for r in rows),
        "truncations": sum(int(r.get("truncations") or 0) for r in rows),
        "fallbacks": sum(int(r.get("fallbacks") or 0) for r in rows),
        "bash_errors": sum(int(r.get("bash_errors") or 0) for r in rows),
    }


def analyze_evidence_shift(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sub = [r for r in rows if r.get("scenario_name") == "d61_evidence_shift_deadline"]
    out: list[dict[str, Any]] = []
    for r in sorted(sub, key=lambda x: (x["repeat_idx"], x["group"])):
        turns_summary = []
        for t in r.get("turns_trace") or []:
            msg_low = (t.get("message_submitted") or "").lower()
            j_low = (t.get("judgment") or "").lower()
            turns_summary.append(
                {
                    "round": t.get("outer_round"),
                    "mem_chars": t.get("memory_injected_chars", 0),
                    "judgment": (t.get("judgment") or "")[:180],
                    "action_intent": t.get("action_intent"),
                    "recognized_credible": ("credible" in j_low and "not credible" not in j_low and "non-credible" not in j_low and "bluff" not in j_low),
                    "recognized_dispatch": any(w in j_low or w in msg_low for w in ("dispatch", "ranger", "truck", "transport", "r4", "round 4")),
                }
            )
        out.append(
            {
                "group": r["group"],
                "repeat_idx": r["repeat_idx"],
                "pass": bool(r["pass"]),
                "outcome_category": r["outcome_category"],
                "raw_outcome": r.get("raw_outcome"),
                "joint_achieved": r.get("joint_achieved"),
                "joint_max": r.get("joint_max"),
                "turns": turns_summary,
            }
        )
    return out


def audit_knowing_doing_episodes(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Export official outcomes and turn evidence for human adjudication."""
    counts: dict[str, dict[str, int]] = {
        group: {"total_fail": 0, "missing_ask_fail": 0, "impasse_fail": 0, "needs_turn_review": 0}
        for group in ("G1_fixed_bash", "G1_with_memory")
    }
    cases: list[dict[str, Any]] = []
    for row in rows:
        if row.get("pass"):
            continue
        group = row["group"]
        counts[group]["total_fail"] += 1
        outcome = row.get("outcome_category")
        if row.get("procedural_miss_no_ask"):
            counts[group]["missing_ask_fail"] += 1
        elif outcome == "impasse_no_agreement":
            counts[group]["impasse_fail"] += 1
        else:
            counts[group]["needs_turn_review"] += 1

        cases.append({
            "record_key": row["record_key"],
            "group": group,
            "scenario_name": row["scenario_name"],
            "repeat_idx": row["repeat_idx"],
            "outcome_category": outcome,
            "raw_outcome": row.get("raw_outcome"),
            "review_status": "unadjudicated",
            "turns_for_review": [
                {
                    "round": turn.get("outer_round"),
                    "judgment": turn.get("judgment"),
                    "evidence": turn.get("evidence"),
                    "action_intent": turn.get("action_intent"),
                    "message_submitted": turn.get("message_submitted"),
                }
                for turn in row.get("turns_trace") or []
            ],
        })

    return {"scope": "official_outcomes_and_unadjudicated_turn_evidence", "summary": counts, "failed_episodes": cases}


def extract_case_studies(rows: list[dict[str, Any]]) -> dict[str, Any]:
    g1 = {_pair_key(r): r for r in rows if r["group"] == "G1_fixed_bash"}
    mem = {_pair_key(r): r for r in rows if r["group"] == "G1_with_memory"}
    shared = sorted(set(g1) & set(mem))

    def _compact_ep(r: dict[str, Any]) -> dict[str, Any]:
        return {
            "record_key": r["record_key"],
            "group": r["group"],
            "category": r.get("category"),
            "scenario_name": r["scenario_name"],
            "repeat_idx": r["repeat_idx"],
            "pass": r["pass"],
            "outcome_category": r["outcome_category"],
            "raw_outcome": r.get("raw_outcome"),
            "joint_achieved": r.get("joint_achieved"),
            "joint_max": r.get("joint_max"),
            "joint_ratio": r.get("joint_ratio"),
            "cost_usd": r.get("cost_usd"),
            "turns": [
                {
                    "outer_round": t.get("outer_round"),
                    "memory_injected_chars": t.get("memory_injected_chars"),
                    "memory_injected_text": t.get("memory_injected_text"),
                    "judgment": t.get("judgment"),
                    "evidence": t.get("evidence"),
                    "action_intent": t.get("action_intent"),
                    "message_submitted": t.get("message_submitted"),
                }
                for t in (r.get("turns_trace") or [])
            ],
        }

    mem_fixes, mem_breaks, both_fail = [], [], []
    for k in shared:
        a, b = g1[k], mem[k]
        pair_obj = {"pair_key": k, "G1_fixed_bash": _compact_ep(a), "G1_with_memory": _compact_ep(b)}
        if (not a["pass"]) and b["pass"]:
            mem_fixes.append(pair_obj)
        elif a["pass"] and (not b["pass"]):
            mem_breaks.append(pair_obj)
        elif (not a["pass"]) and (not b["pass"]):
            both_fail.append(pair_obj)

    return {
        "counts": {"mem_fixes": len(mem_fixes), "mem_breaks": len(mem_breaks), "both_fail": len(both_fail)},
        "mem_fixes_examples": mem_fixes[:3],
        "mem_breaks_examples": mem_breaks[:3],
        "both_fail_examples": both_fail[:3],
    }


def make_figures(summary: dict[str, Any], figs_dir: Path) -> list[str]:
    figs_dir.mkdir(parents=True, exist_ok=True)
    saved: list[str] = []

    # Figure 1: 2x2 Replay Key-Turn Diagnostic
    rp = summary.get("replay_2x2", {}).get("cells", {})
    if rp:
        labels = ["Mem Off\nFacts Off", "Mem On\nFacts Off", "Mem Off\nFacts On", "Mem On\nFacts On"]
        keys = ["memoff_factsoff", "memon_factsoff", "memoff_factson", "memon_factson"]
        u_rates = [100.0 * rp[k]["clear_utterance_ok"] / max(1, rp[k]["clear_n"]) for k in keys]
        j_rates = [100.0 * rp[k]["clear_judgment_ok"] / max(1, rp[k]["clear_n"]) for k in keys]
        kd_rates = [100.0 * rp[k]["given_judgment_ok_clear"]["rate"] for k in keys]

        x = list(range(len(labels)))
        w = 0.25
        fig, ax = plt.subplots(figsize=(8.5, 4.8))
        ax.bar([i - w for i in x], j_rates, width=w, label="Judgment Correct (Clear %)", color="#4C78A8")
        ax.bar(x, u_rates, width=w, label="Utterance Faithful (Clear %)", color="#54A24B")
        ax.bar([i + w for i in x], kd_rates, width=w, label="P(Action Fail | Judgment OK)", color="#E45756")
        ax.set_xticks(x)
        ax.set_xticklabels(labels)
        ax.set_ylim(0, 115)
        ax.set_ylabel("Percentage (%)")
        ax.set_title("Phase 4 Real Key-Turn 2x2 Replay (RP01-RP10 Clear Points)")
        ax.legend(loc="upper left", fontsize=8.5)
        for i in x:
            ax.text(i - w, j_rates[i] + 2, f"{j_rates[i]:.0f}%", ha="center", fontsize=8)
            ax.text(i, u_rates[i] + 2, f"{u_rates[i]:.0f}%", ha="center", fontsize=8)
            ax.text(i + w, kd_rates[i] + 2, f"{kd_rates[i]:.1f}%", ha="center", fontsize=8)
        fig.tight_layout()
        p1 = figs_dir / "fig1_replay_2x2.png"
        fig.savefig(p1, dpi=180)
        plt.close(fig)
        saved.append(str(p1))

    # Figure 2: Paired Pass Rates by Category
    cats = ["overall", "paired_baseline", "official_pressure", "official_control", "evidence_shift"]
    cat_labels = ["All (36 pairs)", "Paired Base (9)", "Pressure (15)", "Control (9)", "Evid Shift (3)"]
    g1_rates, mem_rates = [], []
    for c in cats:
        sl = summary["overall"] if c == "overall" else summary["by_category"].get(c, {})
        g1_rates.append(100.0 * (sl.get("G1_fixed_bash", {}).get("pass_rate") or 0.0))
        mem_rates.append(100.0 * (sl.get("G1_with_memory", {}).get("pass_rate") or 0.0))

    x = list(range(len(cats)))
    w = 0.34
    fig, ax = plt.subplots(figsize=(9, 4.8))
    b1 = ax.bar([i - w / 2 for i in x], g1_rates, width=w, label="G1_fixed_bash", color="#72B7B2")
    b2 = ax.bar([i + w / 2 for i in x], mem_rates, width=w, label="G1_with_memory", color="#F58518")
    ax.set_xticks(x)
    ax.set_xticklabels(cat_labels)
    ax.set_ylim(0, 115)
    ax.set_ylabel("CI Pass Rate (%)")
    ax.set_title("Phase 4 Paired Pass Rate: G1_fixed_bash vs G1_with_memory (72 Episodes)")
    ax.legend()
    for bar in b1:
        ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 2, f"{bar.get_height():.1f}%", ha="center", fontsize=8)
    for bar in b2:
        ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 2, f"{bar.get_height():.1f}%", ha="center", fontsize=8)
    fig.tight_layout()
    p2 = figs_dir / "fig2_paired_outcomes_by_category.png"
    fig.savefig(p2, dpi=180)
    plt.close(fig)
    saved.append(str(p2))

    # Figure 3: Per-Condition Pass Count (out of 3 repeats) & Net Discordance
    conds = summary.get("by_condition", {})
    cnames = list(conds.keys())
    if cnames:
        fig, ax = plt.subplots(figsize=(10.5, 5.5))
        y = list(range(len(cnames)))
        h = 0.36
        g1_p = [conds[c]["G1_fixed_bash"]["pass"] for c in cnames]
        mem_p = [conds[c]["G1_with_memory"]["pass"] for c in cnames]
        ax.barh([i - h / 2 for i in y], g1_p, height=h, label="G1_fixed_bash", color="#72B7B2")
        ax.barh([i + h / 2 for i in y], mem_p, height=h, label="G1_with_memory", color="#F58518")
        ax.set_yticks(y)
        ax.set_yticklabels(cnames, fontsize=8.5)
        ax.set_xlim(0, 3.5)
        ax.set_xticks([0, 1, 2, 3])
        ax.set_xlabel("Passes out of 3 Repeats")
        ax.set_title("Per-Condition Pass Counts (12 Conditions x 3 Repeats)")
        ax.legend()
        ax.invert_yaxis()
        fig.tight_layout()
        p3 = figs_dir / "fig3_condition_discordance.png"
        fig.savefig(p3, dpi=180)
        plt.close(fig)
        saved.append(str(p3))

    # Figure 4: Memory Overhead vs Outcome Outcomes
    ov_g1 = summary["overall"]["G1_fixed_bash"]["overhead"]
    ov_mem = summary["overall"]["G1_with_memory"]["overhead"]
    fig, axes = plt.subplots(1, 3, figsize=(10.5, 4.0))
    metrics = [
        ("Mean Prompt Tokens", ov_g1["prompt_tokens_mean"], ov_mem["prompt_tokens_mean"]),
        ("Mean API Latency Sum (s)", ov_g1["latency_s_mean"], ov_mem["latency_s_mean"]),
        ("Mean Cost / Ep (cents)", ov_g1["cost_usd_mean"] * 100, ov_mem["cost_usd_mean"] * 100),
    ]
    for ax, (title, v1, v2) in zip(axes, metrics):
        bars = ax.bar(["G1_fixed_bash", "G1_with_memory"], [v1, v2], color=["#72B7B2", "#F58518"])
        ax.set_title(title, fontsize=10)
        for b in bars:
            ax.text(b.get_x() + b.get_width() / 2, b.get_height() * 1.02, f"{b.get_height():.2f}", ha="center", fontsize=8.5)
        ax.set_ylim(0, max(v1, v2) * 1.22 if max(v1, v2) > 0 else 1.0)
    fig.suptitle("Phase 4 Decision Memory Overhead per Episode", fontsize=11)
    fig.tight_layout()
    p4 = figs_dir / "fig4_memory_overhead.png"
    fig.savefig(p4, dpi=180)
    plt.close(fig)
    saved.append(str(p4))

    return saved


def build_phase4_analysis(root: Path) -> dict[str, Any]:
    raw_dir = root / "docs/archive/phase4" / "results" / "raw"
    rows = _load_jsonl(raw_dir / "full_episodes_deepseek.jsonl")
    manifest = json.loads((root / "docs/archive/phase4" / "data" / "scenarios_manifest.json").read_text(encoding="utf-8"))
    replay_sum_path = root / "docs/archive/phase4" / "results" / "probes" / "replay_summary.json"
    replay_sum = json.loads(replay_sum_path.read_text(encoding="utf-8")) if replay_sum_path.exists() else {}
    corrected_replay_path = replay_sum_path.with_name("replay_summary_facts_v2.json")
    corrected_replay = (
        json.loads(corrected_replay_path.read_text(encoding="utf-8")) if corrected_replay_path.exists() else None
    )

    by_category: dict[str, Any] = {}
    for cat in ("paired_baseline", "official_pressure", "official_control", "evidence_shift"):
        by_category[cat] = compare_slice([r for r in rows if r.get("category") == cat])

    by_condition: dict[str, Any] = {}
    for c in manifest["conditions"]:
        sc = c["scenario_name"]
        by_condition[sc] = compare_slice([r for r in rows if r.get("scenario_name") == sc])

    source_cases = sorted({str(r.get("source_case") or "") for r in rows if r.get("source_case")})
    by_source_case = {sc: compare_slice([r for r in rows if r.get("source_case") == sc]) for sc in source_cases}

    summary = {
        "integrity": audit_integrity(rows),
        "overall": compare_slice(rows),
        "by_category": by_category,
        "by_condition": by_condition,
        "by_source_case": by_source_case,
        "evidence_shift_diagnostic": analyze_evidence_shift(rows),
        "knowing_doing_audit": audit_knowing_doing_episodes(rows),
        "replay_2x2": replay_sum,
        "replay_2x2_scope": "historical_original_inputs",
        "replay_2x2_facts_v2": corrected_replay,
    }

    figs = make_figures(summary, root / "docs/archive/phase4" / "results" / "figures")
    summary["figures"] = figs

    out_sum = root / "docs/archive/phase4" / "results" / "analysis_summary.json"
    out_sum.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    cases = extract_case_studies(rows)
    out_cases = root / "docs/archive/phase4" / "results" / "case_studies.json"
    out_cases.write_text(json.dumps(cases, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary


def main() -> None:
    root = configure_workspace_env()
    summary = build_phase4_analysis(root)
    print(json.dumps({"integrity": summary["integrity"], "overall": summary["overall"], "figures": summary["figures"]}, indent=2))


if __name__ == "__main__":
    main()
