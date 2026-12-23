"""Generate descriptive tables using only jointly scored units with an exact manifest match."""
import csv
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import fmean, median

from compare_runs import compare, write_csv

HERE = Path(__file__).resolve().parent
GROUPS = {
    "P3": [
        "runs/ct/ct_as012_screen_p3",
        "runs/hanabi/hanabi_as012_screen_p3",
        "runs/rhs/rhs_as012_screen_p3"
    ],
    "Fix": [
        "runs/rhs/rhs_s12_fixed_screen_v1"
    ],
    "P4": [
        "runs/ct/ct_as01234_screen_p4",
        "runs/hanabi/hanabi_as01234_screen_p4",
        "runs/rhs/rhs_as01234_screen_p4"
    ],
    "P5": [
        "runs/hanabi/hanabi_s0456_screen_p5",
        "runs/rhs/rhs_s0456_screen_p5"
    ],
    "P7": ["runs/ct/ct_s047_screen_p7", "runs/rhs/rhs_s047_screen_p7"],
    "P10": ["runs/rhs/rhs_s0vvb_screen_p10"],
    "P13": ["runs/hanabi/hanabi_s0th_eh_screen_p13"],
    "P14": ["runs/rhs/rhs_s48_screen_p14"],
    "P16": ["runs/rhs/rhs_s49_screen_p16"],
}
FOLDER = HERE / "full"
PRIMARY = {
    "P3": ("A-S0","S0-S1","S1-S2","S0-S2"),
    "Fix": ("S1-S2",),
    "P4": ("A-S0","S0-S1","S1-S2","S1-S3","S3-S4","S0-S4"),
    "P5": ("S0-S5","S4-S6","S0-S4","S5-S6"),
    "P7": ("S0-S4","S0-S7","S4-S7"),
    "P10": ("V-VB","S0-V","S0-VB"),
    "P13": ("S0-TH","TH-EH","S0-EH"),
    "P14": ("S4-S8",),
    "P16": ("S4-S9",),
}
METRICS = {
    "ct": ("deal", "actions"),
    "hanabi": ("life_exhausted","fireworks","focal_misses","partner_misses","critical_discards"),
    "rhs": ("win_rate","p_win","switch_rate"),
}


def common(rows):
    table = defaultdict(dict)
    for r in rows:
        group = table[r["pair_key"]]
        if r["arm"] in group:
            raise ValueError("Duplicate result")
        group[r["arm"]] = r
    arms = sorted(set(r["arm"] for r in rows))
    if not all(set(g) == set(arms) for g in table.values()):
        raise ValueError("Missing planned rows")
    return arms, [g for g in table.values() if all(r["status"] == "valid" for r in g.values())], len(table)


def mean(rs, k):
    return fmean(float(r[k]) for r in rs)


def collect(groups, run, label, benchmark, partner):
    def ids():
        return dict(run=run, batch=label, benchmark=benchmark, partner=partner, n=len(groups))
    if not groups:
        return [], []
    items = len(set(next(iter(g.values()))["item_id"] for g in groups))
    arms = []
    for arm in sorted(groups[0]):
        rs = [g[arm] for g in groups]
        rec = dict(**ids(), arm=arm, items=items)
        for k in ("score","decisions","elapsed_s","model_calls","bash_calls","bash_s","auto_decisions",
                  "tool_decisions","policy_installs","policy_replays","input_tokens","output_tokens",
                  "reasoning_tokens","extra_input_tokens","extra_output_tokens",*METRICS[benchmark]):
            rec[k] = mean(rs, k)
        if rec["decisions"]:
            for k in ("input_tokens","output_tokens","elapsed_s","auto_decisions","tool_decisions"):
                rec["per_decision_"+k] = rec[k] / rec["decisions"]
        arms.append(rec)
    differences = []
    for comparison in PRIMARY[label]:
        a,b = comparison.split("-")
        pairs = [(g[a],g[b]) for g in groups]
        diffs = [float(y["score"])-float(x["score"]) for x,y in pairs]
        row = dict(**ids(), items=items, contrast=b+"-"+a, mean=fmean(diffs), median=median(diffs),
                   wins=sum(d>0 for d in diffs), ties=sum(d==0 for d in diffs), losses=sum(d<0 for d in diffs))
        if len(diffs)>1:
            peak=max(abs(d) for d in diffs)
            rest=[(sum(diffs)-d)/(len(diffs)-1) for d in diffs if abs(d)==peak]
            row.update(trim_low=min(rest),trim_high=max(rest))
        for weight in (4,5):
            def tokens(r):
                return int(r["input_tokens"]) + weight*int(r["output_tokens"])
            row["weighted_ratio_"+str(weight)] = sum(tokens(y) for _,y in pairs) / max(1,sum(tokens(x) for x,_ in pairs))
        differences.append(row)
    if label=="P5":
        # Use this same intersection for all four contrasts.
        diffs=[float(g["S6"]["score"])-float(g["S4"]["score"])
              -float(g["S5"]["score"])+float(g["S0"]["score"]) for g in groups]
        differences.append(dict(**ids(),items=items,contrast="(S6-S4)-(S5-S0)",mean=fmean(diffs),median=median(diffs),
                                wins=sum(d>0 for d in diffs), ties=sum(d==0 for d in diffs), losses=sum(d<0 for d in diffs)))
    return arms, differences


