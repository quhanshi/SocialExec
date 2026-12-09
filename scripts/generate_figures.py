"""Generate 6 publication-ready 300-DPI figures from results/analysis/*.json & *.csv."""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns

from socialrsi.env import configure_workspace_env

sns.set_theme(style="whitegrid", context="paper", font_scale=1.15)
PALETTE = {
    "ms": "#2b6cb0",
    "bp": "#dd6b20",
    "ju": "#c53030",
    "think": "#2f855a",
    "nothink": "#718096",
    "max": "#6b46c1",
}


def fig1_simpletom_reasoning_budget(analysis_dir: Path, fig_dir: Path) -> None:
    df = pd.read_csv(analysis_dir / "simpletom_summary.csv")
    full_base = df[(df["scope"] == "full_n1147") & (df["prompt_mode"] == "baseline")].copy()
    order = ["thinking_disabled", "default_thinking", "effort_max"]
    labels = ["No Thinking\n(N=1,147)", "Default Thinking\n(high, N=1,147)", "Max Effort\n(max, N=1,147)"]
    full_base["order"] = full_base["condition"].map({k: i for i, k in enumerate(order)})
    full_base = full_base.sort_values("order")

    hist_models = [
        ("GPT-4o\n[Historical]", 95.6, 49.5, 15.3),
        ("GPT-5\n[Historical]", 98.5, 64.4, 40.0),
        ("DeepSeek-R1\n[Historical]", 97.3, 73.8, 65.8),
        ("o1-preview\n[Historical]", 95.6, 84.1, 59.5),
    ]

    fig, axes = plt.subplots(1, 2, figsize=(14, 5.4), gridspec_kw={"width_ratios": [1.55, 1.0]})

    ax = axes[0]
    x_labels = labels + [h[0] for h in hist_models]
    ms_vals = list(full_base["ms_acc"] * 100) + [h[1] for h in hist_models]
    bp_vals = list(full_base["bp_acc"] * 100) + [h[2] for h in hist_models]
    ju_vals = list(full_base["ju_acc"] * 100) + [h[3] for h in hist_models]

    x = np.arange(len(x_labels))
    w = 0.25
    ax.bar(x - w, ms_vals, w, label="Mental State (Explicit)", color=PALETTE["ms"])
    ax.bar(x, bp_vals, w, label="Behavior Prediction (Applied)", color=PALETTE["bp"])
    ax.bar(x + w, ju_vals, w, label="Behavior Judgment (Applied)", color=PALETTE["ju"])

    for idx, (_, row) in enumerate(full_base.iterrows()):
        for offset, col, lo_c, hi_c in [
            (-w, "ms_acc", "ms_ci_lo", "ms_ci_hi"),
            (0, "bp_acc", "bp_ci_lo", "bp_ci_hi"),
            (w, "ju_acc", "ju_ci_lo", "ju_ci_hi"),
        ]:
            val = row[col] * 100
            err_lo = max(0.0, val - row[lo_c] * 100)
            err_hi = max(0.0, row[hi_c] * 100 - val)
            ax.errorbar(idx + offset, val, yerr=[[err_lo], [err_hi]], fmt="none", ecolor="black", capsize=2.5, lw=1.0)

    ax.axvline(2.5, color="#4a5568", linestyle="--", lw=1.2)
    ax.text(1.0, 105, "deepseek-v4.1-flash-1017 (Measured)", ha="center", fontsize=9.5, fontweight="bold")
    ax.text(4.5, 105, "Historical Paper Data (arXiv:2410.13648)", ha="center", fontsize=9.5, color="#4a5568")
    ax.axhline(50, color="gray", linestyle=":", lw=0.9, label="Random Chance (50%)")
    ax.set_xticks(x)
    ax.set_xticklabels(x_labels, fontsize=8.5)
    ax.set_ylabel("Accuracy (%)")
    ax.set_ylim(0, 112)
    ax.set_title("(A) SimpleToM Accuracy vs. Reasoning Budget & Historical Models")
    ax.legend(loc="lower right", fontsize=8.2, frameon=True)

    ax2 = axes[1]
    x2 = np.arange(len(labels))
    w2 = 0.34
    gbp = full_base["G_bp"].values * 100
    gju = full_base["G_ju"].values * 100
    gbp_err = [np.maximum(0, gbp - full_base["G_bp_ci_lo"].values * 100), np.maximum(0, full_base["G_bp_ci_hi"].values * 100 - gbp)]
    gju_err = [np.maximum(0, gju - full_base["G_ju_ci_lo"].values * 100), np.maximum(0, full_base["G_ju_ci_hi"].values * 100 - gju)]

    r1 = ax2.bar(x2 - w2 / 2, gbp, w2, yerr=gbp_err, capsize=3, label="G_Behavior = P(BP Wrong | MS Right)", color=PALETTE["bp"])
    r2 = ax2.bar(x2 + w2 / 2, gju, w2, yerr=gju_err, capsize=3, label="G_Judgment = P(JU Wrong | MS Right)", color=PALETTE["ju"])
    for bars, errs_hi in ((r1, gbp_err[1]), (r2, gju_err[1])):
        for bar, err_hi in zip(bars, errs_hi):
            h = bar.get_height()
            ax2.text(bar.get_x() + bar.get_width() / 2, h + err_hi + 1.2, f"{h:.1f}%", ha="center", va="bottom", fontsize=8.5)

    ax2.set_xticks(x2)
    ax2.set_xticklabels(labels, fontsize=8.5)
    ax2.set_ylabel("Conditional Knowing-Doing Gap G (%)")
    ax2.set_ylim(0, max(68, float(np.max(gju + gju_err[1])) + 12))
    ax2.set_title("(B) Conditional Gap G on deepseek-v4.1-flash-1017 (N=1,147)")
    ax2.legend(loc="upper right", fontsize=8.2, frameon=True)

    fig.tight_layout()
    fig.savefig(fig_dir / "fig1_simpletom_reasoning_budget.png", dpi=300)
    plt.close(fig)


