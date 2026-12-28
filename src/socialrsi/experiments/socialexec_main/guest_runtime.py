"""Helper copied inside the isolated Python guest. No live game or model access."""
from collections import Counter
from copy import deepcopy
from types import SimpleNamespace
import math

calls = []


def choose_fallback(fn, c, rows):
    if not rows:
        raise ValueError("empty fallback set")
    calls.append(len(rows))
    a = fn(c, rows)
    if not any(a == r["action"] for r in rows):
        raise ValueError("fallback outside given subset")
    return a


class Program:
    choose_fallback = staticmethod(choose_fallback)

    def seed(self, opening):
        return {}

    def update(self, memory, event_id, visible):
        return memory


def context(rule, opening, data):
    c = SimpleNamespace(**deepcopy(data))
    c.history = tuple(map(tuple, c.history))
    if isinstance(c.space, list):
        c.space = tuple(c.space)
    c.memory = rule.seed(deepcopy(opening))
    for _, key, event, _ in c.history:
        c.memory = rule.update(c.memory, key, deepcopy(event))
    return c


def evaluate_action(cls, opening, data, move):
    rule = cls()
    return rule.evaluate_action(context(rule, opening, data), deepcopy(move))


def value_branches(cls, opening, data, move):
    rule = cls()
    return rule.value_branches(context(rule, opening, data), deepcopy(move))


def evaluate(cls, opening, data, reverse=False, observed_move=None, after_move=True):
    rule = cls()
    c = context(rule, opening, data)
    if observed_move is not None:
        return rule.forecast(c, observed_move if after_move else None)
    actions = c.actions if c.actions is not None else rule.propose(c, 32)
    if not isinstance(actions, (list, tuple)) or not 1 <= len(actions) <= 32:
        raise ValueError("expected 1..32 candidates")
    if any(a in actions[:i] for i, a in enumerate(actions)):
        raise ValueError("duplicate candidate")
    rows = [{"action": deepcopy(a)} for a in actions]
    if reverse:
        rows.reverse()
    calls.clear()
    move = rule.suggest(c, rows)
    if move not in actions:
        raise ValueError("suggest must choose from its candidate set")
    fallback = bool(calls)
    review = rule.review(data["view"], deepcopy(move)) if hasattr(rule, "review") else False
    # Rebuild the context so the forecast cannot depend on mutating the proposed action.
    forecaster = cls()
    probability = forecaster.forecast(context(forecaster, opening, data), deepcopy(move) if after_move else None)
    return dict(move=move, p=probability, review=review, fallback=fallback,
                candidates=actions if data["actions"] is None else None)
