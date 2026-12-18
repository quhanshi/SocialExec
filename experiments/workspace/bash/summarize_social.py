"""Reproduce the main comparison from report CSV files alone. Only the standard library is needed."""
from collections import defaultdict
import csv
from pathlib import Path
from random import Random

OUT = Path(__file__).resolve().parents[3]/"docs/reports/bash_social_1218"


def read(name):
    with (OUT/(name+".csv")).open(encoding="utf-8-sig") as src:
        return list(csv.DictReader(src))


def save(name, rows):
    with (OUT/(name+".csv")).open("w", encoding="utf-8-sig", newline="") as dst:
        w = csv.DictWriter(dst, fieldnames=rows[0], lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def summary(panel, rows, models, rng_seed=121818):
    index = defaultdict(dict)
    for r in rows:
        if r["arm"] not in ("A", "C"):
            continue
        case = r[{"av":"opening_id", "hb":"question", "nc":"goal_id"}[r["bench"]]]
        if r["bench"] == "hb":
            case = int(case)
        wave = r["seed"] if r["bench"] == "hb" else r["repeat"]
        g = index[case,int(wave)]
        if r["arm"] in g:
            raise ValueError("Duplicate treatment")
        g[r["arm"]] = r
    counts = defaultdict(list)
    wins = losses = 0
    for (case, wave), group in sorted(index.items()):
        a, c = group["A"], group["C"]
        if a["focus"] != c["focus"]:
            raise ValueError("Seat mismatch")
        delta = int(c["success"]) - int(a["success"])
        counts[case].append(delta)
        wins += delta > 0
        losses += delta < 0
    if len(set(map(len, counts.values()))) != 1:
        raise ValueError("Incomplete seed panel")
    values = [sum(v)/len(v) for v in counts.values()]
    n = len(values)
    rng = Random(rng_seed)
    draws = 5000 if panel == "hb15_initial" else 10000
    boot = sorted(sum(rng.choices(values, k=n))*100/n for _ in range(draws))
    out = dict(panel=panel, cases=n, pairs=len(index), c_only=wins, a_only=losses,
               delta_pp=round(sum(values)*100/n,3), lo=round(boot[draws//40-1],2),
               hi=round(boot[draws*39//40-1],2))
    for arm in "AC":
        for k in ("success","focal_input_tokens","focal_output_tokens","focal_reasoning_tokens"):
            out[arm+"_"+k] = sum(int(g[arm][k]) for g in index.values())
    for k in ("bash","python","w","saved","reuse","bash_calls","python_exec_calls"):
        out["C_"+k] = sum(int(g["C"][k]) for g in index.values())
    out["C_task_model_games"] = sum(g["C"]["record_key"] in models for g in index.values())
    for m in (4,5):
        costs = [out[arm+"_focal_input_tokens"] + m*out[arm+"_focal_output_tokens"] for arm in "AC"]
        out[f"cost_{m}x_pct"] = round((costs[1]/costs[0]-1)*100, 2)
    return out


def main():
    initial = read("episodes")+read("repeats")
    short = [r for r in initial if r["bench"]=="hb"]
    long0, long1 = read("long_episodes"), read("confirm_long")
    av0 = [r for r in initial if r["bench"]=="av"]
    av1 = read("avalon_follow")
    nc = [r for r in initial if r["bench"]=="nc"]
    def model_keys(name):
        return {r["key"] for r in read(name) if r["label"]=="model" and r["arm"]=="C"}
    orig, extra = model_keys("commands"), model_keys("additional_commands")
    table = [
        summary("hb2", short, orig, 121819),
        summary("hb15_initial", long0, extra, 20261218),
        summary("hb15_fresh", long1, extra, 121819),
        summary("hb15_all", long0+long1, extra, 121819),
        summary("av_initial", av0, orig, 121819),
        summary("av_fresh", av1, extra, 121836),
        summary("av_all", av0+av1, orig|extra, 121836),
        summary("nc", nc, orig),
    ]
    save("overview",table)
    split = [summary(panel+"_"+source,[r for r in group if r["source"]==source], keys)
             for panel,group,keys in (("hb2",short,orig),("hb15",long0+long1,extra))
             for source in ("manual_or_adapted","generated")]
    save("hb_sources",split)
    for r in table+split:
        print(*(r[k] for k in ("panel","pairs","A_success","C_success","delta_pp","lo","hi",
                               "C_task_model_games","cost_4x_pct","cost_5x_pct")))


if __name__ == "__main__":
    main()
