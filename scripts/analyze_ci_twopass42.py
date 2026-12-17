"""Pair no-tool controls with the frozen 126-branch decisions, offline."""
import argparse
import csv
from collections import Counter, defaultdict
from math import lcm

from analyze_first_message190 import REPORTS, paired


def read(name):
    with (REPORTS / name).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--think-first", action="store_true", help="Include the private assessment control")
    think = parser.parse_args().think_first
    groups = defaultdict(dict)
    arms = ("skill", "two_pass", "notes", "exec")
    data = read("CI_followup126.csv") + read("CI_twopass42.csv")
    contrasts = (("two_pass", "skill"), ("exec", "two_pass"), ("notes", "two_pass"))
    output = "CI_twopass42_pairs.csv"
    if think:
        arms = ("skill", "two_pass", "think_first", "notes", "exec")
        data.extend(read("CI_think42.csv"))
        contrasts = (("think_first", "two_pass"), ("exec", "think_first"), ("notes", "think_first"))
        output = "CI_think42_pairs.csv"
    for row in data:
        key = row["scenario"], int(row["seed"])
        assert row["arm"] not in groups[key]
        groups[key][row["arm"]] = row
    scenes = Counter(s for s, _ in groups)
    assert len(groups) == 42 and len(scenes) == 16
    rows = []
    for (scene, seed), g in sorted(groups.items()):
        assert set(g) == set(arms) and len({r["history_sha256"] for r in g.values()}) == 1
        assert g["skill"]["message_sha256"] == g["two_pass"]["original_sha256"]
        a, b = contrasts[0]
        rows.append(dict(scenario=scene, seed=seed, **{a: g[a]["target"] for a in arms},
                         change=int(g[a]["target"]) - int(g[b]["target"]),
                         borderline="|".join(a for a in arms if int(g[a]["borderline"]))))
    with (REPORTS / output).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    scale = lcm(*scenes.values())
    for override in (None, 0, 1):
        def hit(r):
            return override if override is not None and int(r["borderline"]) else int(r["target"])

        totals = {a: Counter() for a in arms}
        for (scene, _), g in groups.items():
            for a in arms:
                totals[a][scene] += hit(g[a])
        print("Borderline override", override)
        for a, counts in totals.items():
            rates = [counts[s] / n for s, n in scenes.items()]
            print(a, sum(counts.values()), "equal-scene %", round(sum(rates) * 100 / len(scenes), 3))
        for a, b in contrasts:
            diffs = [(totals[a][s] - totals[b][s]) * (scale // n) for s, n in scenes.items()]
            print(a, b, paired(diffs, scale),
                  Counter(hit(g[a]) - hit(g[b]) for g in groups.values()))


if __name__ == "__main__":
    main()
