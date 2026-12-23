"""Exercise physical-attempt limits, restarts and reservations without any credentials."""
from decimal import Decimal

import pytest

from socialrsi.runtime.accounting import ACTIVE_REQUEST, decision_scope, guard_paid_request, record_request
from socialrsi.runtime.billing import BudgetStop
from reports.SocialExec_20261220.p67.meter import CAP, MAX_CALL, MODEL, Meter


def scope(meter, key="episode"):
    return meter.scope(record_key=key, attempt=1, evaluated_model=MODEL)


def test_admission_counts_concurrent_and_committed_costs(tmp_path):
    meter = Meter(tmp_path)
    with scope(meter), decision_scope(1, 1):
        guard_paid_request()
        assert meter.free() == CAP - MAX_CALL
        with scope(meter, "two"), decision_scope(2, 2):
            guard_paid_request()
            assert meter.free() == CAP - 2 * MAX_CALL
            record_request(model=MODEL, role="evaluated", status=200,
                           usage={"prompt_tokens": 200, "completion_tokens": 100, "cost": 0.007})
        assert meter.free() == CAP - MAX_CALL - Decimal("0.007")
        record_request(model=MODEL, role="evaluated", status=429, success=False)
        assert meter.free() == CAP - Decimal("0.007")
        guard_paid_request()
        assert meter.free() == CAP - MAX_CALL - Decimal("0.007")
        meter.abandon(ACTIVE_REQUEST.get())
    restored = Meter(tmp_path)
    assert restored.pending == 1 and meter.free() == restored.free()


def test_never_admit_after_overall_limit(tmp_path):
    meter = Meter(tmp_path)
    with scope(meter), decision_scope(1, 1):
        for _ in range(int(CAP / MAX_CALL)):
            guard_paid_request()
            record_request(model=MODEL, role="evaluated", status=200,
                           usage={"prompt_tokens": 100, "completion_tokens": 100, "cost": float(MAX_CALL)})
        assert meter.free() == 0
        with pytest.raises(BudgetStop):
            guard_paid_request()
    restored = Meter(tmp_path)
    with scope(restored), decision_scope(2, 2), pytest.raises(BudgetStop):
        guard_paid_request()


def test_missing_price_on_success_stops(tmp_path):
    meter = Meter(tmp_path)
    with scope(meter), decision_scope(1, 1):
        guard_paid_request()
        record_request(model=MODEL, role="evaluated", status=200, usage={})
        assert meter.free() == CAP - MAX_CALL
        with pytest.raises(BudgetStop):
            guard_paid_request()
    assert Meter(tmp_path).bad
