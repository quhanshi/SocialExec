"""Small optional sandbox library. All hypotheses and judgments come from the caller."""
from itertools import combinations


def _record(name):
    """Optional sandbox instrumentation, independent of return values."""


def distinguish(worlds, actions, observe, decide, *, limit=5):
    """Find shared observations across worlds requiring different decisions.

    observe(world, action) returns an iterable of hashable observation labels.
    A string is one label. None or an empty iterable means unknown coverage.
    Use an explicit label for silence. Only exact labels are compared.
    """
    if not callable(observe) or not callable(decide):
        raise TypeError("Pass functions observe(world, action) and decide(world), not lookup tables")
    keyed = isinstance(worlds, dict)
    worlds = list(worlds)
    actions = list(actions)
    if len(worlds) < 2 or limit < 1:
        raise ValueError("Need two or more worlds and a positive witness limit")
    if not actions or len(set(actions)) != len(actions):
        raise ValueError("Provide distinct action labels")
    try:
        choices = [decide(w) for w in worlds]
    except (TypeError, KeyError) as exc:
        if keyed:
            exc.add_note("A dict iterates over keys. Use worlds.values() for callbacks expecting records.")
        raise
    pairs = [(i, j) for i, j in combinations(range(len(worlds)), 2) if choices[i] != choices[j]]
    result = {}
    for action in actions:
        outcomes = []
        for world in worlds:
            raw = observe(world, action)
            outcomes.append({raw} if isinstance(raw, str) else set(() if raw is None else raw))
        count, unknown, witnesses = 0, 0, []
        for i, j in pairs:
            left, right = outcomes[i], outcomes[j]
            if not left or not right:
                unknown += 1
            elif overlap := left & right:
                count += 1
                if len(witnesses) < limit:
                    witnesses.append((worlds[i], worlds[j], min(overlap, key=repr)))
        result[action] = dict(pairs=len(pairs), conflicts=count, unknown=unknown, witnesses=witnesses)
    _record("distinguish")
    return result


def compare(candidates, assumptions, evaluate):
    """Return candidate -> assumption -> value. Use hashable labels and a pure evaluator."""
    if not callable(evaluate):
        raise TypeError("Pass a function evaluate(candidate, assumption)")
    assumptions = list(assumptions)
    result = {c: {a: evaluate(c, a) for a in assumptions} for c in candidates}
    _record("compare")
    return result


def sensitivity(evidence, decide, replacements=None):
    """Recompute after each single deletion or replacement in an ordered sequence.

    For a sequence, decide receives a fresh list. replacements maps zero-based indices to
    alternative items. With a dict, preserve the keys for decide and replacements.
    Keep all source records, including older superseded facts.
    """
    from copy import deepcopy
    if not callable(decide):
        raise TypeError("Pass a function decide(items)")
    keyed = isinstance(evidence, dict)
    data = dict(evidence) if keyed else list(evidence)
    baseline = decide(deepcopy(data))
    without = {} if keyed else []
    indices = data.keys() if keyed else range(len(data))
    for i in indices:
        subset = deepcopy(data)
        del subset[i]
        if keyed:
            without[i] = decide(subset)
        else:
            without.append(decide(subset))
    replaced = {}
    for i, item in (replacements or {}).items():
        if keyed and i not in data:
            raise KeyError(i)
        if not keyed and (not isinstance(i, int) or not 0 <= i < len(data)):
            raise IndexError(i)
        subset = deepcopy(data)
        subset[i] = deepcopy(item)
        replaced[i] = decide(subset)
    _record("sensitivity")
    return dict(baseline=baseline, without=without, replaced=replaced)
