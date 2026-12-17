"""Recompute the second-message comparisons offline from the reviewed messages."""
import csv
from collections import Counter, defaultdict
from math import lcm

from analyze_first_message190 import REPORTS, paired

ARMS = ("skill", "notes", "exec")


def main():
    groups = defaultdict(dict)
    with (REPORTS / "CI_followup126.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len({r["review_id"] for r in rows}) == len(rows) == 126
    for r in rows:
        group = groups[r["scenario"], int(r["seed"])]
        assert r["arm"] not in group and r["target"] in {"0", "1"} and r["borderline"] in {"0", "1"}
        group[r["arm"]] = r
    scenes = Counter(s for s, _ in groups)
    assert len(groups) == 42 and len(scenes) == 16
    for g in groups.values():
        assert set(g) == set(ARMS) and len({x["history_sha256"] for x in g.values()}) == 1
    for a in ARMS:
        subset = [r for r in rows if r["arm"] == a]
        print(a, Counter((r["route"], r["target"]) for r in subset),
              {k: sum(int(r[k]) for r in subset) for k in
               ("empty_lists", "model_calls", "input_tokens", "output_tokens", "python_exec_calls")})
    pairs = []
    for (scene, seed), g in sorted(groups.items()):
        pairs.append(dict(scenario=scene, seed=seed,
                          **{a: g[a]["target"] for a in ARMS},
                          borderline="|".join(a for a in ARMS if int(g[a]["borderline"])),
                          notes_route=g["notes"]["route"], exec_route=g["exec"]["route"]))
    with (REPORTS / "CI_followup126_pairs.csv").open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(pairs[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(pairs)

    # Each scene has one to three histories. Use integer sixths for the exact convolution.
    scale = lcm(*scenes.values())
    for override in (None, 0, 1):
        def hit(r):
            return override if override is not None and int(r["borderline"]) else int(r["target"])

        totals = {a: Counter() for a in ARMS}
        for (scene, seed), g in groups.items():
            for a in ARMS:
                totals[a][scene] += hit(g[a])
        print("Borderline override", override)
        for a, counts in totals.items():
            print(a, sum(counts.values()), "equal-scene %", 100 * sum(counts[s] / n for s, n in scenes.items()) / len(scenes))
        for a, b in (("exec", "skill"), ("exec", "notes"), ("notes", "skill")):
            diffs = [(totals[a][s] - totals[b][s]) * (scale // n) for s, n in scenes.items()]
            print(a, "minus", b, paired(diffs, scale),
                  "histories", Counter(hit(g[a]) - hit(g[b]) for g in groups.values()),
                  "scenes", Counter((v > 0) - (v < 0) for v in diffs))


if __name__ == "__main__":
    main()
