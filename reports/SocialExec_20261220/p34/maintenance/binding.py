"""Offline prototype. Receives values, never runs guest code or chooses a game action."""
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

Value = int | str


@dataclass(frozen=True)
class Record:
    turn: int
    version: str
    name: str | None
    value: Value
    candidates: Mapping[str, Value | None]


class Ledger:
    """One instance per episode, seat and prediction target. Only revealed feedback is scored."""

    def __init__(self):
        self._pending = None
        self._settled = []
        self._last_turn = 0

    def _record(self, turn, version, name, value, candidates):
        if turn <= self._last_turn or self._pending is not None:
            raise ValueError("A previous commitment cannot be overwritten")
        if not version or value is None:
            raise ValueError("Missing version or primary prediction")
        record = Record(turn, version, name, value, MappingProxyType(dict(candidates)))
        self._pending = record
        self._last_turn = turn
        return record

    def commit(self, turn, version, candidates, *, use, expected=None, probes=()):
        """Bind one rule by name. Optional probes pair candidate outputs with model-declared expectations."""
        if not use or candidates.get(use) is None:
            raise ValueError("Selected rule is missing or abstained")
        value = candidates[use]
        if expected is not None and value != expected:
            raise ValueError("Selected prediction conflicts with the declared forecast")
        for outputs, wanted in probes:
            if use not in outputs or outputs[use] != wanted:
                raise ValueError("Selected rule failed a declared example")
        return self._record(turn, version, use, value, candidates)

    def import_legacy(self, turn, version, candidates, primary):
        # A scalar V3 forecast cannot prove which named function produced it.
        return self._record(turn, version, None, primary, candidates)

    def reveal(self, turn, observed):
        """The host supplies the next public observation. None closes an unscorable turn."""
        r = self._pending
        if r is None or turn != r.turn:
            raise ValueError("No matching outstanding prediction")
        if observed is not None:
            self._settled.append((r, observed))
        self._pending = None

    def review(self, turn, version, candidates):
        """Compare only common scored turns of the same version. No threshold or automatic switch."""
        if self._pending is not None or turn <= self._last_turn:
            raise ValueError("Review must precede commitment and follow settlement")
        history = [(r,y) for r,y in self._settled if r.version == version]
        if not history:
            return None
        last, observed = history[-1]
        if last.turn != turn-1 or last.value == observed:
            return None
        evidence = {}
        for name, value in candidates.items():
            if value is None:
                continue
            common = [(r,y) for r,y in history if r.candidates.get(name) is not None]
            if not common:
                continue
            evidence[name] = dict(value=value, n=len(common),
                                  saved=sum(r.candidates[name]==y and r.value!=y for r,y in common),
                                  harmed=sum(r.candidates[name]!=y and r.value==y for r,y in common))
        return dict(turn=last.turn, primary_name=last.name, prediction=last.value,
                    observed=observed, candidates=evidence)
