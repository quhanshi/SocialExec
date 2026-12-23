"""Paired effects with the original environment identifier as the cluster."""
from __future__ import annotations

from collections import Counter, defaultdict
from functools import lru_cache
from hashlib import sha256
from math import floor
from random import Random
from statistics import fmean, median


def quantile(values, q):
    index = q * (len(values) - 1)
    i = floor(index)
    return values[i] + (index - i) * (values[min(i + 1, len(values) - 1)] - values[i])


@lru_cache(maxsize=128)
def bootstrap(group_totals, game, iterations=20_000):
    # Resample whole starting situations with replacement. Preserve the observed seat counts.
    n = len(group_totals)
    if n < 2:
        return None, None
    seed = int(sha256(("P67|bootstrap|" + game).encode()).hexdigest()[:16], 16)
    random = Random(seed)
    indices = tuple(range(n))
    draw = random.choices
    totals, lengths = zip(*group_totals, strict=True)
    if min(lengths) == max(lengths):
        denominator = n * lengths[0]
        samples = [sum(draw(totals, k=n)) / denominator for _ in range(iterations)]
    else:
        samples = []
        for _ in range(iterations):
            chosen = draw(indices, k=n)
            samples.append(sum(totals[i] for i in chosen) / sum(lengths[i] for i in chosen))
    samples.sort()
    return quantile(samples, 0.025), quantile(samples, 0.975)


def flip_test(totals):
    """Exact enumeration via multiplicities of attainable signed integer sums."""
    assert totals and all(int(x) == x for x in totals)
    observed = abs(sum(totals))
    dist = Counter({0: 1})
    for d in totals:
        next_dist = Counter()
        for partial, weight in dist.items():
            next_dist[partial - int(d)] += weight
            next_dist[partial + int(d)] += weight
        dist = next_dist
    return sum(count for value, count in dist.items() if abs(value) >= observed) / (1 << len(totals))


def summarize(rows):
    if not rows:
        raise ValueError("Empty comparison")
    game, = {r["game"] for r in rows}
    clusters = defaultdict(list)
    for r in rows:
        assert r["delta"] == r["p66"] - r["reference"]
        clusters[r["item"]].append(r["delta"])
    n = len(rows)
    delta = [r["delta"] for r in rows]
    total = sum(delta)
    totals = tuple((sum(clusters[k]), len(clusters[k])) for k in sorted(clusters))
    low, high = bootstrap(totals, game)
    details = []
    for name, values in sorted(clusters.items()):
        remain = n - len(values)
        details.append(dict(item=name, n=len(values), sum_delta=sum(values), mean=fmean(values),
                            n_remaining=remain, omitted=(total - sum(values))/remain if remain else None))
    leave = [x["omitted"] for x in details if x["omitted"] is not None]
    summary = dict(n=n, clusters=len(clusters), p66=fmean(r["p66"] for r in rows),
                   reference=fmean(r["reference"] for r in rows), delta=fmean(delta), median=median(delta),
                   total=total, wins=sum(d > 0 for d in delta), ties=sum(d == 0 for d in delta),
                   losses=sum(d < 0 for d in delta), low=low, high=high,
                   p_flip=flip_test([d for d, _ in totals]) if len(totals) > 1 else None,
                   min_omit=min(leave, default=None), max_omit=max(leave, default=None),
                   positive_omit=sum(d > 0 for d in leave), n_omit=len(leave),
                   no_action=sum((x["p66_steps"] == 0 or x["ref_steps"] == 0) for x in rows),
                   cluster_positive=sum(d > 0 for d, _ in totals),
                   cluster_zero=sum(d == 0 for d, _ in totals))
    return summary, details