def fig2_simpletom_interventions(analysis_dir: Path, fig_dir: Path) -> None:
    df = pd.read_csv(analysis_dir / "simpletom_summary.csv")
    full = df[df["scope"] == "full_n1147"].copy()

    modes = ["baseline", "cot", "cot_star", "self_reminder", "oracle_reminder"]
    mode_labels = ["Baseline", "Generic CoT", "ToM CoT*", "Self MS\nReminder", "Oracle MS\nReminder"]

    fig, axes = plt.subplots(1, 2, figsize=(13.5, 5.2), sharey=True)
    for ax, task_col, ci_lo_c, ci_hi_c, title in [
        (axes[0], "bp_acc", "bp_ci_lo", "bp_ci_hi", "(A) Behavior Prediction Accuracy (N=1,147)"),
        (axes[1], "ju_acc", "ju_ci_lo", "ju_ci_hi", "(B) Behavior Judgment Accuracy (N=1,147)"),
    ]:
        x = np.arange(len(modes))
        w = 0.35
        for offset, cond, label, color in [
            (-w / 2, "thinking_disabled", "Thinking Disabled", PALETTE["nothink"]),
            (w / 2, "default_thinking", "Default Thinking (high)", PALETTE["think"]),
        ]:
            vals, elo, ehi, xs = [], [], [], []
            for idx, m in enumerate(modes):
                sub = full[(full["condition"] == cond) & (full["prompt_mode"] == m)]
                if sub.empty:
                    continue
                row = sub.iloc[0]
                v = row[task_col] * 100
                vals.append(v)
                elo.append(max(0.0, v - row[ci_lo_c] * 100))
                ehi.append(max(0.0, row[ci_hi_c] * 100 - v))
                xs.append(idx + offset)
            bars = ax.bar(xs, vals, w, yerr=[elo, ehi], capsize=3, label=label, color=color)
            for bar, err_hi in zip(bars, ehi):
                h = bar.get_height()
                ax.text(bar.get_x() + bar.get_width() / 2, h + err_hi + 1.2, f"{h:.1f}%", ha="center", va="bottom", fontsize=8.0)

        ax.axhline(50, color="gray", linestyle=":", lw=0.9)
        ax.set_xticks(x)
        ax.set_xticklabels(mode_labels, fontsize=9)
        ax.set_ylim(0, 113)
        ax.set_title(title)
        ax.legend(loc="lower right", fontsize=8.8)

    axes[0].set_ylabel("Strict Accuracy (%)")
    fig.suptitle("Thinking × Intervention Interaction on SimpleToM (deepseek-v4.1-flash-1017)", fontsize=12, fontweight="bold", y=1.01)
    fig.tight_layout()
    fig.savefig(fig_dir / "fig2_simpletom_interventions.png", dpi=300, bbox_inches="tight")
    plt.close(fig)


