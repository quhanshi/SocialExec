"""RHS. Check policy replays on realized histories, and outcomes on exact full-game pairs."""
from collections import defaultdict
import csv
from itertools import groupby
from pathlib import Path
from statistics import fmean

HERE = Path(__file__).resolve().parent
OUT = HERE / "policy"
PAIRS = {
    "P3": [("S2", "S1")], "Fix": [("S2", "S1")],
    "P4": [("S2", "S1"), ("S4", "S3"), ("S4", "S0")],
    "P5": [("S4", "S0"), ("S6", "S5")],
    "P7": [("S7", "S4"), ("S7", "S0"), ("S4", "S0")],
    "P10": [("VB", "V"), ("VB", "S0"), ("V", "S0")],
    "P14": [("S8", "S4")],
    "P16": [("S9", "S4")],
}
METHODS = {"S2", "S4", "S6", "S7", "V", "VB", "S8", "S9"}


def table(name):
    with (HERE / "full" / f"{name}.csv").open(encoding="utf-8-sig") as f:
        return [r for r in csv.DictReader(f) if r.get("benchmark") == "rhs"]


def write(name, rows):
    with (OUT / (name + ".csv")).open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
        writer.writeheader()
        writer.writerows(rows)


def scan():
    events = {(e["run"], e["record_key"], e["round"]): e for e in table("rhs_rounds")}
    by_game = defaultdict(list)
    for t in table("turns"):
        keys = t["run"], t["record_key"]
        move = events.pop((*keys, t["turn"]))
        auto, calls = int(t["auto_decisions"]), int(t["model_calls"])
        assert (not auto and calls > 0) or (auto and not calls and int(t["policy_replays"]))
        by_game[keys].append(dict(auto=auto, calls=calls, round=int(t["turn"]), bit=move["choice"],
                                  win=int(move["win"]), p=float(move["p_win"])))
    assert not events
    rows = []
    for game in table("episodes"):
        if game["status"] != "valid":
            continue
        g = by_game.pop((game["run"], game["record_key"]))
        assert [e["round"] for e in g] == list(range(1, 51))
        auto = [e for e in g if e["auto"]]
        streak = max((len(list(run)) for bad, run in groupby(g, lambda r: r["auto"] and not r["win"]) if bad), default=0)
        assert int(game["auto_decisions"]) == len(auto)
        assert float(game["score"]) == sum(2 * e["win"] - 1 for e in g)
        batch = next((x for x in PAIRS if game["run"].endswith("_" + x.lower())), "Fix")
        assert batch != "Fix" or game["run"] == "rhs_s12_fixed_screen_v1"
        row = {k: game[k] for k in ("run","arm","partner","pair_key","item_id","seat","repeat","record_key")}
        row.update(batch=batch, score=float(game["score"]), expected=sum(e["p"] for e in g),
                   wins=sum(e["win"] for e in g), auto=len(auto),
                   auto_wins=sum(e["win"] for e in auto), auto_expected=sum(e["p"] for e in auto),
                   longest_auto_loss_streak=streak, first_auto=auto[0]["round"] if auto else None,
                   automatic_choices="".join(e["bit"] if e["auto"] else "." for e in g))
        for k in ("model_calls","input_tokens","output_tokens","policy_installs","policy_replays"):
            row[k] = int(game[k])
        row["weighted4"] = row["input_tokens"] + 4 * row["output_tokens"]
        row["weighted5"] = row["weighted4"] + row["output_tokens"]
        rows.append(row)
    assert not by_game
    return rows


