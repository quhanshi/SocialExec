"""Explore a caller-defined state model using synthetic input."""

from w import bounded_search, replay, sensitivity


def transition(total, delta):
    return total + delta


def decide(records):
    return replay(0, records, transition) >= 3


def expand(total):
    return (transition(total, delta) for delta in (1, 2))


print(sensitivity([2, 1], decide, replacements={0: 1}))
print(bounded_search(0, expand, lambda total: total == 3, max_depth=3, max_states=10, key=int))