def fig3_simpletom_scenarios_and_contingency(analysis_dir: Path, fig_dir: Path) -> None:
    scen = pd.read_csv(analysis_dir / "simpletom_by_scenario.csv")
    metrics = json.loads((analysis_dir / "simpletom_metrics.json").read_text(encoding="utf-8"))

    sel_keys = [
        ("thinking_disabled", "baseline", "NoThink\nBase"),
        ("default_thinking", "baseline", "Think\nBase"),
        ("effort_max", "baseline", "Max\nBase"),
        ("default_thinking", "cot", "Think\nCoT"),
        ("default_thinking", "cot_star", "Think\nCoT*"),
        ("default_thinking", "self_reminder", "Think\nSelfRem"),
        ("default_thinking", "oracle_reminder", "Think\nOracle"),
        ("thinking_disabled", "oracle_reminder", "NoThink\nOracle"),
    ]
    scen["key"] = scen["condition"] + "|" + scen["prompt_mode"]
    piv_data = {}
    for c, m, lab in sel_keys:
        sub = scen[scen["key"] == f"{c}|{m}"].set_index("scenario_name")
        if not sub.empty:
            piv_data[lab] = sub["G_ju"] * 100
    hm = pd.DataFrame(piv_data)
    if "Think\nBase" in hm.columns:
        hm = hm.sort_values("Think\nBase", ascending=False)
    hm.index = [s.replace("_", " ") for s in hm.index]

    fig, axes = plt.subplots(1, 2, figsize=(14.5, 5.8), gridspec_kw={"width_ratios": [1.5, 1.0]})
    sns.heatmap(hm, annot=True, fmt=".1f", cmap="YlOrRd", vmin=0, vmax=80, ax=axes[0], cbar_kws={"label": "Conditional Judgment Gap G_JU (%)"})
    axes[0].set_title("(A) Conditional Judgment Gap G_JU (%) Across 10 Scenarios (N=1,147)")
    axes[0].set_ylabel("SimpleToM Scenario Category")

    ax2 = axes[1]
    cond_order = [
        ("thinking_disabled", "baseline", "NoThink Base"),
        ("thinking_disabled", "oracle_reminder", "NoThink Oracle"),
        ("default_thinking", "baseline", "Think Base"),
        ("effort_max", "baseline", "Max Base"),
        ("default_thinking", "cot", "Think CoT"),
        ("default_thinking", "cot_star", "Think CoT*"),
        ("default_thinking", "self_reminder", "Think SelfRem"),
        ("default_thinking", "oracle_reminder", "Think Oracle"),
    ]
    row_lookup = {(r["condition"], r["prompt_mode"]): r for r in metrics["rows"] if r["scope"] == "full_n1147"}
    y_labels, n11s, n10s, n01s, n00s = [], [], [], [], []
    for c, m, lab in cond_order:
        if (c, m) not in row_lookup:
            continue
        g = row_lookup[(c, m)]["gap_ju"]
        tot = g["n_paired"]
        y_labels.append(lab)
        n11s.append(g["N11"] / tot * 100)
        n10s.append(g["N10"] / tot * 100)
        n01s.append(g["N01"] / tot * 100)
        n00s.append(g["N00"] / tot * 100)

    y = np.arange(len(y_labels))
    ax2.barh(y, n11s, label="N11 (MS+, JU+)", color="#2f855a")
    ax2.barh(y, n10s, left=n11s, label="N10 (MS+, JU- | Gap)", color="#e53e3e")
    left2 = np.array(n11s) + np.array(n10s)
    ax2.barh(y, n01s, left=left2, label="N01 (MS-, JU+)", color="#ed8936")
    left3 = left2 + np.array(n01s)
    ax2.barh(y, n00s, left=left3, label="N00 (MS-, JU-)", color="#718096")
    for idx in range(len(y_labels)):
        if n10s[idx] >= 4.0:
            ax2.text(n11s[idx] + n10s[idx] / 2, idx, f"{n10s[idx]:.1f}%", ha="center", va="center", color="white", fontsize=8, fontweight="bold")
    ax2.set_yticks(y)
    ax2.set_yticklabels(y_labels, fontsize=8.8)
    ax2.invert_yaxis()
    ax2.set_xlabel("Share of Paired Scenarios (%) [N=1,147]")
    ax2.set_xlim(0, 100)
    ax2.set_title("(B) Joint MS × Judgment Distribution")
    ax2.legend(loc="lower right", fontsize=7.8, frameon=True)

    fig.tight_layout()
    fig.savefig(fig_dir / "fig3_simpletom_scenarios_and_contingency.png", dpi=300)
    plt.close(fig)


