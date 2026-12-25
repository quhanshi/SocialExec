"""Billing, isolation, resume and reuse tests. No model or network."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import threading
import json

import httpx

import pytest

from socialrsi.experiments.socialexec_study import calls, design, gateway, journal, runner, report
from socialrsi.experiments.socialexec_study.common import Prompt, STUDY, digest
from socialrsi.experiments.socialexec_study.gateway import Reply
from socialrsi.experiments.socialexec_study.journal import Journal

QUESTION = Prompt("rhs", "Return one object.", {"public": []})
OK = '{"x":1}'


def setup_db(tmp_path, cap="3"):
    db = Journal(tmp_path, create=True)
    db.bind({"suite": "rhs", "protocol": {"mode": "live", "budget_usd": cap}, "jobs": {"job": {}}})
    return db


def test_concurrent_admission_and_persisted_cap(tmp_path):
    with setup_db(tmp_path, "0.15") as db:
        enrolled = []
        batch = calls.Meter(db, live=True)
        barrier = threading.Barrier(2, timeout=10)

        def send(prompt):
            enrolled.append(db.billing()["booked_usd"])
            barrier.wait()
            return Reply(OK, price="0.06")

        def worker(i):
            try:
                return calls.Session(str(i), batch, send)("q", QUESTION, lambda r: True)
            except calls.Pause:
                return None

        with ThreadPoolExecutor(max_workers=16) as pool:
            results = list(pool.map(worker, range(16)))
        assert len(enrolled) == sum(x is not None for x in results) == 2
        assert all(Decimal(x) <= Decimal(".15") for x in enrolled)
        assert batch.stopped == "budget"
    with Journal(tmp_path) as db:
        batch = calls.Meter(db, live=True)
        with pytest.raises(calls.Pause, match="budget"):
            calls.Session("new", batch, send)("q", QUESTION, lambda r: True)
        assert db.billing()["booked_usd"] == "0.12"
        assert db.count() == 2


def test_16_workers_have_at_most_16_in_flight(tmp_path):
    with setup_db(tmp_path) as db:
        batch = calls.Meter(db, live=True)
        gate = threading.Barrier(16, timeout=15)
        peaks = []

        def send(prompt):
            gate.wait()
            peaks.append(db.billing()["in_flight"])
            return Reply(OK, price=0.001)

        def call(i):
            return calls.Session(str(i), batch, send)("q", QUESTION, lambda r: True)

        with ThreadPoolExecutor(max_workers=16) as pool:
            assert len(list(pool.map(call, range(16)))) == 16
        assert max(peaks) == 16 and db.billing()["reported_usd"] == "0.016"


def test_cache_stamp_invalids_retries_and_per_turn_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(calls.time, "sleep", lambda _: None)
    responses = iter(
        [
            Reply(status=429, kind="limit"),
            Reply(OK, price=".001"),
            Reply("bad", price=".002"),
            Reply(OK, price=".001"),
            Reply(OK, price=".002"),
        ]
    )
    with setup_db(tmp_path) as db:
        s = calls.Session("job", calls.Meter(db, live=True), lambda _: next(responses))
        p = Prompt("game", "go", {"view": {}})
        assert s("1", p, bool, turn=1) == {"x": 1}
        assert s("1", p, bool, turn=1) == {"x": 1}
        with pytest.raises(ValueError, match="request changed"):
            s("1", QUESTION, bool, turn=1)
        assert s("2", p, bool, turn=1) is None
        assert s("2", p, bool, turn=1) is None
        for i in (3, 4):
            assert s(str(i), p, bool, turn=1) == {"x": 1}
        assert s("5", p, bool, turn=1) is None
        total = db.billing()
        assert total["attempts"] == 5 and total["retries"] == total["rate_limits"] == 1
        assert total["parse_failures"] == 1 and total["failed_requests"] == 2
        assert total["booked_usd"] == "0.006"
        assert s.cache("work", "abc", lambda: {"out": "x"}) == s.cache("work", "abc", lambda: 1 / 0)
        with pytest.raises(ValueError, match="replay mismatch"):
            s.cache("work", "xyz", lambda: None)


def test_interrupted_or_unpriced_does_not_reopen_money(tmp_path):
    with setup_db(tmp_path) as db:
        db.reserve("job", "lost", 1, 1, QUESTION, digest(QUESTION.messages()), Decimal(".06"))
    with Journal(tmp_path) as db:
        assert db.billing()["held_usd"] == "0.06"
        with pytest.raises(calls.Pause):
            calls.Session("job", calls.Meter(db, live=True), lambda _: 1 / 0)("new", QUESTION, bool)
        db.recover(seal_missing=True)
        s = calls.Session("job", calls.Meter(db, live=True), lambda _: 1 / 0)
        assert s("lost", QUESTION, bool) is None
        assert db.billing()["booked_usd"] == "0.06" and db.billing()["sealed_missing"] == 1
    with setup_db(tmp_path / "missing") as db:
        s = calls.Session("job", calls.Meter(db, live=True), lambda _: Reply(OK))
        assert s("q", QUESTION, bool) == {"x": 1}
        assert db.billing()["booked_usd"] == "0.075"
        assert db.billing()["unpriced"] == 1
        with pytest.raises(calls.Pause):
            calls.Meter(db, live=True).check()


def test_scripted_no_gateway_pause_resume_and_report(tmp_path, monkeypatch):
    if not (STUDY / "rhs_checks.csv").exists():
        pytest.skip("v1.1 fixtures absent")
    monkeypatch.setattr(runner, "Gateway", lambda: pytest.fail("opened gateway"))
    path = tmp_path / "diag"
    status = runner.run(path, "rhs", "scripted", only=["R01"], limit=5, show=False)
    assert status["stop_reason"] == "request_limit" and status["attempts"] == 5
    assert runner.resume(path, show=False)["attempts"] == 34
    assert runner.resume(path, show=False)["new_attempts"] == 0
    with pytest.raises(ValueError, match="identity"):
        runner.run(path, "rhs", "live", only=["R01"], show=False)
    with pytest.raises(ValueError):
        runner.run(path, "rhs", "live", budget=3.01, show=False)
    output = report.export(path)
    assert output["status"]["gateway_requests"] == 0 and output["mode"] == "scripted"
    assert output["tables"]["all"]["paired"] == ["R01"]
    assert len((path / "requests.jsonl").read_text(encoding="utf-8").splitlines()) == 34


def test_pause_during_request_drains_inflight_and_reuses_answers(tmp_path):
    if not (STUDY / "rhs_checks.csv").exists():
        pytest.skip("v1.1 fixtures absent")
    jobs = design.jobs("rhs", ["R01"])
    spec = journal.manifest("rhs", ["R01"], dict(mode="live", budget_usd="3", images={}), jobs)
    released = threading.Event()
    entered = threading.Barrier(3, timeout=10)

    def send(prompt):
        entered.wait()
        assert released.wait(10)
        return Reply(gateway.scripted(prompt).text, price="0.001")

    with Journal(tmp_path, create=True) as db:
        db.bind(spec)
        with ThreadPoolExecutor(max_workers=1) as pool:
            running = pool.submit(runner.execute, db, jobs, sender=send, show=False)
            entered.wait()
            with Journal(tmp_path) as operator:
                assert Decimal(operator.billing()["held_usd"]) == Decimal("0.15")
                assert Decimal(operator.billing()["held_cny"]) == Decimal("1")
                operator.set("pause", True)
            released.set()
            status = running.result(timeout=15)
            assert status["stop_reason"] == "manual_pause" and status["in_flight"] == 0
            assert status["attempts"] == 2 and status["reported_usd"] == "0.002"
        done = runner.execute(
            db, jobs, sender=lambda p: Reply(gateway.scripted(p).text, price=".001"), show=False
        )
        assert done["completed"] == 2 and done["attempts"] == 34 and done["reported_usd"] == "0.034"
        assert runner.execute(db, jobs, sender=lambda _: 1 / 0, show=False)["new_attempts"] == 0


def test_gateway_wire_and_http_receipt_use_in_memory_transport(tmp_path, monkeypatch):
    """Exercise the real SDK with a fake key and a memory-only httpx transport."""
    import openai
    from socialrsi.env import ModelCredentials

    wires = []

    def handle(req):
        wire = json.loads(req.content)
        wires.append(wire)
        if len(wires) == 1:
            return httpx.Response(429, json={"error": {"message": "busy"}}, headers={"retry-after": "1"})
        return httpx.Response(
            200,
            json={
                "id": "fake",
                "object": "chat.completion",
                "created": 0,
                "model": gateway.MODEL,
                "choices": [dict(index=0, finish_reason="stop", message=dict(role="assistant", content=OK))],
                "usage": dict(prompt_tokens=12, completion_tokens=5, total_tokens=17),
            },
        )

    credentials = ModelCredentials("https://api.deepseek.com", "not-a-key", gateway.MODEL)
    monkeypatch.setattr(gateway.Gateway, "credentials", staticmethod(lambda: credentials))
    monkeypatch.setattr(
        openai,
        "DefaultAsyncHttpxClient",
        lambda **kwargs: httpx.AsyncClient(transport=httpx.MockTransport(handle), **kwargs),
    )
    client = gateway.Gateway()
    try:
        with setup_db(tmp_path) as db:
            s = calls.Session("private-job", calls.Meter(db, live=True), client)
            for _ in range(2):
                assert s("private-step", QUESTION, bool) == {"x": 1}
            assert len(wires) == 2 and wires[0] == wires[1]
            assert wires[0] == {
                "messages": QUESTION.messages(),
                "response_format": {"type": "json_object"},
                "model": "deepseek-flash",
                "max_tokens": 32768,
                "reasoning_effort": "low",
            }
            stats = db.billing()
            assert stats["reported_usd"] == "0" and stats["unpriced"] == 0
            assert Decimal(stats["booked_usd"]) == Decimal("0.00000960")
            assert Decimal(stats["booked_cny"]) == Decimal("0.000064")
            assert stats["retries"] == stats["rate_limits"] == 1 and stats["in_flight"] == 0
            assert stats["usage"]["input_tokens"] == 12 and stats["usage"]["output_tokens"] == 5
    finally:
        client.close()


def test_three_rate_limits_stop_dispatch_and_keep_rejection_receipts(tmp_path, monkeypatch):
    with setup_db(tmp_path) as db:
        batch = calls.Meter(db, live=True)
        count = 0

        def reject(_):
            nonlocal count
            count += 1
            return Reply(status=429, kind="limit", retry_after=1)

        def expire(timeout):
            assert timeout > 0 and batch.cooldown > 0
            batch.cooldown = 0

        monkeypatch.setattr(batch.condition, "wait", expire)
        s = calls.Session("job", batch, reject)
        with pytest.raises(calls.Pause, match="rate_limited"):
            s("q", QUESTION, bool)
        with pytest.raises(calls.Pause, match="rate_limited"):
            s("later", QUESTION, bool)
        assert count == 3
        billing = db.billing()
        assert billing["retries"] == 2
        assert billing["failed_requests"] == billing["rejected_without_charge"] == 3
        assert billing["rate_limits"] == 3 and billing["in_flight"] == 0
        assert Decimal(billing["booked_usd"]) == 0
        assert all(r["cost"] is None for r in db.export())


def test_monitor_flags_a_crash_only_when_the_writer_lock_is_free(tmp_path):
    from socialrsi.experiments.socialexec_study.__main__ import operator_status, progress
    from socialrsi.runtime.storage import run_lock

    with setup_db(tmp_path) as db:
        db.set("activity", dict(phase="running", active=["job"], updated=0))
        with run_lock(tmp_path):
            assert operator_status(db)["phase"] == "running"
        status = operator_status(db)
        assert status["phase"] == "interrupted" and status["last_active"] == ["job"]
        assert progress(status)["active"] == []


def test_oversize_input_rejected_before_spend_and_unknown_receipt_held(tmp_path):
    with setup_db(tmp_path) as db:
        s = calls.Session("job", calls.Meter(db, live=True), lambda _: Reply(kind="retry", status=None))
        with pytest.raises(ValueError, match="prompt exceeds"):
            s("q", Prompt("rhs", "x" * journal.MAX_BYTES, {}), bool)
        assert db.count() == 0
        with pytest.raises(calls.Pause, match="gateway_unknown"):
            s("q", QUESTION, bool)
        assert db.billing()["ambiguous"] == 1 and db.billing()["booked_usd"] == "0.075"
        assert calls.Meter(db, live=True).stopped == "unreconciled_receipts"
        db.recover(seal_missing=True)
        assert calls.Session("job", calls.Meter(db, live=True), lambda _: 1 / 0)("q", QUESTION, bool) is None
        assert db.count() == 1 and db.billing()["booked_usd"] == "0.075"


def test_out_of_bound_charge_blocks_dispatch_across_process_restarts(tmp_path):
    with setup_db(tmp_path) as db:
        meter = calls.Meter(db, live=True)
        s = calls.Session("job", meter, lambda _: Reply(OK, price="0.0751"))
        assert s("step", QUESTION, bool) == {"x": 1}
        assert meter.stopped == "billing_anomaly"
        with pytest.raises(calls.Pause):
            s("next", QUESTION, bool)
        assert db.billing()["booked_usd"] == "0.0751"
    with Journal(tmp_path) as db:
        assert calls.Meter(db, live=True).stopped == "unreconciled_receipts"
        assert db.billing()["billing_anomaly"] and db.count() == 1


def test_extension_keeps_ledger_and_dispatches_nothing_during_preview(tmp_path, monkeypatch):
    from argparse import Namespace
    from socialrsi.experiments.socialexec_study import __main__ as cli

    if not (STUDY / "pilot.csv").exists():
        pytest.skip("v1.1 fixtures absent")
    monkeypatch.setattr(cli, "RUNS", tmp_path)
    monkeypatch.setattr(runner, "Gateway", lambda: pytest.fail("unexpected real client"))
    jobs = design.jobs("pilot")
    settings = design.protocol("pilot", "live", {}, Decimal("0.4"), journal.RESERVE)
    batch = tmp_path / "pilot"
    with Journal(batch, create=True) as db:
        db.bind(journal.manifest("pilot", [], settings, jobs))
        s = calls.Session(jobs[0].record_key, calls.Meter(db, live=True), lambda _: Reply(OK, price="0.01"))
        s("first", QUESTION, bool)
        for job in jobs:
            db.finish(job.record_key, {"score": 0})
    summary = cli.preview(Namespace(suite="screen", only=[], reuse="pilot"))
    assert summary["remaining_to_dispatch"] == 372 and summary["reusable_if_environment_matches"] == 48
    assert summary["booked_usd"] == "0.01" and summary["new_requests"] == 0
    with Journal(batch) as db:
        assert db.get("manifest")["suite"] == "pilot" and db.count() == 1
    monkeypatch.setattr(design, "environment", lambda jobs: {})

    def inspect_only(db, jobs, **kwargs):
        assert len(jobs) == 420 and len(db.finished()) == 48 and db.count() == 1
        assert db.get("manifest")["protocol"]["budget_usd"] == "0.4"
        assert db.billing()["booked_usd"] == "0.01"
        return {"no_dispatch": True}

    monkeypatch.setattr(runner, "execute", inspect_only)
    assert runner.resume(batch, extend=True) == {"no_dispatch": True}
