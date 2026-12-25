"""Hanabi-only adapter to the original guest's public evidence API."""
from contextlib import contextmanager
from contextvars import ContextVar
from parent_events import applicable, outcome, same, valid  # re-export for versioned guest modules
from public_play import key

_frame = ContextVar("hanabi_visible_turn")


@contextmanager
def using_forecasts(stats):
    # The original evidence API accepts history only. Supply this turn's forecasts for the
    # duration of begin(), without modifying the original guest or sharing state across seats.
    token = _frame.set(stats)
    try:
        yield
    finally:
        _frame.reset(token)


def evidence(b, h, seat):
    if b != "hanabi":
        raise ValueError("wrong game")
    return _frame.get()


def probability(b, stats, move, e):
    if b != "hanabi":
        raise ValueError("wrong game")
    return stats["replies"][key(move)][1]
