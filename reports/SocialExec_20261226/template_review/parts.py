"""Optional guest-side primitives. Each callback receives only its own inputs."""
from collections import Counter
from copy import deepcopy
from itertools import islice
from math import isclose, isfinite


def splice(order, start, remove, inserted=()):
    """Apply one visible list edit to local identities. Ambiguous edits abstain."""
    if not (0 <= start <= len(order) and 0 <= remove <= len(order) - start):
        return None
    updated = [*order[:start], *inserted, *order[start + remove:]]
    return updated if len(set(updated)) == len(updated) else None


def track(initial, events, edits):
    """Replay public changes to a local sequence. Stop at an ambiguous edit."""
    order = list(initial)
    if len(set(order)) != len(order):
        return None
    for event in events:
        changes = edits(deepcopy(event), tuple(order))
        if changes is None:
            return None
        for start, remove, new in changes:
            order = splice(order, start, remove, new)
            if order is None:
                return None
    return order


def affected(objects, action, matches):
    """A predicate returns True, False or None per object. Preserve uncertainty."""
    hits, unknown = set(), set()
    for key, obj in objects.items():
        flag = matches(deepcopy(obj), deepcopy(action))
        if flag is True:
            hits.add(key)
        elif flag is not False:
            unknown.add(key)
    return hits, unknown


def estimate(samples, view, action, group_key):
    """Empirical categorical distribution for one field. No outcome in group_key."""
    target = group_key(deepcopy(view), deepcopy(action))
    if target is None:
        return None, 0
    counts = Counter(row.value for row in samples
                     if group_key(deepcopy(row.before.view), deepcopy(row.action)) == target)
    n = sum(counts.values())
    return ({y: count / n for y, count in counts.items()} if n else None), n


def expected(view, action, distribution, value):
    """Value one outcome at a time. No forced ranking if an input is unknown."""
    if distribution is None:
        return None
    if not all(isfinite(p) and p >= 0 for p in distribution.values()) or not isclose(sum(distribution.values()), 1):
        raise ValueError("invalid probability distribution")
    total = 0.0
    for outcome, probability in distribution.items():
        if probability:
            utility = value(deepcopy(view), deepcopy(action), deepcopy(outcome))
            if utility is None:
                return None
            if not isfinite(utility):
                raise ValueError("invalid outcome value")
            total += probability * utility
    return total


def compare(view, actions, evaluate):
    """No commit or automatic action selection. Candidates get independent copies."""
    return [(deepcopy(a), evaluate(deepcopy(view), deepcopy(a))) for a in actions]


def table(request, rules, *, actions=None, objects=None, samples=None, limit=None):
    """Compose only requested columns. Supplying actions bypasses candidate generation."""
    if limit is not None and (type(limit) is not int or limit < 0):
        raise ValueError("invalid candidate budget")
    if actions is None:
        if limit is None:
            raise ValueError("give the generator a candidate budget")
        actions = rules.propose(deepcopy(request.view), deepcopy(request.space), limit)
    if actions is None:
        return []
    if samples is not None:
        samples = tuple(samples)
        if len({row.field for row in samples}) > 1:
            raise ValueError("use one observable at a time")

    def one(view, action):
        row = {}
        local = deepcopy(rules)
        if objects is not None:
            row["hits"], row["unknown"] = affected(objects, action, local.matches)
        if samples is not None:
            dist, n = estimate(samples, view, action, local.group_key)
            row.update(distribution=dist, n=n, value=expected(view, action, dist, local.value))
        return row

    return compare(request.view, islice(actions, limit), one)
