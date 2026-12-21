"""Small finite pools. The caller supplies counts and slot constraints."""
from functools import lru_cache
from itertools import product
from math import perm


def _counts(values):
    values = tuple(values)
    if any(type(x) is not int or x < 0 for x in values):
        raise ValueError("Counts must be nonnegative integers")
    return values


def allocations(bounds, total=None):
    """Yield tuples with 0 <= x[i] <= bounds[i], optionally with a fixed sum."""
    limits = _counts(bounds)
    if total is not None:
        _counts([total])
    rows = product(*(range(n + 1) for n in limits))
    return rows if total is None else (row for row in rows if sum(row) == total)


def marginals(counts, allowed):
    """Exact probabilities per slot for uniform draws without replacement.

    counts maps hashable labels to multiplicities. allowed lists the possible
    labels in each slot. Missing labels have zero copies. Use for small hands.
    """
    labels = tuple(counts)
    amounts = _counts(counts[k] for k in labels)
    domains = [set(row) for row in allowed]
    masks = [sum(1 << i for i, row in enumerate(domains) if label in row)
             for label in labels]
    full = (1 << len(domains)) - 1

    def branches(j, free):
        # Select the slots filled by this label, counting distinct physical copies.
        mask = masks[j] & free
        chosen = mask
        while chosen:
            size = chosen.bit_count()
            if size <= amounts[j]:
                yield chosen, perm(amounts[j], size)
            chosen = (chosen - 1) & mask
        yield 0, 1

    @lru_cache(None)
    def ways(j, free):
        if not free:
            return 1
        if j == len(labels):
            return 0
        return sum(weight * ways(j + 1, free ^ chosen)
                   for chosen, weight in branches(j, free))

    total = ways(0, full)
    if not total:
        raise ValueError("No assignment satisfies the pool counts and slot constraints")
    result = [{} for _ in domains]
    prefixes = {full: 1}
    for j, label in enumerate(labels):
        following = {}
        hits = [0] * len(domains)
        for free, before in prefixes.items():
            for chosen, weight in branches(j, free):
                rest = free ^ chosen
                after = ways(j + 1, rest)
                if not after:
                    continue
                following[rest] = following.get(rest, 0) + before * weight
                for i in range(len(domains)):
                    if chosen & (1 << i):
                        hits[i] += before * weight * after
        for i, hit in enumerate(hits):
            if hit:
                result[i][label] = hit / total
        prefixes = following
    return result