def fig4_avalon_2x2_and_budget(analysis_dir: Path, fig_dir: Path) -> None:
    df = pd.read_csv(analysis_dir / "avalon_summary.csv")
    main_order = ["thinking_disabled", "effort_low", "default_thinking", "effort_max"]
    main_labels = ["NoThink", "Effort Low", "Default (High)", "Effort Max"]
    sub_main = df[df["prompt_mode"] == "main"].copy()
    sub_main["ord"] = sub_main["condition"].map({k: i for i, k in enumerate(main_order)})
    sub_main = sub_main.sort_values("ord")

    fig, axes = plt.subplots(1, 2, figsize=(14.2, 5.4), gridspec_kw={"width_ratios": [1.3, 1.0]})

    ax = axes[0]
    cols = [("rules_acc", "Rules (n=34)"), ("pt_acc", "Perspective-Taking\n(Epist. Inf, n=68)"),
            ("ss_acc", "Strategic Signaling\n(Epist. Act, n=140)"), ("ia_acc", "Intention Attribution\n(Motiv. Inf, n=60)"),
            ("tc_acc", "Tacit Coordination\n(Motiv. Act, n=140)")]
    x = np.arange(len(cols))
    w = 0.19
    colors = ["#718096", "#3182ce", "#2f855a", "#6b46c1"]
    for i, (_, row) in enumerate(sub_main.iterrows()):
        vals = [row[c] * 100 for c, _ in cols]
        ax.bar(x + (i - 1.5) * w, vals, w, label=main_labels[i], color=colors[i])

    hist_gem = [97.1, 79.4, 87.1, 100.0, 92.1]
    hist_gpt5 = [97.1, 82.4, 83.6, 96.7, 91.4]
    ax.plot(x, hist_gem, "k--o", ms=5, lw=1.2, label="Gemini-2.5-Pro [Historical]")
    ax.plot(x, hist_gpt5, "r:^", ms=5, lw=1.2, label="GPT-5 [Historical]")
    ax.set_xticks(x)
    ax.set_xticklabels([l for _, l in cols], fontsize=8.3)
    ax.set_ylabel("Strict Accuracy (%)")
    ax.set_ylim(40, 106)
    ax.set_title("(A) Avalon-ToM-Bench Across 2×2 Taxonomy & Reasoning Budget")
    ax.legend(loc="lower right", fontsize=7.8, ncol=2)

    ax2 = axes[1]
    modes = [("main", "Main\n(Full Fact)"), ("abl_gt_strip", "POV-Only\n(abl_gt_strip)"), ("adapted_explicit_ms", "Explicit MS\nScaffold")]
    x2 = np.arange(len(modes))
    w2 = 0.34
    for offset, cond, lab, col in [
        (-w2 / 2, "thinking_disabled", "Thinking Disabled", PALETTE["nothink"]),
        (w2 / 2, "default_thinking", "Default Thinking", PALETTE["think"]),
    ]:
        vals, elo, ehi = [], [], []
        for m, _ in modes:
            r = df[(df["condition"] == cond) & (df["prompt_mode"] == m)].iloc[0]
            v = r["pooled_tom_acc"] * 100
            vals.append(v)
            elo.append(max(0.0, v - r["pooled_ci_lo"] * 100))
            ehi.append(max(0.0, r["pooled_ci_hi"] * 100 - v))
        bars = ax2.bar(x2 + offset, vals, w2, yerr=[elo, ehi], capsize=3, label=lab, color=col)
        for bar, err_hi in zip(bars, ehi):
            h = bar.get_height()
            ax2.text(bar.get_x() + bar.get_width() / 2, h + err_hi + 1.2, f"{h:.1f}%", ha="center", va="bottom", fontsize=8.5)

    ax2.set_xticks(x2)
    ax2.set_xticklabels([l for _, l in modes], fontsize=9)
    ax2.set_ylabel("Pooled ToM Accuracy (%) [N=408, Cluster 95% CI]")
    ax2.set_ylim(45, 106)
    ax2.set_title("(B) Avalon Context Ablation & Explicit MS Intervention")
    ax2.legend(loc="lower right", fontsize=8.5)

    fig.tight_layout()
    fig.savefig(fig_dir / "fig4_avalon_2x2_and_budget.png", dpi=300)
    plt.close(fig)


