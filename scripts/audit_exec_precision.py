"""Estimate scene-level precision from the two CI chat batches and the 42-history replay."""
from collections import Counter, defaultdict
from math import ceil, lcm, sqrt
from statistics import NormalDist, stdev

from analyze_ci_twopass42 import read
from analyze_first_message190 import paired


def describe(label, groups):
    scale = lcm(*(len(values) for values in groups.values()))
    differences = [sum(values) * (scale // len(values)) for values in groups.values()]
    effect, ci, p = paired(differences, scale)
    n = len(differences)
    spread = stdev(differences) / scale
    multiplier = NormalDist().inv_cdf(.975) + NormalDist().inv_cdf(.80)
    # Planning approximation for a future two-sided comparison of paired scene means.
    needed = [ceil((multiplier * spread / delta) ** 2) for delta in (.10, .05)]
    signs = Counter((x > 0) - (x < 0) for x in differences)
    print(label, n, (signs[1], signs[0], signs[-1]), effect, ci, round(p, 5),
          round(spread, 4), round(100 * multiplier * spread / sqrt(n), 1), *needed)


def main():
    print("contrast scenes (ahead,tied,behind) pp CI p SD MDE_pp N10 N5")
    games = read("CI_chat57_comparison.csv")
    assert len(games) == len({(r["scenario"], r["seed"]) for r in games}) == 171
    for arm in ("base", "skill", "notes"):
        both = defaultdict(list)
        for batch in ("phase17", "fixed"):
            groups = defaultdict(list)
            for row in games:
                delta = int(row["exec_" + batch]) - int(row[arm + "_" + batch])
                groups[row["scenario"]].append(delta)
                both[row["scenario"]].append(delta)
            assert len(groups) == 57 and all(len(v) == 3 for v in groups.values())
            describe(f"{batch}:exec-{arm}", groups)
        describe(f"average:exec-{arm}", both)
        for dim in sorted({r["dimension"] for r in games}):
            describe(f"{dim}:exec-{arm}", {r["scenario"]: both[r["scenario"]]
                                           for r in games if r["dimension"] == dim})
    replay = read("CI_think42_pairs.csv")
    assert len(replay) == len({(r["scenario"], r["seed"]) for r in replay}) == 42
    for a, b in (("exec", "skill"), ("exec", "notes"), ("exec", "think_first"), ("think_first", "two_pass")):
        groups = defaultdict(list)
        for row in replay:
            groups[row["scenario"]].append(int(row[a]) - int(row[b]))
        assert len(groups) == 16
        describe(f"replay:{a}-{b}", groups)


if __name__ == "__main__":
    main()
