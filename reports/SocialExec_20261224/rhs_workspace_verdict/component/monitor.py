"""Alternative seat-local monitor for offline RHS follow-up, no scoring inputs."""
from typing import NamedTuple
import random


class Rule(NamedTuple):
    streak: int = 0
    total: int = 0
    period: int = 0
    probability: float = 0.


RULES = {
    "never": Rule(), "miss": Rule(streak=1), "two": Rule(streak=2),
    "three": Rule(streak=3), "sum2": Rule(total=2), "periodic": Rule(period=8),
    "two8": Rule(streak=2, period=8), "three8": Rule(streak=3, period=8),
    "p25": Rule(probability=.25), "p50": Rule(probability=.50),
    "p75": Rule(probability=.75),
}
MODES = tuple(RULES)
INITIAL = (None, 0, 0, 0)


def advance(state, prediction, observed, rule, ticket, applies=True):
    """Settle only the previous automated prediction, then commit or yield this move."""
    pending, streak, count, automatic = state
    comparable = applies and pending is not None and observed is not None
    wrong = comparable and pending != observed
    streak = streak + 1 if wrong else 0
    count = count + int(wrong) if rule.total else 0
    due = 0 < rule.period <= automatic
    alert = (0 < rule.streak <= streak or 0 < rule.total <= count
             or (wrong and ticket < rule.probability))
    if alert or due:
        return INITIAL, ("both" if due and alert else "period" if due else "error"), streak
    return (prediction, streak, count, automatic+1 if rule.period else 0), None, streak


def check(memory, *, turn, version, observed, prediction, mode="miss", applies=True, ticket=None):
    """Opt-in alternative for the existing RHS seat. The seat restores pre-turn state on retries."""
    if mode not in RULES or type(turn) is not int or turn < 1 or not version:
        raise ValueError("Unknown mode, turn or version")
    old = memory.get("trial_watch", {})
    if old.get("turn", 0) >= turn:
        raise ValueError("Restore pre-turn memory before retry")
    current = (old.get("turn") == turn-1 and old.get("mode") == mode
               and old.get("version") == version)
    before = old["state"] if current else INITIAL
    rule = RULES[mode]
    if ticket is None:
        ticket = random.random() if rule.probability else 0.
    if not 0 <= ticket < 1:
        raise ValueError("Expected a uniform draw in [0,1)")
    after, cause, streak = advance(before, prediction, observed, rule, ticket, applies)
    memory["trial_watch"] = dict(turn=turn, mode=mode, version=version, state=after, cause=cause)
    if cause is None:
        return None
    ok = applies and before[0] is not None and observed is not None
    return dict(after=turn-1, forecast=before[0] if ok else None,
                revealed=observed if ok else None, consecutive_misses=streak)
