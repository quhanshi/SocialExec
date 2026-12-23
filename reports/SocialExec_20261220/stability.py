"""Drop one entire board, deck or RHS seed at a time on an already verified snapshot."""
from collections import defaultdict
import csv
from datetime import datetime
from math import isclose
from pathlib import Path
from statistics import fmean

HERE = Path(__file__).resolve().parent
WEIGHTS = (4, 5)


def load(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def indexed(rows):
    by_run = defaultdict(dict)
    methods = defaultdict(set)
    for row in rows:
        run = row["run"]
        pair = by_run[run].setdefault(row["pair_key"], {})
        arm = row["arm"]
        if arm in pair:
            raise ValueError("Duplicate arm in one unit")
        methods[run].add(arm)
        pair[arm] = row
    for run, groups in by_run.items():
        for pair in groups.values():
            if set(pair) != methods[run]:
                raise ValueError("Incomplete plan")
            for k in ("item_id", "seat", "partner", "benchmark", "repeat"):
                if len({r[k] for r in pair.values()}) != 1:
                    raise ValueError(f"Condition mismatch in {run} at {k}")
    return by_run


def measures(pairs):
    def total(i, key):
        return sum(int(pair[i][key]) for pair in pairs)
    stats = dict(n=len(pairs), delta=fmean(float(a["score"]) - float(b["score"]) for a, b in pairs))
    for k in ("input_tokens", "output_tokens"):
        stats["delta_" + k] = (total(0, k) - total(1, k)) / len(pairs)
    for w in WEIGHTS:
        def cost(i):
            return total(i, "input_tokens") + w * total(i, "output_tokens")
        stats[f"ratio_{w}"] = cost(0) / cost(1) if cost(1) else None
    return stats


def sensitivity(plan, contrast):
    left, right = contrast["contrast"].split("-")
    groups = [g for g in plan.values() if contrast["partner"] in ("ALL", g[left]["partner"])]
    pairs = [(g[left], g[right]) for g in groups if all(r["status"] == "valid" for r in g.values())]
    items = sorted({a["item_id"] for a, _ in pairs})
    if len(pairs) != int(contrast["n"]) or len(items) != int(contrast["items"]):
        raise ValueError("Tables have different populations. Regenerate the snapshot.")
    base = measures(pairs)
    if not isclose(base["delta"], float(contrast["mean"]), abs_tol=1e-8):
        raise ValueError("Score mismatch")
    for w in WEIGHTS:
        ratio = base["ratio_" + str(w)]
        if ratio is not None and not isclose(ratio, float(contrast[f"weighted_ratio_{w}"]), abs_tol=1e-8):
            raise ValueError("Token ratio mismatch")
    ident = {k: contrast[k] for k in ("batch", "run", "benchmark", "partner", "contrast")}
    summary = {**ident, "planned": len(groups), "items": len(items), **base}
    omitted = []
    if len(items) > 1:
        for key in items:
            keep = [p for p in pairs if p[0]["item_id"] != key]
            omitted.append({**ident, "removed": key, "excluded": len(pairs)-len(keep), **measures(keep)})
        for metric in ("delta", "ratio_4", "ratio_5"):
            xs = [r[metric] for r in omitted]
            if None not in xs:
                summary[metric + "_min"] = min(xs)
                summary[metric + "_max"] = max(xs)
    return summary, omitted


def write(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader()
        writer.writerows(rows)


def render(rows, stamp):
    lines = ["# 拿掉一个完整开局后结论是否还成立", "",
             f"整局数据取自 {stamp} 的[主表](RESULTS.md)。按同批全部方法均可计分的交集核对分母、均差和用量比。只比较两组直接差值。", "",
             "每次拿掉一整盘 CT 棋盘、一个 Hanabi 牌序或一个 RHS 种子，包括其所有对手和座位，再按剩余配对等权重算均差与用量比。"
             "表中范围是这些复算结果的最小值与最大值。得分范围跨过零表示方向依赖开局，用量比低于 1 表示左组省用量。范围只描述开局敏感性。"
             "不足两个开局时不报范围。尚未配齐的批次另列，短局和自动接管局可能先完成。", "",
             "输入差与输出差按每局左组减右组计算，推理已包含在输出中。用量比用输入加 4 或 5 倍输出计算，不含缓存折扣与废弃尝试。"
             "[按搭档的汇总](full/stability.csv)及[每次移除详情](full/omit_item.csv)保留底数。"]
    def span(r, k):
        if k + "_min" not in r:
            return "—"
        return f"{r[k+'_min']:.2f} 到 {r[k+'_max']:.2f}"
    for complete in (True, False):
        lines.extend(["", "## " + ("全部配齐" if complete else "仅部分配齐"), "",
                      "| 批次 · 任务 | 左减右 | 配对 / 计划 | 开局 | 得分均差 | 拿掉一个开局后 | 输入差 | 输出差 | 4 倍用量比范围 | 5 倍用量比范围 |",
                      "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"])
        for r in rows:
            if r["partner"] != "ALL" or (r["planned"] == r["n"]) != complete:
                continue
            lines.append(f"| {r['batch']} · {r['benchmark']} | {r['contrast']} | {r['n']} / {r['planned']} | "
                         f"{r['items']} | {r['delta']:+.2f} | {span(r, 'delta')} | {r['delta_input_tokens']:+,.0f} | "
                         f"{r['delta_output_tokens']:+,.0f} | {span(r, 'ratio_4')} | {span(r, 'ratio_5')} |")
    return "\n".join(lines) + "\n"


def main():
    path = HERE / "full"
    plan = indexed(load(path / "episodes.csv"))
    rows, omitted = [], []
    for c in load(path / "common_differences.csv"):
        if c["contrast"].startswith("("):
            continue
        row, cases = sensitivity(plan[c["run"]], c)
        rows.append(row)
        omitted.extend(cases)
    stamp = datetime.fromtimestamp((path / "episodes.csv").stat().st_mtime).astimezone()
    write(path / "stability.csv", rows)
    write(path / "omit_item.csv", omitted)
    (HERE / "STABILITY.md").write_text(render(rows, stamp.isoformat(timespec="seconds")), encoding="utf-8")
    print(f"Verified {len(rows)} comparisons, recomputed {len(omitted)} omitted items")


if __name__ == "__main__":
    main()
