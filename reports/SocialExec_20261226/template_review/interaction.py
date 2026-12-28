"""Offline reference for one private workspace per episode and seat.

Only the adapter handles a world. This module receives already projected data.
The example callbacks are trusted fixtures, not a sandbox for generated code.
"""
from copy import deepcopy
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Request:
    key: str                 # decision ID, independent of the native clock
    view: Any                # this seat's observation or scoped media handles
    space: Any               # native choices, grammar, bounds, etc.


@dataclass(frozen=True)
class Forecast:
    field: str               # named observable with a defined horizon
    estimate: Any            # categorical, continuous, structured, or abstain
    given: Any = ...         # omitted for predictions independent of our action


@dataclass(frozen=True)
class Choice:
    action: Any              # final choice, may differ from the advisor
    forecasts: tuple[Forecast, ...] = ()
    plan: Any = None         # optional prior commitment, distinct from advice
    version: str = "initial"


@dataclass(frozen=True)
class Sample:
    before: Request
    action: Any              # applied action, never the unexecuted proposal
    field: str
    value: Any
    evidence: str


class SeatLog:
    """Private, episode-local adapter events. No implicit 'next turn' matching."""

    def __init__(self):
        self._history, self._decisions, self._receipts = [], {}, {}
        self._events, self._answers, self._expired, self._end = {}, {}, {}, None
        self._prefix = {}

    def history(self):
        return deepcopy(tuple(self._history))

    def before(self, key):
        """Re-run a rule with its original input, omitting the choice and later events."""
        request, _ = self._decisions[key]
        return deepcopy((request, tuple(self._history[:self._prefix[key]])))

    def _open(self):
        if self._end is not None:
            raise ValueError("episode closed")

    def record(self, request, choice):
        self._open()
        if request.key in self._decisions:
            raise ValueError("decision ID reused")
        entry = deepcopy((request, choice))
        self._prefix[request.key] = len(self._history)
        self._decisions[request.key] = entry
        self._history.append(("decision", *entry))

    def receipt(self, key, applied, *, accepted=True):
        """The adapter canonicalizes actions. No receipt yet means unknown."""
        self._open()
        if key not in self._decisions:
            raise ValueError("unknown receipt")
        if key in self._receipts:
            if self._receipts[key] != (accepted, applied):
                raise ValueError("conflicting receipt")
            return
        self._receipts[key] = (accepted, deepcopy(applied))
        self._history.append(("receipt", key, *self._receipts[key]))

    def observe(self, event, visible, answers=None):
        """answers maps (prior decision ID, field) to a newly revealed value.

        A spontaneous event need not answer anything. An answer can precede
        the receipt. No causal link is inferred from arrival order.
        """
        self._open()
        item = deepcopy((visible, answers or {}))
        if event in self._events:
            if self._events[event] != item:
                raise ValueError("conflicting event")
            return
        for key, field in item[1]:
            if key not in self._decisions or (key, field) in self._answers or (key, field) in self._expired:
                raise ValueError("unknown or already answered question")
        self._events[event] = item
        self._history.append(("event", event, *item))
        for link, value in item[1].items():
            self._answers[link] = (event, value)

    def expire(self, key, field, reason):
        """The adapter closes a specific observation window without inventing a value."""
        self._open()
        link = key, field
        if key not in self._decisions or link in self._answers or link in self._expired or not reason:
            raise ValueError("unknown or closed observation window")
        self._expired[link] = reason
        self._history.append(("expired", key, field, reason))

    def close(self, reason):
        self._open()
        if not reason:
            raise ValueError("missing end reason")
        self._end = reason
        self._history.append(("end", reason))

    def result(self, key, index=0):
        """Return status, value and evidence ID for a pre-registered forecast."""
        forecast = self._decisions[key][1].forecasts[index]
        closed = self._end or (key, forecast.field) in self._expired
        waiting = ("unobservable" if closed else "pending", None, None)
        if forecast.given is not ...:
            if key not in self._receipts:
                return waiting
            accepted, action = self._receipts[key]
            if not accepted or action != forecast.given:
                return "invalidated_condition", None, None
        answer = self._answers.get((key, forecast.field))
        if answer is None:
            return waiting
        event, value = answer
        return "observed", deepcopy(value), event

    def samples(self, field):
        """One actual transition per answered question, regardless of forecasts."""
        rows = []
        for (key, name), (event, value) in self._answers.items():
            accepted, action = self._receipts.get(key, (False, None))
            if accepted and name == field:
                rows.append(Sample(self._decisions[key][0], action, name, value, event))
        return deepcopy(rows)


def collect(batch):
    """Freeze all seat inputs and collect all choices before any native commit.

    batch maps opaque seat IDs to (private log, projected request, controller).
    A single seat is a batch of one. The host submits the returned joint action.
    """
    frozen = {}
    for seat, (log, request, decide) in batch.items():
        log._open()
        if request.key in log._decisions:
            raise ValueError("stale request")
        frozen[seat] = (deepcopy(request), log.history())
    if len({id(v[0]) for v in batch.values()}) != len(batch):
        raise ValueError("shared private log")
    picks = {s: deepcopy(decide(*deepcopy(frozen[s]))) for s, (_, _, decide) in batch.items()}
    if not all(isinstance(pick, Choice) for pick in picks.values()):
        raise ValueError("incomplete batch")
    for seat, (log, _, _) in batch.items():
        log.record(frozen[seat][0], picks[seat])
    return {s: pick.action for s, pick in picks.items()}
