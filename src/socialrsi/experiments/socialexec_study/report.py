"""Local scorer-side exports. Development and scripted outputs never update paper tables."""

from __future__ import annotations

from collections import Counter, defaultdict
import csv
import io
from pathlib import Path
from uuid import uuid4

from socialrsi.runtime.storage import save_snapshot

from . import hanabi, rhs
from .common import encode, require
from .journal import Journal, totals


def atomic_text(path, lines):
    tmp = path.with_suffix("." + uuid4().hex + ".tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="") as out:
            out.writelines(lines)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def summarize(spec, status, results, costs):
    jobs = list(spec["jobs"].values())
    suite = spec["suite"]
    if suite == "rhs":
        tables = rhs.summarize(jobs, results)
    elif suite == "hanabi":
        tables = hanabi.summarize(jobs, results)
    else:
        from .statistics import summarize as games

        tables = games(jobs, results)
    return {
        "development_only": True,
        "mode": status["mode"],
        "status": status,
        "protocol": spec["protocol"],
        "tables": tables,
        "by_job": costs,
    }


def fmt(v):
    if v is None:
        return "—"
    if isinstance(v, dict) and "n" in v:
        return f"{v['n']}/{v['d']}" + (f" ({v['value']:.1%})" if v["d"] else "")
    if isinstance(v, float):
        return f"{v:.5f}"
    if isinstance(v, list):
        return "[" + ", ".join(fmt(x) for x in v) + "]"
    return str(v)


def markdown(report):
    status, tables = report["status"], report["tables"]
    mode = "脚本验证" if status["mode"] == "scripted" else "模型开发验证"
    lines = [
        f"# SocialExec {status['suite']} · {mode}",
        "",
        "本批只用于开发验证，不写入论文正式结果表。空分母和无法估计的区间用 — 表示。",
        "",
        f"完成 {status['completed']}/{status['jobs']} 个调度单元，网关请求 {status['gateway_requests']} 次，"
        f"重试 {status['retries']} 次，失败 {status['failed_requests']} 次，其中解析失败 {status['parse_failures']} 次。",
        f"已报告费用 {status['reported_usd']} 美元，拒绝且无收费记录 {status['rejected_without_charge']} 次，"
        f"按官方高峰价格估计 {status['estimated_usd']} 美元，"
        f"其他未报价 {status['unpriced']} 次，"
        f"在途预留 {status['held_usd']} 美元，合计记账 {status['booked_usd']}/{status['budget_usd']} 美元。",
        "",
    ]
    if report.get("protocol", {}).get("provider") == "amd":
        p = report["protocol"]
        usage = status["usage"]
        lines[-2] = (
            f"AMD {p['model']} · {p['shard']} · {p['effort']}。"
            f"输入 {usage.get('input_tokens', 0)} token，输出 {usage.get('output_tokens', 0)} token。"
            "账户每日额度按 AMD points 记录。"
        )
        if change := p.get("sampling_change"):
            lines += [
                f"请求编号至 {change['last_previous_id']}（含）使用 medium、温度 0，"
                "随后使用 high 并省略温度。AMD 将两者映射到同一推理档位。"
                "下表跨温度设置汇总，逐局标记见 games.csv 的 sampling 列。", ""
            ]
    if status.get("budget_cny"):
        lines += [
            f"人民币预算 {status['budget_cny']} 元，按高峰单价估计 {status['estimated_cny']} 元，"
            f"在途预留 {status['held_cny']} 元，合计记账 {status['booked_cny']} 元。"
            "人民币和美元各自按官方价目表核算，不重复相加。",
            "",
        ]
    if status["unfinished"]:
        lines += ["未完成单元为 " + "、".join(status["unfinished"]) + "。", ""]
    if status["suite"] == "rhs":
        lines += [
            "分母按共同前史计算。四个评分点齐全才纳入检出或误报统计。延迟只对已检出路径取均值。",
            "",
            "|噪声|组别|路径|误报或检出|未检出|首次延迟|概率 MSE|Brier|有效预测|",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for noise, block in tables.items():
            for arm in rhs.ARMS:
                for name in ("stable", "switch"):
                    item = block[arm][name]
                    values = [
                        noise,
                        arm,
                        name,
                        item.get("false_alarm", item.get("detected")),
                        item.get("missed"),
                        item.get("delay"),
                        item["probability_mse"],
                        item["brier"],
                        item["coverage"],
                    ]
                    lines.append("|" + "|".join(map(fmt, values)) + "|")
    elif status["suite"] == "hanabi":
        lines += [
            f"询问后登记计划的起点为 {fmt(tables['registered'])}。两条路径都可评分时才计入成对起点。"
            f"三组均可配对的起点为 {fmt(tables['all_reviews_paired'])}。",
            "",
            "|复查|按期落实|失效误执行|可核验知行脱节|可判定路径|成对起点|待核实理由|",
            "|---|---|---|---|---|---|---|",
        ]
        for arm in hanabi.REVIEWS:
            values = [arm] + [
                tables[arm][k]
                for k in ("followed", "mistaken", "gap", "decidable", "paired_starts", "needs_adjudication")
            ]
            lines.append("|" + "|".join(map(fmt, values)) + "|")
        lines += ["", "主动计划和代码维护意图单列在整局记录中。未登记或无法核验的计划不补抽。"]
    else:
        lines += ["先计算同条件分差，再在独立开局内平均。区间按开局有放回重采样 10,000 次。小样本仅作描述。"]
        if report.get("protocol", {}).get("primary") == "HistoryReplay":
            lines += [
                "半正式整局验证。HistoryReplay 为 SocialExec H，模型可授权程序连续行动。"
                "四主组为 HistoryReplay、Text、Program 和 Generic。H 的工具次数统计 pytest 测试次数。",
                "分机报告只含每个开局的一个席位。合并两机后按开局聚类重新计算配对区间。",
            ]
        for name, block in tables.items():
            lines += [
                "",
                f"## {name}",
                "",
                "|组别|开局等权均分|有效局|技术失败/已结束|有效局逻辑调用|有效局工具操作|",
                "|---|---|---|---|---|---|",
            ]
            for arm, item in block["arms"].items():
                lines.append(
                    "|"
                    + "|".join(
                        map(
                            fmt,
                            [
                                arm,
                                item["mean"],
                                item["coverage"],
                                item["technical_failure"],
                                item["model_calls"],
                                item["tools"],
                            ],
                        )
                    )
                    + "|"
                )
            if not block["paired"]:
                continue
            lines += [
                "",
                "|配对|开局数|有效条件|平均分差|95% 区间|胜平负|四主组齐全时的均差|所有组齐全时的均差|",
                "|---|---|---|---|---|---|---|---|",
            ]
            for label, item in block["paired"].items():
                lines.append(
                    "|"
                    + "|".join(
                        map(
                            fmt,
                            [
                                label,
                                item["openings"],
                                item["conditions"],
                                item["mean"],
                                item["bootstrap95"],
                                item["win_draw_loss"],
                                item["four_arm_common"]["mean"],
                                item["all_arm_common"]["mean"],
                            ],
                        )
                    )
                    + "|"
                )
    return "\n".join(lines) + "\n"


def export(root: Path):
    with Journal(root) as db:
        # One consistent read transaction, including when the operator reports a paused batch.
        db.db.execute("BEGIN")
        spec, status, results = db.get("manifest"), db.status(), db.results()
        grouped = defaultdict(list)
        change = spec["protocol"].get("sampling_change")
        sampling = {}

        def requests():
            for r in db.export():
                if change:
                    label = "temperature_0" if r["id"] <= change["last_previous_id"] else "provider_default"
                    r["sampling"] = label
                    if sampling.setdefault(r["job"], label) != label:
                        sampling[r["job"]] = "mixed"
                grouped[r["job"]].append(
                    {
                        k: r[k] if k != "usage" else encode(r[k]) if r[k] else None
                        for k in (
                            "state",
                            "http",
                            "ordinal",
                            "reserved",
                            "cost",
                            "charge",
                            "usage",
                            "estimate",
                        )
                    } | {"has_text": bool(r.get("reasoning_content"))}
                )
                yield encode(r) + "\n"

        atomic_text(root / "requests.jsonl", requests())
        amd = spec["protocol"].get("provider") == "amd"
        costs = {k: totals(grouped[k], amd=amd) for k in spec["jobs"]}
    report = summarize(spec, status, results, costs)
    save_snapshot(root / "report.json", report)
    save_snapshot(root / "results.json", results)
    atomic_text(root / "report.md", [markdown(report)])
    if spec["suite"] in ("pilot", "screen", "external"):
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "condition",
                "benchmark",
                "base_unit",
                "seat",
                "partner",
                "arm",
                "score",
                "failure",
                "attempts",
                "retries",
                "reported_usd",
                "estimated_usd",
                "estimated_cny",
                "booked_cny",
                "booked_usd",
            ] + (["input_tokens", "output_tokens"] if amd else []) + (["sampling"] if change else [])
        )
        for key, spec_row in spec["jobs"].items():
            result = results.get(key, {})
            writer.writerow(
                [spec_row[k] for k in ("condition", "benchmark", "base_unit", "seat", "partner", "arm")]
                + [result.get("score"), result.get("failure", "" if result else "unfinished")]
                + [
                    costs[key][k]
                    for k in (
                        "attempts",
                        "retries",
                        "reported_usd",
                        "estimated_usd",
                        "estimated_cny",
                        "booked_cny",
                        "booked_usd",
                    )
                ] + ([costs[key]["usage"].get(k, 0) for k in ("input_tokens", "output_tokens")] if amd else [])
                + ([sampling.get(key, "no_requests")] if change else [])
            )
        atomic_text(root / "games.csv", [buf.getvalue()])
    return report


