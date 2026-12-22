"""How sensitive is the out-of-ranking A/A comparison to ties in the original scoring?"""
from collections import Counter, defaultdict
from itertools import combinations, product
from statistics import mean

from reports.SocialExec_20261220.audit import csv_report
from .groups import HERE, SIDES, block, check, locked, rows


def tied_subsets(pool, side):
    # Keep precisely the same multiset of P3/P4 means in each arm.
    needed = Counter(float(r["mean"]) for r in pool if r["group"] == side)
    candidates = [combinations([r for r in pool if float(r["mean"]) == score], n) for score, n in needed.items()]
    return [tuple(r for group in option for r in group) for option in product(*candidates)]


def selected_gap(low, high):
    return mean(int(r["recheck"]) for r in high) - mean(int(r["recheck"]) for r in low)


def sensitivity(records):
    pools = defaultdict(list)
    for r in records:
        pools[block(r)].append(r)
    games = defaultdict(list)
    for (game, seat, other), pool in sorted(pools.items()):
        low, high = ([r for r in pool if r["group"] == s] for s in SIDES)
        if not low:
            check(not high, "one-sided stratum")
            continue
        options = [selected_gap(lo, hi) for lo, hi in product(*(tied_subsets(pool, s) for s in SIDES))]
        check(selected_gap(low, high) in options, "frozen list not covered")
        games[game].append((low, high, options))
    result = []
    for game, items in games.items():
        gaps = [mean(v) for v in product(*(options for _, _, options in items))]
        joint = [(int(b["recheck"])-int(a["recheck"])) for low, high, _ in items for a, b in product(low, high)]
        selected = [r for low, high, _ in items for r in low+high]
        check(len({len(low) for low, _, _ in items}) == 1, "use condition weighting for unequal strata")
        def beyond(r):
            x, y, z = (int(r[k]) for k in ("p3", "p4", "recheck"))
            return z < min(x, y) or z > max(x, y)
        result.append(dict(benchmark=game, selected=len(selected), outside_range=sum(map(beyond, selected)),
                           n_possible_lists=len(gaps), min_gap=min(gaps), max_gap=max(gaps), frozen_gap=mean(joint),
                           cross_wins=sum(d > 0 for d in joint), cross_ties=joint.count(0),
                           cross_losses=sum(d < 0 for d in joint)))
    return result


if __name__ == "__main__":
    locked()
    result = sensitivity(rows(HERE/"recheck.csv"))
    for observation in result:
        print(observation)
    csv_report(HERE / "sensitivity.csv", result)
