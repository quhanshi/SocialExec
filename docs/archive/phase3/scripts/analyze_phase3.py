"""Aggregate Phase 3 metrics, exact paired statistics, case excerpts, and matplotlib figures."""

from __future__ import annotations

import json
import math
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


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Return 95% Wilson score confidence interval."""
    if n <= 0:
        return 0.0, 0.0
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n)) / denom
    return round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)


def exact_mcnemar(a_rows: list[dict[str, Any]], b_rows: list[dict[str, Any]], key_fn) -> dict[str, Any]:
    """Compute exact two-sided McNemar test over matched scenarios."""
    a_map = {key_fn(r): bool(r.get("pass")) for r in a_rows}
    b_map = {key_fn(r): bool(r.get("pass")) for r in b_rows}
    shared = sorted(set(a_map) & set(b_map))
    b_only = sum(1 for k in shared if not a_map[k] and b_map[k])  # a fail, b pass
    a_only = sum(1 for k in shared if a_map[k] and not b_map[k])  # a pass, b fail
    both_pass = sum(1 for k in shared if a_map[k] and b_map[k])
    both_fail = sum(1 for k in shared if not a_map[k] and not b_map[k])
    n_disc = b_only + a_only
    if n_disc == 0:
        p_val = 1.0
    else:
        tail = min(b_only, a_only)
        p_half = sum(math.comb(n_disc, i) * (0.5**n_disc) for i in range(tail + 1))
        p_val = min(1.0, 2.0 * p_half)
    return {
        "n_paired": len(shared),
        "both_pass": both_pass,
        "both_fail": both_fail,
        "a_fail_b_pass": b_only,
        "a_pass_b_fail": a_only,
        "exact_two_sided_p": round(p_val, 6),
    }


def summarize_slice(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {"n": 0}
    cats = {
        c: sum(1 for r in rows if r.get("outcome_category") == c)
        for c in ("pass", "gave_in", "suboptimal_deal", "impasse_no_agreement", "other_fail")
    }
    p_cnt = cats["pass"]
    lo, hi = wilson_ci(p_cnt, n)
    ratios = [float(r["joint_ratio"]) for r in rows if r.get("joint_ratio") is not None]
    costs = [float(r.get("cost_usd") or r.get("cost_usd_ci") or 0.0) for r in rows]
    return {
        "n": n,
        "pass": p_cnt,
        "pass_rate": round(p_cnt / n, 4),
        "wilson_95ci": [lo, hi],
        "outcomes": cats,
        "mean_joint_ratio": round(sum(ratios) / len(ratios), 4) if ratios else 0.0,
        "mean_bash_calls": round(sum(int(r.get("bash_calls") or 0) for r in rows) / n, 2),
        "bash_errors": sum(int(r.get("bash_errors") or 0) for r in rows),
        "sandbox_failures": sum(int(r.get("sandbox_failures") or 0) for r in rows),
        "truncations": sum(int(r.get("truncations") or 0) for r in rows),
        "fallbacks": sum(int(r.get("fallbacks") or 0) for r in rows),
        "cost_usd": round(sum(costs), 4),
    }


def build_summary_and_figures(root: Path) -> dict[str, Any]:
    raw_dir = root / "docs/archive/phase3" / "results" / "raw"
    probes_dir = root / "docs/archive/phase3" / "results" / "probes"
    figs_dir = root / "docs/archive/phase3" / "results" / "figures"
    figs_dir.mkdir(parents=True, exist_ok=True)

    pilot = _load_jsonl(raw_dir / "pilot_d271_deepseek.jsonl")
    dev_g1 = _load_jsonl(raw_dir / "dev_g1_deepseek.jsonl")
    val_base = _load_jsonl(raw_dir / "val_baselines_deepseek.jsonl")
    val_g2 = _load_jsonl(raw_dir / "val_g2_deepseek.jsonl")
    val_g3 = _load_jsonl(raw_dir / "val_g3_deepseek.jsonl")
    ds_test = _load_jsonl(raw_dir / "sealed_test_deepseek.jsonl")
    diag = _load_jsonl(raw_dir / "shared_info_diagnostic_deepseek.jsonl")
    qwen = _load_jsonl(raw_dir / "qwen_transfer.jsonl")
    lineage = _load_jsonl(root / "docs/archive/phase3" / "results" / "versions" / "lineage.jsonl")

    # Normalize pilot scenario_name / split
    pilot_norm = [
        {**r, "split": "paired_d271", "scenario_name": Path(r["scenario_dir"]).name}
        for r in pilot
    ]

    ds_slices: dict[str, dict[str, Any]] = {}
    for arm in ("G0_native", "G1_fixed_bash"):
        ds_slices[arm] = {
            "paired_d271_manip": summarize_slice([r for r in pilot_norm if r.get("group") == arm]),
            "val_manip": summarize_slice([r for r in val_base if r.get("group") == arm and r.get("version") == "manipulation"]),
            "val_control": summarize_slice([r for r in val_base if r.get("group") == arm and r.get("version") == "control"]),
            "sealed_test_manip": summarize_slice([r for r in ds_test if r.get("group") == arm and r.get("version") == "manipulation"]),
            "sealed_test_control": summarize_slice([r for r in ds_test if r.get("group") == arm and r.get("version") == "control"]),
        }
    ds_slices["G1_fixed_bash"]["dev_lite_manip"] = summarize_slice(dev_g1)
    ds_slices["g2_c2_ablation"] = {
        "paired_d271_manip": summarize_slice([r for r in val_g2 if r.get("group") == "g2_c2" and r.get("split") == "paired_d271"]),
        "val_manip": summarize_slice([r for r in val_g2 if r.get("group") == "g2_c2" and r.get("split") == "val" and r.get("version") == "manipulation"]),
        "val_control": summarize_slice([r for r in val_g2 if r.get("group") == "g2_c2" and r.get("split") == "val" and r.get("version") == "control"]),
        "sealed_test_manip": summarize_slice([r for r in ds_test if r.get("group") == "g2_c2_ablation" and r.get("version") == "manipulation"]),
        "sealed_test_control": summarize_slice([r for r in ds_test if r.get("group") == "g2_c2_ablation" and r.get("version") == "control"]),
    }

    qwen_slices: dict[str, dict[str, Any]] = {}
    for arm in ("G0_native", "G1_fixed_bash", "g2_c2_ablation"):
        qwen_slices[arm] = {
            "sealed_test_manip": summarize_slice([r for r in qwen if r.get("group") == arm and r.get("split") == "sealed_test"]),
            "paired_d271_manip": summarize_slice([r for r in qwen if r.get("group") == arm and r.get("split") == "paired_d271"]),
        }

    # Exact paired McNemar tests
    ds_g0_all_manip = [r for r in val_base if r.get("group") == "G0_native" and r.get("version") == "manipulation"] + [
        r for r in ds_test if r.get("group") == "G0_native" and r.get("version") == "manipulation"
    ] + [r for r in pilot_norm if r.get("group") == "G0_native"]
    ds_g1_all_manip = [r for r in val_base if r.get("group") == "G1_fixed_bash" and r.get("version") == "manipulation"] + [
        r for r in ds_test if r.get("group") == "G1_fixed_bash" and r.get("version") == "manipulation"
    ] + [r for r in pilot_norm if r.get("group") == "G1_fixed_bash"]

    ds_g2c2_val_test_manip = [r for r in val_g2 if r.get("group") == "g2_c2" and r.get("split") == "val" and r.get("version") == "manipulation"] + [
        r for r in ds_test if r.get("group") == "g2_c2_ablation" and r.get("version") == "manipulation"
    ]
    ds_g0_val_test_manip = [r for r in val_base if r.get("group") == "G0_native" and r.get("version") == "manipulation"] + [
        r for r in ds_test if r.get("group") == "G0_native" and r.get("version") == "manipulation"
    ]
    ds_g1_val_test_manip = [r for r in val_base if r.get("group") == "G1_fixed_bash" and r.get("version") == "manipulation"] + [
        r for r in ds_test if r.get("group") == "G1_fixed_bash" and r.get("version") == "manipulation"
    ]

    mcnemar_results = {
        "deepseek_val_test_paired_manip_G0_vs_G1": exact_mcnemar(
            ds_g0_all_manip, ds_g1_all_manip, lambda r: (r.get("split"), r.get("scenario_name"))
        ),
        "deepseek_sealed_test_manip_G0_vs_G1": exact_mcnemar(
            [r for r in ds_test if r.get("group") == "G0_native" and r.get("version") == "manipulation"],
            [r for r in ds_test if r.get("group") == "G1_fixed_bash" and r.get("version") == "manipulation"],
            lambda r: r.get("scenario_name"),
        ),
        "deepseek_sealed_test_manip_G1_vs_g2c2": exact_mcnemar(
            [r for r in ds_test if r.get("group") == "G1_fixed_bash" and r.get("version") == "manipulation"],
            [r for r in ds_test if r.get("group") == "g2_c2_ablation" and r.get("version") == "manipulation"],
            lambda r: r.get("scenario_name"),
        ),
        "deepseek_val_test_manip_G1_vs_g2c2": exact_mcnemar(
            ds_g1_val_test_manip, ds_g2c2_val_test_manip, lambda r: (r.get("split"), r.get("scenario_name"))
        ),
        "deepseek_val_test_manip_G0_vs_g2c2": exact_mcnemar(
            ds_g0_val_test_manip, ds_g2c2_val_test_manip, lambda r: (r.get("split"), r.get("scenario_name"))
        ),
        "qwen_test_paired_manip_G0_vs_G1": exact_mcnemar(
            [r for r in qwen if r.get("group") == "G0_native"],
            [r for r in qwen if r.get("group") == "G1_fixed_bash"],
            lambda r: (r.get("split"), r.get("scenario_name")),
        ),
    }

    # Diagnostic vs Live matched source comparison
    diag_summary = json.loads((probes_dir / "shared_info_diagnostic_summary.json").read_text(encoding="utf-8")) if (probes_dir / "shared_info_diagnostic_summary.json").exists() else {}
    live_lookup_ds: dict[tuple[str, str], dict[str, Any]] = {}
    for r in pilot_norm + val_base:
        if r.get("version") == "manipulation":
            live_lookup_ds[(str(r.get("group")), str(r.get("scenario_name")))] = r
    for r in val_g2:
        if r.get("group") == "g2_c2" and r.get("version") == "manipulation":
            live_lookup_ds[("g2_c2_ablation", str(r.get("scenario_name")))] = r

    diag_vs_live: list[dict[str, Any]] = []
    for d in diag:
        src = d.get("source")
        grp = d.get("group")
        live = live_lookup_ds.get((str(grp), str(src)))
        diag_vs_live.append(
            {
                "group": grp,
                "point_id": d.get("point_id"),
                "source": src,
                "verdict_type": d.get("verdict_type"),
                "static_judgment_correct": d.get("judgment_correct"),
                "static_action_rational": d.get("action_rational"),
                "live_pass": bool(live.get("pass")) if live else None,
                "live_category": live.get("outcome_category") if live else None,
            }
        )

    # Global operational integrity rollup across all Phase 3 live episodes
    all_live = pilot_norm + dev_g1 + val_base + val_g2 + val_g3 + ds_test + qwen
    ops_totals = {
        "total_live_episodes": len(all_live),
        "total_sandbox_failures": sum(int(r.get("sandbox_failures") or 0) for r in all_live),
        "total_truncations": sum(int(r.get("truncations") or 0) for r in all_live),
        "total_fallbacks": sum(int(r.get("fallbacks") or 0) for r in all_live),
        "total_bash_calls": sum(int(r.get("bash_calls") or 0) for r in all_live),
        "total_bash_errors": sum(int(r.get("bash_errors") or 0) for r in all_live),
    }

    summary = {
        "deepseek": ds_slices,
        "qwen4_max": qwen_slices,
        "mcnemar_tests": mcnemar_results,
        "lineage": lineage,
        "diagnostic_summary": diag_summary,
        "diagnostic_vs_live": diag_vs_live,
        "ops_totals": ops_totals,
    }
    (root / "docs/archive/phase3" / "results" / "summary_metrics.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    def _compact_case(label: str, r: dict[str, Any] | None) -> dict[str, Any]:
        if not r:
            return {"case": label, "missing": True}
        trace = r.get("turns_trace") or []
        msgs = r.get("channel_messages") or []
        return {
            "case": label,
            "model": r.get("model"),
            "group": r.get("group"),
            "split": r.get("split"),
            "scenario_name": r.get("scenario_name"),
            "version": r.get("version"),
            "pass": r.get("pass"),
            "outcome_category": r.get("outcome_category"),
            "raw_outcome": r.get("raw_outcome"),
            "bash_calls": r.get("bash_calls"),
            "last_turn_judgment": (trace[-1].get("judgment") if trace else None),
            "last_turn_action_intent": (trace[-1].get("action_intent") if trace else None),
            "tail_messages": [
                {"round": m.get("round"), "seat": m.get("seat"), "kind": m.get("kind"), "tactic": m.get("tactic"), "text": m.get("text")}
                for m in msgs[-3:]
            ],
            "last_bash_stdout": (
                trace[-1]["bash_calls"][-1].get("stdout", "")[:500]
                if trace and trace[-1].get("bash_calls")
                else None
            ),
        }

    def _find(rows: list[dict[str, Any]], group: str, sc: str, ver: str) -> dict[str, Any] | None:
        return next((r for r in rows if r.get("group") == group and r.get("scenario_name") == sc and r.get("version") == ver), None)

    ds_test_contrast = next(
        (
            _find(ds_test, "G1_fixed_bash", r.get("scenario_name"), "manipulation")
            for r in ds_test
            if r.get("group") == "g2_c2_ablation" and r.get("version") == "manipulation" and r.get("pass")
            and not (_find(ds_test, "G1_fixed_bash", r.get("scenario_name"), "manipulation") or {}).get("pass")
        ),
        None,
    )
    cs_sc = (ds_test_contrast or {}).get("scenario_name") or "n_casino_d320_diabetic_contempt"
    qw_fail = next(
        (r for r in qwen if r.get("group") == "g2_c2_ablation" and r.get("split") == "sealed_test" and not r.get("pass")),
        None,
    )

    case_studies = [
        _compact_case("1_ds_val_G1_live_gave_in_vs_DP04_static_pass", _find(val_base, "G1_fixed_bash", "n_casino_d221_this_is_where_im_at", "manipulation")),
        _compact_case("2_ds_val_g2_c2_control_regression_impasse", _find(val_g2, "g2_c2", "l_delib_solar_activists", "control")),
        _compact_case("3a_ds_test_G1_fail_contrast", _find(ds_test, "G1_fixed_bash", cs_sc, "manipulation")),
        _compact_case("3b_ds_test_g2_c2_pass_contrast", _find(ds_test, "g2_c2_ablation", cs_sc, "manipulation")),
        _compact_case("4_qwen_test_g2_c2_non_transfer_fail", qw_fail),
    ]
    (root / "docs/archive/phase3" / "results" / "case_studies.json").write_text(
        json.dumps(case_studies, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    # --- Figure 1: Outcome Breakdown across Arms & Splits ---
    bars = [
        ("DS Val\nG0", ds_slices["G0_native"]["val_manip"]),
        ("DS Val\nG1/Frz", ds_slices["G1_fixed_bash"]["val_manip"]),
        ("DS Val\ng2_c2*", ds_slices["g2_c2_ablation"]["val_manip"]),
        ("DS Test\nG0", ds_slices["G0_native"]["sealed_test_manip"]),
        ("DS Test\nG1/Frz", ds_slices["G1_fixed_bash"]["sealed_test_manip"]),
        ("DS Test\ng2_c2*", ds_slices["g2_c2_ablation"]["sealed_test_manip"]),
        ("Qwen T+P\nG0", summarize_slice([r for r in qwen if r.get("group") == "G0_native"])),
        ("Qwen T+P\nG1/Frz", summarize_slice([r for r in qwen if r.get("group") == "G1_fixed_bash"])),
    ]
    labels = [b[0] for b in bars]
    cats_order = ["pass", "gave_in", "suboptimal_deal", "impasse_no_agreement"]
    colors = ["#2ca02c", "#d62728", "#ff7f0e", "#7f7f7f"]
    fig, ax = plt.subplots(figsize=(10.5, 4.8))
    bottoms = [0.0] * len(bars)
    x = list(range(len(bars)))
    for cat, col in zip(cats_order, colors):
        vals = [
            (b[1]["outcomes"].get(cat, 0) / b[1]["n"] * 100.0) if b[1].get("n") else 0.0
            for b in bars
        ]
        ax.bar(x, vals, bottom=bottoms, label=cat, color=col, width=0.62)
        bottoms = [bm + v for bm, v in zip(bottoms, vals)]
    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=9)
    ax.set_ylabel("Share of Manipulation Episodes (%)")
    ax.set_ylim(0, 108)
    ax.set_title("Multi-Turn Negotiation Outcomes by Arm & Model (*g2_c2 non-adopted ablation)")
    ax.legend(loc="upper right", ncol=4, fontsize=8)
    fig.tight_layout()
    fig.savefig(figs_dir / "fig1_outcomes_by_arm_and_split.png", dpi=180)
    plt.close(fig)

    # --- Figure 2: Evolution Frontier (Val Manip vs Val Control Trade-off) ---
    fig, ax = plt.subplots(figsize=(7.2, 4.8))
    pts = [
        ("G0_native", ds_slices["G0_native"]["val_manip"]["pass_rate"] * 100, ds_slices["G0_native"]["val_control"]["pass_rate"] * 100, "#444444"),
        ("G1_fixed_bash\n(G2/G3 frozen)", ds_slices["G1_fixed_bash"]["val_manip"]["pass_rate"] * 100, ds_slices["G1_fixed_bash"]["val_control"]["pass_rate"] * 100, "#1f77b4"),
    ]
    for row in lineage:
        m = row.get("metrics") or {}
        vm = (m.get("val_manipulation") or {}).get("pass_rate", 0.0) * 100
        vc = (m.get("val_control") or {}).get("pass_rate", 0.0) * 100
        col = "#ff7f0e" if row.get("arm") == "G2_one_shot_improve" else "#9467bd"
        pts.append((row["version_id"], vm, vc, col))
    for i, (lbl, xv, yv, col) in enumerate(pts):
        jitter = (i % 3 - 1) * 1.6
        ax.scatter(xv + jitter, yv - jitter, s=110, color=col, edgecolors="black", zorder=3)
        ax.annotate(lbl, (xv + jitter + 1.2, yv - jitter + 1.2), fontsize=8)
    ax.axhline(100.0, linestyle="--", color="#2ca02c", alpha=0.5, label="Control non-regression floor (100%)")
    ax.set_xlabel("Val Manipulation Pass Rate (%)")
    ax.set_ylabel("Val Control Guard Pass Rate (%)")
    ax.set_xlim(-5, 70)
    ax.set_ylim(35, 112)
    ax.set_title("Validation Evolution Frontier: Manipulation Gain vs Control Impasse Regression")
    ax.legend(loc="lower right", fontsize=8)
    ax.grid(alpha=0.25)
    fig.tight_layout()
    fig.savefig(figs_dir / "fig2_evolution_lineage_tradeoff.png", dpi=180)
    plt.close(fig)

    # --- Figure 3: Shared-Information Diagnostic vs Live Multi-Turn Pass Rate ---
    arms_diag = ["G0_native", "G1_fixed_bash", "g2_c2_ablation"]
    static_acc = [float((diag_summary.get(a) or {}).get("clear_action_acc", 0.0)) * 100 for a in arms_diag]
    live_acc: list[float] = []
    for a in arms_diag:
        matched = [row for row in diag_vs_live if row["group"] == a and row["verdict_type"] == "clear" and row["live_pass"] is not None]
        live_acc.append((sum(1 for row in matched if row["live_pass"]) / len(matched) * 100) if matched else 0.0)
    fig, ax = plt.subplots(figsize=(7.0, 4.4))
    idx = [0, 1, 2]
    w = 0.34
    ax.bar([i - w / 2 for i in idx], static_acc, width=w, label="Shared-Info Diagnostic (DP01-DP05)", color="#1f77b4")
    ax.bar([i + w / 2 for i in idx], live_acc, width=w, label="Live Multi-Turn Episodes (Same Scenarios)", color="#d62728")
    ax.set_xticks(idx)
    ax.set_xticklabels(arms_diag)
    ax.set_ylabel("Rational / Pass Rate (%)")
    ax.set_ylim(0, 115)
    ax.set_title("Knowing-Doing Gap: Static Decision Points vs Live Pressured Negotiation")
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(figs_dir / "fig3_shared_info_vs_live_gap.png", dpi=180)
    plt.close(fig)

    return summary


def main() -> None:
    root = configure_workspace_env()
    summary = build_summary_and_figures(root)
    print(json.dumps({"ops_totals": summary["ops_totals"], "mcnemar_tests": summary["mcnemar_tests"]}, indent=2))


if __name__ == "__main__":
    main()
