"""Rebuild the report figures using only the published aggregates."""
import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
from matplotlib import font_manager, pyplot as plt

OUT = Path(__file__).resolve().parents[1]
FIG = OUT / "figures"
fonts = {f.name for f in font_manager.fontManager.ttflist}
plt.rcParams.update({
    "font.family": next(f for f in ("Microsoft YaHei", "Noto Sans CJK SC", "PingFang SC",
                                    "SimHei", "Source Han Sans SC", "Noto Sans CJK JP") if f in fonts),
    "font.size": 11, "axes.unicode_minus": False, "text.color": "#18364b",
    "axes.labelcolor": "#18364b", "ytick.color": "#18364b", "xtick.color": "#526879",
})
TEAL, BLUE = "#00857a", "#3f639c"


def read(name):
    with (FIG / name).open(encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def panel(title, labels):
    fig, ax = plt.subplots(figsize=(9, 1.7 + .52 * len(labels)), layout="constrained")
    ax.set_title(title, loc="left", fontsize=15, pad=17, color="#18364b")
    ax.set_yticks(range(len(labels)), labels)
    ax.invert_yaxis()
    ax.tick_params(length=0, pad=7)
    ax.spines[:].set_visible(False)
    ax.set_axisbelow(True)
    ax.grid(axis="x", color="#dee6ed")
    return fig, ax


def save(fig, name):
    fig.savefig(FIG / name, dpi=160, facecolor="white")
    plt.close(fig)


def counts(name, title, rows, label, field):
    fig, ax = panel(title, [r[label] for r in rows])
    values = [int(r[field]) for r in rows]
    bars = ax.barh(range(len(rows)), values, color=TEAL, height=.58)
    ax.bar_label(bars, padding=6)
    ax.set_xlim(0, max(values) * 1.13)
    save(fig, name)


def main():
    data = read("../tables/pairwise_28_comparisons.csv")
    labels = {"base": "Base", "skill": "Skill", "exec": "Exec", "notes": "Notes",
              "self_refine": "Self-Refine", "voi_text": "VoI-Text", "voi_exec": "VoI-Exec",
              "codeact": "CodeAct"}
    pairs = []
    for r in data:
        if r["dimension"] != "all" or not r["ci20k_low_pp"]:
            continue
        a, b = r["left"], r["right"]
        delta, lo, hi = [float(r[k]) for k in ("delta_pp", "ci20k_low_pp", "ci20k_high_pp")]
        if a == "base":
            a, b, delta, lo, hi = b, a, -delta, -hi, -lo
        pairs.append((delta, lo, hi, labels[a] + " − " + labels[b]))
    pairs.sort(reverse=True)
    fig, ax = panel("通过率净差与 95% 场景整群区间（百分点）", [p[3] for p in pairs])
    ax.axvline(0, color="#708394", lw=1)
    for i, (delta, lo, hi, _) in enumerate(pairs):
        ax.plot([lo, hi], [i, i], color=BLUE, lw=1.6)
        ax.scatter(delta, i, color=TEAL, zorder=3)
        ax.text(hi + .7, i, f"{delta:+.2f}", va="center")
    ax.set_xlim(-19, 30)
    save(fig, "fig1_pairwise_delta_ci.png")

    data = read("fig2_workspace_timing_data.csv")
    fig, ax = panel("截至指定事件前最近一次己方发言的局数",
                    ["已写入", "更早轮已写入", "已跨轮回读", "已启动 Python"])
    for i, r in enumerate(data):
        values = [int(r[k]) for k in ("write", "earlier_write", "cross_read", "python")]
        label = ["成功，分享或重新参与", "失败，有明确脚本后果"][i]
        bars = ax.barh([j + (i - .5) * .38 for j in range(4)], values, height=.33,
                       color=[TEAL, BLUE][i], label=f"{label}（{r['located']}/{r['n']} 局）")
        ax.bar_label(bars, padding=4)
    ax.set_xlim(0, 17)
    ax.legend(loc="lower right", frameon=False)
    ax.set_xlabel("87 局失败没有该事件，未计入事件前统计。两种定位条件不同。")
    save(fig, "fig2_workspace_timing.png")

    data = read("fig4_tool_empty_sensitivity_data.csv")
    fig, ax = panel("每类工作区轮次的空发言率（%）", [r["tool_cat"] for r in data])
    for i, key in enumerate(("all", "excl4")):
        values = [float(r[key + "_empty_pct"]) for r in data]
        bars = ax.barh([j + (i - .5) * .38 for j in range(len(data))], values, height=.33,
                       color=[BLUE, TEAL][i], label=["全部 1,592 轮", "剔除四场景后 1,484 轮"][i])
        ax.bar_label(bars, labels=[f"{r[key + '_empty_n']}/{r[key + '_n']}" for r in data], padding=5)
    ax.set_xlim(0, 20)
    ax.legend(loc="upper right", frameon=False)
    save(fig, "fig4_tool_empty.png")
    counts("fig5_candidates.png", "127 局规则候选的主标签（局）",
           read("fig5_candidates_127_attribution_data.csv"), "label", "total_127")
    counts("fig3_revisions_326_breakdown.png", "Self-Refine 的 326 次修订（次）",
           read("fig3_revisions_326_data.csv"), "change_type", "n")


if __name__ == "__main__":
    main()