def render():
    groups=defaultdict(list)
    with (FOLDER/"episodes.csv").open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            groups[r["run"]].append(r)
    stamp=datetime.fromtimestamp((FOLDER/"episodes.csv").stat().st_mtime).astimezone().isoformat(timespec="seconds")
    intro = ["# 同批全方法配齐的整局结果", "",
             f"数据快照 {stamp}。以每一批各项任务中所有方法均可计分的局面为分母。"
             "未结束的批次容易偏向提前清零或更快成交的局面。只用完整行评价整批表现。"
             "不同批次重复使用相同开局，不合成独立样本。", "",
             "A 是原始文本，S0 增加检查对方行为的提示，S1 再加 Bash，S2 在 S1 上加可运行策略。"
             "S3 在 S1 上加本座历史视图，S4 在 S3 上加能返回证据或动作的策略。"
             "S5 和 S6 分别给 S0 和 S4 增加一手预测。S7 只改写 S4 的工作区使用说明。"
             "V 和 VB 使用含字段例子的简明说明，VB 还提供模型自己写规则的历史检验。"
             "P13 的 TH 在 S0 上直接显示以往观测，EH 在 TH 上加 S3 的工作区。"
             "P14 的 S8 在 S4 连续自动出手 8 轮后复核一次。"
             "P16 的 S9 在 S4 上提示如何重用上次计算。"
             "P3 的 S2 有完整函数被重复包装的问题，Fix、P4 已处理。", "",
             "[按对手分解](full/common_arms.csv) · [配对差值和权重敏感性](full/common_differences.csv) · "
             "[移除完整开局](STABILITY.md) · "
             "[可用两两配对](full/comparisons.csv) · [所有异常或缺失](full/issues.csv) · [统计口径](COMPARE.md)", "",
             "| 批次与任务 | 完整条件 / 计划 | 有效局 / 计划 | A | S0 | S1 | S2 | S3 | S4 | S5 | S6 | S7 | V | VB | TH | EH | S8 | S9 |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    details = []
    records, comparisons, coverage = [], [], []
    for label,roots in GROUPS.items():
        for path in roots:
            run=Path(path).name
            rows=groups[run]
            bench=rows[0]["benchmark"]
            methods, ok, total=common(rows)
            matched_keys = {g[methods[0]]["pair_key"] for g in ok}
            for arm in methods:
                planned = [r for r in rows if r["arm"] == arm]
                excluded = [r for r in planned if r["pair_key"] not in matched_keys]
                failure = [r for r in excluded if r["issue"] == "parse_failed"]
                valid_only = sum(r["status"] == "valid" for r in excluded)
                missing = sum(r["status"] == "missing" for r in excluded)
                row = dict(batch=label, benchmark=bench, arm=arm, planned=len(planned),
                           matched=len(matched_keys), valid_unmatched=valid_only,
                           parse_failed=len(failure), missing=missing,
                           other=len(excluded)-missing-len(failure)-valid_only)
                for scope, entries in (("all",planned),("excluded",excluded),("parse_failed",failure)):
                    for metric in ("requests", "journal_input_tokens", "journal_output_tokens", "unknown_usage"):
                        row[scope+"_"+metric] = sum(int(item[metric] or 0) for item in entries)
                coverage.append(row)
            matched, effects=collect(ok,run,label,bench,"ALL")
            records.extend(matched)
            comparisons.extend(effects)
            scored=sum(r["status"]=="valid" for r in rows)
            values={r["arm"]:f"{r['score']:.2f}" for r in matched}
            cols=" | ".join(values.get(a,"—") for a in ("A","S0","S1","S2","S3","S4","S5","S6","S7","V","VB","TH","EH","S8","S9"))
            intro.append(f"| {label} {bench} | {len(ok)} / {total} | {scored} / {len(rows)} | {cols} |")
            for partner in sorted({r["partner"] for r in rows}):
                sample=[g for g in ok if g[methods[0]]["partner"]==partner]
                arms, ds=collect(sample,run,label,bench,partner)
                records.extend(arms)
                comparisons.extend(ds)
            if not matched:
                continue
            tag = "完整" if len(ok)==total else "部分"
            details.extend(["", f"## {label} {bench} · {tag}", "",
                f"共同样本为 {len(ok)} 组，来自 {matched[0]['items']} 个不同开局或种子。费用相关列使用每局均值。", "",
                "| 方法 | 得分 | 输入 | 输出 | 其中推理 | 模型请求 | Bash | 自动出手 | 用时秒 |",
                "|---|---:|---:|---:|---:|---:|---:|---:|---:|"])
            for r in matched:
                details.append(f"| {r['arm']} | {r['score']:.2f} | {r['input_tokens']:,.0f} | {r['output_tokens']:,.0f} | "
                               f"{r['reasoning_tokens']:,.0f} | {r['model_calls']:.1f} | {r['bash_calls']:.1f} | "
                               f"{r['auto_decisions']:.1f} | {r['elapsed_s']:.0f} |")
            details.extend(["","| 左组减右组 | 均差 | 中位差 | 胜 / 平 / 负 | 去掉一组最大绝对差 | 4 倍 / 5 倍权重用量比 |",
                            "|---|---:|---:|---:|---:|---:|"])
            for r in effects:
                trimmed=ratio="—"
                if "trim_low" in r:
                    trimmed=f"{r['trim_low']:+.2f}"
                    if r["trim_high"]!=r["trim_low"]:
                        trimmed+=f" 至 {r['trim_high']:+.2f}"
                if "weighted_ratio_4" in r:
                    ratio=f"{r['weighted_ratio_4']:.2f} / {r['weighted_ratio_5']:.2f}"
                details.append(f"| {r['contrast']} | {r['mean']:+.2f} | {r['median']:+.2f} | "
                               f"{r['wins']} / {r['ties']} / {r['losses']} | {trimmed} | {ratio} |")
    intro.extend(["","推理计入输出。用量比以左组的「输入 + 权重 × 输出」除以右组同一总量。"
                  "4 和 5 为输出相对输入的假设单价倍数，未按缓存打折。实际账户变化见[用量](USAGE.md)。"
                  "去掉最大绝对分差时，如有并列，列出各去掉其中一组的结果范围。"
                  "P5 的四组差分衡量同批内工作区收益随预测条件改变的幅度，胜负按差分正负计。"
                  "同一任务分数才可横向比较。"])
    write_csv(FOLDER/"common_arms.csv",records,["batch","arm"])
    write_csv(FOLDER/"common_differences.csv",comparisons,["batch","contrast"])
    write_csv(FOLDER/"coverage.csv",coverage,["batch","benchmark","arm"])
    intro += ["", "## 整局覆盖与费用分母", "",
              "下表列出尚未全配齐或含无效结果的组。未配指本局可计分但其他方法未配齐。"
              "缺记录包括已启动但尚未结束的局。未配、缺记录、解析失败与其他异常都排除在上方共同得分样本外。"
              "最后两列是这些排除局已经发生并有用量的输入和输出，不含计分样本。"
              "用量未知的请求另记。所有已发生请求都保留在[物理账本](USAGE.md)。"
              "[分组明细](full/coverage.csv)同时列出解析失败局本身的用量。", "",
              "| 批次 | 任务 | 组 | 配齐 / 计划 | 未配 | 缺记录 | 解析失败 | 其他异常 | 排除局输入 | 排除局输出 |",
              "|---|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for c in coverage:
        if c["matched"] < c["planned"]:
            intro.append(f"| {c['batch']} | {c['benchmark']} | {c['arm']} | {c['matched']} / {c['planned']} | "
                         f"{c['valid_unmatched']} | {c['missing']} | {c['parse_failed']} | {c['other']} | "
                         f"{c['excluded_journal_input_tokens']:,} | {c['excluded_journal_output_tokens']:,} |")
    (HERE/"RESULTS.md").write_text("\n".join(intro+details)+"\n",encoding="utf-8")
    print(*intro[8:-2],sep="\n")


if __name__=="__main__":
    compare([p for paths in GROUPS.values() for p in paths],FOLDER)
    render()