def compare_external(root, external):
    """Pair only exact matches from the two development runs. Never merge budgets."""
    from .statistics import summarize as games

    def snapshot(path):
        with Journal(path) as db:
            db.db.execute("BEGIN")
            return db.get("manifest"), db.status(), db.results()

    base, main_status, main_rows = snapshot(root)
    extra, other_status, other_rows = snapshot(external)
    require(
        base["suite"] in ("pilot", "screen") and extra["suite"] == "external",
        "compare needs a pilot or screen and an external run",
    )
    require(base["protocol"] == extra["protocol"], "incompatible run protocols")
    require(not base["jobs"].keys() & extra["jobs"].keys(), "overlapping methods")
    for spec in extra["jobs"].values():
        text = base["jobs"].get(spec["condition"] + "/Text")
        require(text and {**spec, "arm": "Text"} == text, "unmatched external opening")
    jobs = list(base["jobs"].values()) + list(extra["jobs"].values())
    report = dict(
        development_only=True,
        mode=base["protocol"]["mode"],
        protocol=base["protocol"],
        batches={root.name: main_status, external.name: other_status},
        tables=games(jobs, {**main_rows, **other_rows}),
    )
    target = root / ("compare_" + external.name + ".json")
    save_snapshot(target, report)
    return dict(
        report=str(target),
        new_gateway_requests=0,
        paired={k: {a: v["conditions"] for a, v in b["paired"].items()} for k, b in report["tables"].items()},
    )
