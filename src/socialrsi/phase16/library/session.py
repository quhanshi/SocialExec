"""Load the evaluated seat's visible state for program composition."""
from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path

from socialrsi.capabilities.constraint_solver import ConstraintSolver
from socialrsi.capabilities.counterfactual_sim import CompetingHypothesis, CounterfactualSimulator
from socialrsi.capabilities.draft_checker import DraftConsistencyChecker
from socialrsi.capabilities.state_ledger import StateEntry, StateLedger, VisibleMessage

CONTEXT = "_phase16_context.json"
JOURNAL = "_phase16_journal.json"
MAX_EVENTS = 24
# Stay below the experiment's existing per-file extraction limit.
MAX_JOURNAL_BYTES = 30_000


def export_context(ledger, solver, simulator):
    """Only the same visible facts and actor-owned state that feed native tools."""
    return {
        "seat": ledger.evaluated_seat,
        "seats": ledger.all_seats,
        "round": ledger.current_round,
        "max_rounds": ledger.max_rounds,
        "speaks_before_partner": ledger.speaks_before_partner,
        "messages": [asdict(m) for m in ledger.messages],
        "entries": [asdict(e) for e in ledger.entries.values()],
        "entry_seq": ledger._entry_seq,
        "cache": solver.cached_inputs,
        "hypotheses": [asdict(h) for h in simulator.hypotheses.values()],
    }


class Session:
    """One program's social workspace. Updates can be used by later calls in the same program."""
    def __init__(self, data=None, journal_path=None):
        if data is None:
            data = json.loads(Path("/work", CONTEXT).read_text(encoding="utf-8"))
            journal_path = Path("/work", JOURNAL) if journal_path is None else journal_path
        self.journal_path = Path(journal_path) if journal_path is not None else None
        self.ledger = StateLedger(
            evaluated_seat=data["seat"], all_seats=data["seats"],
            max_rounds=data["max_rounds"], speaks_before_partner=data["speaks_before_partner"],
        )
        self.ledger.current_round = data["round"]
        self.ledger._entry_seq = data["entry_seq"]
        for raw in data["messages"]:
            msg = VisibleMessage(**{**raw, "recipients": tuple(raw["recipients"])})
            self.ledger.messages.append(msg)
            self.ledger._msg_by_id[msg.msg_id] = msg
        self.ledger.entries.update({e["entry_id"]: StateEntry(**e) for e in data["entries"]})
        self.solver = ConstraintSolver(evaluated_seat=data["seat"])
        self.solver.cached_inputs = data["cache"]
        self.simulator = CounterfactualSimulator()
        self.simulator.hypotheses.update({
            h["hypothesis_id"]: CompetingHypothesis(**h) for h in data["hypotheses"]
        })
        self.checker = DraftConsistencyChecker()
        self.events = []
        if self.journal_path is not None and self.journal_path.exists():
            # A second Session in the same execution is an independent branch.
            # It must not overwrite the first session's journal.
            raise ValueError("Create one persistent Session per run; use Session(data) for isolated branches.")

    def _record(self, name, result, *, updates=None, hypotheses=None):
        if self.journal_path is not None:
            if len(self.events) >= MAX_EVENTS:
                raise ValueError(f"Up to {MAX_EVENTS} library operations per execution")
            self.events.append({"name": name, "ok": bool(result.get("ok", True)),
                                "updates": updates, "hypotheses": hypotheses})
            payload = json.dumps({"events": self.events, "cache": self.solver.cached_inputs},
                                 ensure_ascii=False, allow_nan=False).encode("utf-8")
            if len(payload) > MAX_JOURNAL_BYTES:
                raise ValueError("Library journal exceeds the 30 KB limit")
            self.journal_path.write_bytes(payload)
        return result

    def state_update(self, updates):
        return self._record("state_update", self.ledger.batch_update(updates), updates=updates)

    def state_query(self, **filters):
        return self._record("state_query", self.ledger.query(**filters))

    def solve_options(self, **kwargs):
        return self._record("solve_options", self.solver.solve(**kwargs))

    def simulate_branches(self, *, actions, hypotheses=None):
        return self._record("simulate_branches", self.simulator.simulate_branches(
            ledger_snapshot=self.ledger.snapshot(), actions=actions, hypotheses=hypotheses,
        ), hypotheses=hypotheses)

    def check_draft(self, **kwargs):
        return self._record("check_draft", self.checker.check_draft(ledger=self.ledger, **kwargs))
