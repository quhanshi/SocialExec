"""One journal across batches. Reserve the maximum allowance before each HTTP attempt."""
from collections import Counter
from decimal import Decimal
from threading import Condition
import time

from socialrsi.runtime.accounting import ACTIVE_REQUEST, UsageJournal
from socialrsi.runtime.storage import append_jsonl_atomic, read_jsonl
from .design import BUDGET, MODEL, RESERVE

CAP = Decimal(BUDGET)
MAX_CALL = Decimal(RESERVE)


def charge(row):
    if row["cost_origin"] == "provider_reported" and row["cost_usd"] is not None:
        cost = Decimal(str(row["cost_usd"]))
        if not cost.is_finite() or cost < 0:
            raise ValueError("Invalid gateway charge")
        return cost
    if row["cost_origin"] == "rejected_no_reported_charge" and not row["ok"]:
        return Decimal(0)
    return MAX_CALL


class Meter(UsageJournal):
    def __init__(self, folder):
        folder.mkdir(exist_ok=True, parents=True)
        super().__init__(folder, {}, streaming=False)
        self.starts = folder / "admissions.jsonl"
        self.condition = Condition(self.lock)
        booked = list(read_jsonl(self.starts))
        journal = list(read_jsonl(self.path))
        attempts = Counter(r["attempt_id"] for r in booked)
        receipts = Counter(r["attempt_id"] for r in journal)
        if receipts - attempts:
            raise RuntimeError("Unreserved gateway requests in this run")
        self.pending = sum((attempts - receipts).values())
        self.spent = sum((charge(r) for r in journal), Decimal(0)) + MAX_CALL * self.pending
        self.active = set()
        self.admission = self.admit
        self.bad = any(charge(r) > MAX_CALL or (r["ok"] and r["cost_origin"] != "provider_reported")
                       for r in journal)
        self.stop = None

    def free(self):
        with self.lock:
            return CAP - self.spent - MAX_CALL * len(self.active)

    def admit(self):
        scope = ACTIVE_REQUEST.get()
        if not scope or scope.evaluated_model != MODEL or not scope.decision:
            return "Unregistered request"
        with self.condition:
            if scope.attempt_id in self.active:
                return "Previous request has not been reconciled"
            while self.free() < MAX_CALL and self.active and not self.bad and not self.write_failed:
                self.condition.wait(timeout=5)
            if self.bad or self.write_failed:
                return "Unconfirmed successful charge or write failure"
            if self.free() < MAX_CALL:
                self.stop = "budget"
                return "P67 overall cost ceiling"
            append_jsonl_atomic(self.starts, dict(attempt_id=scope.attempt_id, key=scope.record_key,
                                                turn=scope.decision[0], at=time.time(), reserved=str(MAX_CALL)))
            self.active.add(scope.attempt_id)
        return None

    def record(self, scope, **kwargs):
        with self.condition:
            if scope.attempt_id not in self.active:
                raise RuntimeError("Request was not admitted")
            try:
                row = super().record(scope, **kwargs)
                actual = charge(row)
                self.spent += actual
                if actual > MAX_CALL or (row["ok"] and row["cost_origin"] != "provider_reported"):
                    self.bad = True
                return row
            except BaseException:
                self.spent += MAX_CALL
                self.bad = True
                raise
            finally:
                self.active.remove(scope.attempt_id)
                self.condition.notify_all()

    def abandon(self, scope):
        # An interruption before journaling remains reserved across restarts.
        with self.condition:
            if scope.attempt_id in self.active:
                self.active.remove(scope.attempt_id)
                self.pending += 1
                self.spent += MAX_CALL
                self.condition.notify_all()
