"""Recompute the first-message comparisons from annotated public-message metadata, offline."""
from collections import Counter, defaultdict
import csv
from pathlib import Path

REPORTS = Path(__file__).resolve().parents[1] / "docs" / "reports"
ARMS = ("notes", "exec")


def add_counts(left, right):
    result = Counter()
    for x, nx in left.items():
        for y, ny in right.items():
            result[x + y] += nx * ny
    return result


def paired(diffs, repeats):
    """One paired difference in hit counts per scenario, never one independent vote per run."""
    n = len(diffs)
    bootstrap = signs = Counter({0: 1})
    for value in diffs:
        bootstrap = add_counts(bootstrap, Counter(diffs))
        signs = add_counts(signs, Counter([value, -value]))
    observed = sum(diffs)
    p = sum(count for x, count in signs.items() if abs(x) >= abs(observed)) / (2 ** n)

    def pp(x):
        return round(100 * x / (n * repeats), 2)

    def quantile(q):
        cum = 0
        for x, count in sorted(bootstrap.items()):
            cum += count
            if 40 * cum >= q * (n ** n):
                return pp(x)

    return pp(observed), (quantile(1), quantile(39)), p


def main():
    with (REPORTS / "CI_first_message190.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    grouped = defaultdict(dict)
    for row in rows:
        key = row["arm"], int(row["sample"])
        group = grouped[row["scenario"]]
        if key in group or row["seed"] != "0" or not 0 <= int(row["target"]) <= int(row["specific"]) <= 1:
            raise ValueError(f"Bad or repeated sample: {row['review_id']}")
        group[key] = row
    expected = {(a, i) for a in ARMS for i in range(1, 6)}
    if len(grouped) != 19 or any(set(group) != expected for group in grouped.values()):
        raise ValueError("Expected 19 scenarios, two arms, five draws")
    pairs = []
    for name, group in sorted(grouped.items()):
        rec = {"scenario": name}
        for arm in ARMS:
            samples = [group[arm, i] for i in range(1, 6)]
            if len({s["input_sha256"] for s in samples}) != 1:
                raise ValueError(f"Changed inputs for {name}/{arm}")
            hits = [int(s["target"]) for s in samples]
            rec[f"{arm}_draws"] = " ".join(map(str, hits))
            rec[f"{arm}_new"] = sum(hits[1:])
            rec[f"{arm}_all"] = sum(hits)
        for block in ("new", "all"):
            rec[f"delta_{block}"] = rec[f"exec_{block}"] - rec[f"notes_{block}"]
        pairs.append(rec)
    with (REPORTS / "CI_first_message190_pairs.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(pairs[0]))
        writer.writeheader()
        writer.writerows(pairs)

    for label, draws in (("new", range(2, 6)), ("all", range(1, 6))):
        for metric in ("target", "specific", "strict", "broad"):
            def score(r):
                if metric in ("strict", "broad") and int(r["borderline"]):
                    return int(metric == "broad")
                return int(r.get(metric, r["target"]))

            totals = [[sum(score(g[a, i]) for i in draws) for a in ARMS] for g in grouped.values()]
            diffs = [b - a for a, b in totals]
            print(label, metric, "Notes/Exec", tuple(map(sum, zip(*totals))),
                  "delta_pp, CI95_pp, p", paired(diffs, len(draws)))


if __name__ == "__main__":
    main()