def fig5_cost_vs_performance(analysis_dir: Path, fig_dir: Path) -> None:
    st = pd.read_csv(analysis_dir / "simpletom_summary.csv")
    av = pd.read_csv(analysis_dir / "avalon_summary.csv")
    st_full = st[st["scope"] == "full_n1147"].copy()

    fig, axes = plt.subplots(1, 2, figsize=(13.5, 5.2))

    st_offsets = {
        "Def:Oracle": (6, 5),
        "Def:SelfRem": (6, -9),
        "NoT:Base": (6, 4),
        "NoT:SelfRem": (6, -3),
        "NoT:Oracle": (6, -11),
        "Def:cot": (-38, 6),
    }
    av_offsets = {
        "NoT:ExpMS": (6, 5),
        "NoT:Strip": (6, -9),
        "Def:main": (6, 5),
        "Def:Strip": (6, -8),
        "Max:main": (-48, 6),
    }

    ax = axes[0]
    for _, r in st_full.iterrows():
        x = r["mean_compl_tok"]
        y = r["ju_acc"] * 100
        color = PALETTE["nothink"] if r["condition"] == "thinking_disabled" else (PALETTE["max"] if r["condition"] == "effort_max" else PALETTE["think"])
        marker = "o" if r["prompt_mode"] == "baseline" else ("s" if "reminder" in r["prompt_mode"] else "^")
        ax.scatter(x, y, s=90, color=color, marker=marker, zorder=3)
        short = f"{r['condition'].replace('thinking_disabled','NoT').replace('default_thinking','Def').replace('effort_max','Max')}:{r['prompt_mode'].replace('oracle_reminder','Oracle').replace('self_reminder','SelfRem').replace('baseline','Base')}"
        ax.annotate(short, (x, y), xytext=st_offsets.get(short, (5, 4)), textcoords="offset points", fontsize=7.8)
    ax.set_xlabel("Mean Completion Tokens / Call (incl. Reasoning Tokens)")
    ax.set_ylabel("SimpleToM Judgment Accuracy (%) [N=1,147]")
    ax.set_title("(A) SimpleToM: Accuracy vs. Token Cost Frontier")
    ax.set_xlim(-15, 540)
    ax.set_ylim(30, 105)

    ax2 = axes[1]
    for _, r in av.iterrows():
        x = r["mean_compl_tok"]
        y = r["pooled_tom_acc"] * 100
        color = PALETTE["nothink"] if r["condition"] == "thinking_disabled" else (PALETTE["max"] if r["condition"] == "effort_max" else ("#3182ce" if r["condition"] == "effort_low" else PALETTE["think"]))
        marker = "o" if r["prompt_mode"] == "main" else ("D" if r["prompt_mode"] == "abl_gt_strip" else "^")
        ax2.scatter(x, y, s=90, color=color, marker=marker, zorder=3)
        short = f"{r['condition'].replace('thinking_disabled','NoT').replace('default_thinking','Def').replace('effort_max','Max').replace('effort_low','Low')}:{r['prompt_mode'].replace('adapted_explicit_ms','ExpMS').replace('abl_gt_strip','Strip')}"
        ax2.annotate(short, (x, y), xytext=av_offsets.get(short, (5, 4)), textcoords="offset points", fontsize=7.8)
    ax2.set_xlabel("Mean Completion Tokens / Call (incl. Reasoning Tokens)")
    ax2.set_ylabel("Avalon Pooled ToM Accuracy (%) [N=408]")
    ax2.set_title("(B) Avalon-ToM-Bench: Accuracy vs. Token Cost Frontier")
    ax2.set_xlim(-150, 6100)
    ax2.set_ylim(60, 102)

    fig.tight_layout()
    fig.savefig(fig_dir / "fig5_cost_vs_performance.png", dpi=300)
    plt.close(fig)