def summaries(rows):
    summaries, differences = [], []
    for batch, contrasts in PAIRS.items():
        for opp in ("WSLS", "ToM2"):
            group = defaultdict(dict)
            for r in rows:
                if r["batch"] == batch and r["partner"] == opp:
                    group[r["arm"]][r["pair_key"]] = r
            for arm, games in sorted(group.items()):
                if arm not in METHODS:
                    continue
                d = dict(batch=batch, partner=opp, arm=arm, games=len(games),
                         games_auto=sum(v["auto"] > 0 for v in games.values()),
                         max_loss_streak=max(v["longest_auto_loss_streak"] for v in games.values()))
                for k in ("auto","auto_wins","auto_expected","policy_installs","policy_replays"):
                    d[k] = sum(v[k] for v in games.values())
                summaries.append(d)
            for a,b in contrasts:
                keys = sorted(group[a].keys() & group[b].keys())
                if not keys:
                    continue
                d = dict(batch=batch,partner=opp,contrast=a+"-"+b,n=len(keys))
                for k in ("score","wins","expected","model_calls","input_tokens","output_tokens",
                          "weighted4","weighted5","auto"):
                    x,y = (fmean(group[arm][p][k] for p in keys) for arm in (a,b))
                    d.update({k+"_left":x,k+"_right":y,k+"_diff":x-y})
                    if k.startswith("weighted"):
                        d[k+"_ratio"] = x/y
                differences.append(d)
    return summaries, differences


def describe(groups, pairs):
    notes = ["# RHS 的自动执行与实战表现", "",
             "数据时间和完整进度见[整局表](../RESULTS.md)。左侧是自动执行核验，按已经完成的各局统计。"
             "对照表只取同批同对手下该两种方法都完成的组合，每行最多 6 对。"
             "未跑满时，率先完成的局偏向快速接管，不能直接与整批相比。", "",
             "[逐局动作序列](games.csv)中 0 或 1 表示该手由上轮留下的程序自动完成，点表示该手调用了模型。"
             "第一手安装和交还模型的决定都不算自动。每个自动执行点已核对模型调用为零。"
             "条件预期胜场只用实际轨迹上每手的环境概率复核，不提供给玩家。", "",
             "| 批次 | 对手 | 组 | 有自动执行的局 / 已完成 | 安装 | 重放 | 自动执行 | 赢 | 条件预期赢 | 最长连续自动失手 |",
             "|---|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for r in groups:
        notes.append(("| {batch} | {partner} | {arm} | {games_auto} / {games} | {policy_installs} | {policy_replays} "
                      "| {auto} | {auto_wins} | {auto_expected:.1f} | {max_loss_streak} |").format(**r))
    notes.extend(["", "## 同条件整局配对", "",
                  "P3 旧策略包含[重复包装的缺陷](../p3_policy/README.md)。Fix、P4 的 S2−S1 与 P4 的 S4−S3 "
                  "更直接反映能否提交策略这一差异。P5 的 S4−S0、S6−S5 同时改变工作区和策略。"
                  "P7 的 S7−S4 仅调整说明。P10 的 VB−V 增加规则检验与用法。"
                  "P14 的 S8−S4 增加定期复核，复核当手属于模型决策。"
                  "P16 的 S9−S4 增加上一手检查的复用提示。"
                  "每格是左组减右组的局均差，用量列是左组除以右组。"
                  "每局 50 轮，净分等于胜场的两倍减 50。", "",
                  "| 批次 | 对手 | 对照 | 对数 | 净分差 | 条件预期胜场差 | 自动执行差 | 调用差 | 输入差 | 输出差 | 用量比 4 倍 / 5 倍 |",
                  "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"])
    for r in pairs:
        notes.append(("| {batch} | {partner} | {contrast} | {n} | {score_diff:+.2f} | {expected_diff:+.2f} "
                      "| {auto_diff:+.1f} | {model_calls_diff:+.1f} | {input_tokens_diff:+,.0f} | {output_tokens_diff:+,.0f} "
                      "| {weighted4_ratio:.2f} / {weighted5_ratio:.2f} |").format(**r))
    notes.extend(["","[逐项数值](pairs.csv) · [各组统计](automation.csv) · [复算程序](../policy_follow.py)"])
    (OUT / "README.md").write_text("\n".join(notes)+"\n", encoding="utf-8")


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    all_games = scan()
    grouped, comparisons = summaries(all_games)
    write("games", all_games)
    write("automation", grouped)
    write("pairs", comparisons)
    describe(grouped, comparisons)
    print("RHS", len(all_games), "games,", len(comparisons), "contrasts by opponent")
