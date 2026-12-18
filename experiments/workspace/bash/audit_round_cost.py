"""Account for first versus subsequent model requests within each focal turn."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from measure_social import OUT, TOKENS, check, read, run, write
from audit_social import schedule


def results():
    totals = defaultdict(Counter)
    for category, name, expected in schedule():
        if category != "play":
            continue
        p = run.RUNS/f"social_1214_{name}v1"
        episodes = [r for r in read(p/"episodes.jsonl") if not r.get("error")]
        check(len(episodes) == expected, "Incomplete play")
        for r in episodes:
            if r["arm"] not in ("A","C"):
                continue
            panel = r["bench"]
            if panel == "hb":
                panel += str(r["rounds"])
            arm = "G" if "notice" in name else r["arm"]
            wave = r["seed"] if r["bench"] == "hb" else r["repeat"]
            tr = json.loads((p/r["trace"]).read_bytes())
            counts = Counter(games=1)
            for t in tr["turns"]:
                if t["seat"] != r["focus"]:
                    continue
                counts["turns"] += 1
                counts["bash_calls"] += len(t["audit"])
                for i,c in enumerate(t["call_records"]):
                    part = "later" if i else "first"
                    counts[part+"_requests"] += 1
                    for field in TOKENS:
                        counts[part+"_"+field] += c[field]
            for field in TOKENS:
                check(counts["first_"+field]+counts["later_"+field] == r["focal_"+field], "Missing tokens")
            totals[panel,wave,arm].update(counts)
    fields = ["games","turns","bash_calls"]+[f"{part}_{k}" for part in ("first","later")
                                             for k in ("requests",*TOKENS)]
    return [dict(panel=panel, seed=wave, arm=arm, **{k:v[k] for k in fields})
            for (panel,wave,arm),v in sorted(totals.items())]


def main():
    data = results()
    write(OUT/"round_cost.csv", data)
    for panel in ("hb2","hb15","av","nc"):
        for arm in "ACG":
            group = [r for r in data if r["panel"]==panel and r["arm"]==arm]
            if group:
                print(panel,arm,*(sum(r[k] for r in group) for k in list(group[0])[3:]))


if __name__ == "__main__":
    main()