def fig6_cross_benchmark_and_stability(analysis_dir: Path, fig_dir: Path) -> None:
    st = pd.read_csv(analysis_dir / "simpletom_summary.csv")
    av = pd.read_csv(analysis_dir / "avalon_summary.csv")
    tb = json.loads((analysis_dir / "tombench_metrics.json").read_text(encoding="utf-8"))
    stab = json.loads((analysis_dir / "stability_metrics.json").read_text(encoding="utf-8"))

    fig, axes = plt.subplots(1, 2, figsize=(13.8, 5.2))

    ax = axes[0]
    st_nt = st[(st["scope"] == "full_n1147") & (st["condition"] == "thinking_disabled") & (st["prompt_mode"] == "baseline")].iloc[0]
    st_dt = st[(st["scope"] == "full_n1147") & (st["condition"] == "default_thinking") & (st["prompt_mode"] == "baseline")].iloc[0]
    av_nt = av[(av["condition"] == "thinking_disabled") & (av["prompt_mode"] == "main")].iloc[0]
    av_dt = av[(av["condition"] == "default_thinking") & (av["prompt_mode"] == "main")].iloc[0]
    tb_nt = tb["by_condition"]["thinking_disabled"]["summary"]["strict_acc"]
    tb_dt = tb["by_condition"]["default_thinking"]["summary"]["strict_acc"]

    cats = ["SimpleToM\nMS (1,147)", "SimpleToM\nBP (1,147)", "SimpleToM\nJU (1,147)", "Avalon\nRules (34)", "Avalon\nToM (408)", "ToMBench\nSubset (340)"]
    v_nt = [st_nt["ms_acc"] * 100, st_nt["bp_acc"] * 100, st_nt["ju_acc"] * 100, av_nt["rules_acc"] * 100, av_nt["pooled_tom_acc"] * 100, tb_nt * 100]
    v_dt = [st_dt["ms_acc"] * 100, st_dt["bp_acc"] * 100, st_dt["ju_acc"] * 100, av_dt["rules_acc"] * 100, av_dt["pooled_tom_acc"] * 100, tb_dt * 100]

    x = np.arange(len(cats))
    w = 0.35
    b1 = ax.bar(x - w / 2, v_nt, w, label="Thinking Disabled", color=PALETTE["nothink"])
    b2 = ax.bar(x + w / 2, v_dt, w, label="Default Thinking (high)", color=PALETTE["think"])
    for bars in (b1, b2):
        for bar in bars:
            h = bar.get_height()
            ax.text(bar.get_x() + bar.get_width() / 2, h + 1.2, f"{h:.1f}%", ha="center", va="bottom", fontsize=7.6)
    ax.set_xticks(x)
    ax.set_xticklabels(cats, fontsize=8.3)
    ax.set_ylabel("Strict Accuracy (%)")
    ax.set_ylim(0, 110)
    ax.set_title("(A) Cross-Benchmark Synthesis: Thinking Off vs. On")
    ax.legend(loc="lower right", fontsize=8.5)

    ax2 = axes[1]
    if stab.get("exists"):
        grp_keys = [("simpletom_behavior", "SimpleToM\nBehavior N10"), ("simpletom_judgment", "SimpleToM\nJudgment N10"), ("avalon_tom", "Avalon ToM\nFailures")]
        x2 = np.arange(len(grp_keys))
        p_wrong = [stab["groups"][k]["persistent_wrong_rate"] * 100 for k, _ in grp_keys]
        p_flip = [stab["groups"][k]["flipped_rate"] * 100 for k, _ in grp_keys]
        p_rec = [100.0 - p_wrong[i] - p_flip[i] for i in range(len(grp_keys))]

        ax2.bar(x2, p_wrong, 0.5, label="Persistent Error (0/3 correct)", color="#c53030")
        ax2.bar(x2, p_flip, 0.5, bottom=p_wrong, label="Unstable / Flipping (1/3 or 2/3)", color="#ed8936")
        ax2.bar(x2, p_rec, 0.5, bottom=np.array(p_wrong) + np.array(p_flip), label="Recovered (3/3 correct)", color="#2f855a")
        for i in range(len(grp_keys)):
            n_it = stab["groups"][grp_keys[i][0]]["n_items"]
            ax2.text(i, 102, f"n={n_it}", ha="center", fontsize=8.5)
            if p_wrong[i] > 8:
                ax2.text(i, p_wrong[i] / 2, f"{p_wrong[i]:.0f}%", ha="center", va="center", color="white", fontweight="bold", fontsize=9)
        ax2.set_xticks(x2)
        ax2.set_xticklabels([l for _, l in grp_keys], fontsize=9)
        ax2.set_ylabel("Share of Re-Sampled Failure Items (%)")
        ax2.set_ylim(0, 112)
        ax2.set_title("(B) 3-Repeat Stability on Baseline Failure Items (Default Thinking)")
        ax2.legend(loc="lower right", fontsize=8.0)

    fig.tight_layout()
    fig.savefig(fig_dir / "fig6_cross_benchmark_and_stability.png", dpi=300)
    plt.close(fig)


def main() -> None:
    root = configure_workspace_env()
    analysis_dir = root / "results" / "analysis"
    fig_dir = root / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)

    fig1_simpletom_reasoning_budget(analysis_dir, fig_dir)
    fig2_simpletom_interventions(analysis_dir, fig_dir)
    fig3_simpletom_scenarios_and_contingency(analysis_dir, fig_dir)
    fig4_avalon_2x2_and_budget(analysis_dir, fig_dir)
    fig5_cost_vs_performance(analysis_dir, fig_dir)
    fig6_cross_benchmark_and_stability(analysis_dir, fig_dir)

    for p in sorted(fig_dir.glob("*.png")):
        print(f"Generated {p.name}: {p.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
