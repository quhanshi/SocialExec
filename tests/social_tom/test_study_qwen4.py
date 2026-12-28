"""Small offline checks. No remote API, game processes or guest executions."""
from collections import Counter
import csv
import json

import httpx
import pytest

from socialrsi.experiments.socialexec_study import calls, design, games, qwen4, report, runner
from socialrsi.experiments.socialexec_study.common import Prompt
from socialrsi.experiments.socialexec_study.journal import MAX_BYTES, Journal, manifest


def test_qwen4_shards():
    shards = [qwen4.panel(shard) for shard in "AB"]
    keys = [{j.scenario for j in jobs} for jobs in shards]
    assert not keys[0] & keys[1]
    assert keys[0] | keys[1] == {f"D{k:02}" for k in range(1, 61)}
    for jobs in shards:
        assert len(jobs) == len({j.record_key for j in jobs}) == 120
        assert Counter(j.arm for j in jobs) == {arm: 30 for arm in design.PILOT}
        assert all(j.data.model == qwen4.MODEL and j.data.effort == "high" for j in jobs)
        text = [j.data for j in jobs if j.arm == "Text"]
        assert set(Counter(t.item_id for t in text).values()) == {2}
        assert Counter(t.benchmark for t in text) == {"ct": 12, "rhs": 6, "hanabi": 12}


def test_full_panel_balances_pairs_and_seats():
    from socialrsi.experiments.socialexec_study import qwen4_full as full

    a, b = (qwen4.panel(shard, full=True) for shard in "AB")
    assert len({j.record_key for j in a + b}) == len({j.data.record_key for j in a + b}) == 1344
    assert len({j.data.pair_key for j in a + b}) == 144
    assert len({j.data.opening_sha256 for j in a + b}) == 72
    assert set(full.SHARED) == {"Text", "Program", "Generic", "HistoryReplay", "CodeAct",
                                "CodeActMemory", "ToM-Guide", "HypotheticalMinds"}
    for jobs in (a, b):
        assert all(j.data.effort == "high" for j in jobs)
        assert sum(j.arm != "Program" for j in jobs) == 600
        for name, others in full.OTHERS.items():
            subset = [j for j in jobs if j.data.benchmark == name]
            arms = set(full.SHARED + design.SPECIAL[name])
            assert Counter(j.arm for j in subset) == {arm: 24 for arm in arms}
            texts = [j.data for j in subset if j.arm == "Text"]
            assert len({t.cluster_key for t in texts}) == 24
            counts = Counter((t.evaluated_seat, t.other_roles) for t in texts)
            assert len(counts) == 2 * len(others) and set(counts.values()) == {12 // len(others)}
            for t in texts:
                paired = [j for j in subset if j.data.pair_key == t.pair_key]
                assert {j.arm for j in paired} == arms
                assert {j.spec["opening"] for j in paired} == {t.opening_sha256}
                assert {j.arm for j in paired if j.data.initial_workspace} == {"Program", full.MAIN}
                assert len({j.spec["program_sha256"] for j in paired if j.data.initial_workspace}) == 1


def test_full_amd_formats(tmp_path):
    from socialrsi.experiments.socialexec_study.external import NativePrompt

    payloads = []

    def send(req):
        payloads.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    with Journal(tmp_path, create=True) as db, httpx.Client(
        transport=httpx.MockTransport(send), headers={"Authorization": "Bearer fake"}
    ) as client:
        for python in (True, False):
            qwen4.Radeon(client, db)(NativePrompt("JSON or code", [], "test", None, allow_python=python))
    assert "response_format" not in payloads[0]
    assert payloads[1]["response_format"] == {"type": "json_object"}
    assert all(p["model"] == qwen4.MODEL and p["reasoning_effort"] == "high" for p in payloads)
    assert all("temperature" not in p and p["max_tokens"] == 32768 for p in payloads)
    spec = qwen4.protocol("A", {"guest": "stub"}, 18, full=True)
    assert spec["effort"] == "high" and spec["temperature_policy"] == "provider_default"
    assert "temperature" not in spec


def test_amd_sampling_cutover(tmp_path):
    jobs = [j for j in qwen4.panel("A", full=True) if j.arm == "Text"][:4]
    settings = qwen4.protocol("A", {"guest": "stub"}, 18, full=True)
    settings["sampling_change"] = {"last_previous_id": 2}
    with Journal(tmp_path, create=True) as db:
        db.bind(manifest("screen", [j.scenario for j in jobs], settings, jobs))
        meter = calls.Meter(db, live=True)
        meter.interval = 0
        for t, index in enumerate((0, 1, 1, 2), start=1):
            ask = calls.Session(jobs[index].record_key, meter, lambda _: calls.Reply(text='{"ok":true}'))
            assert ask(str(t), Prompt("game", "test", {}), bool, turn=t)
    report.export(tmp_path)
    with (tmp_path / "games.csv").open(encoding="utf8", newline="") as stream:
        labels = {r["condition"]: r["sampling"] for r in csv.DictReader(stream)}
    assert [labels[j.scenario] for j in jobs] == [
        "temperature_0", "mixed", "provider_default", "no_requests"
    ]
    items = (tmp_path / "requests.jsonl").read_text(encoding="utf8").splitlines()
    assert [json.loads(s)["sampling"] for s in items] == ["temperature_0"] * 2 + ["provider_default"] * 2


def test_amd_long_prompt_and_transport_retry_resume(tmp_path, monkeypatch):
    job = next(j for j in qwen4.panel("A", full=True) if j.arm == "Generic")
    question = Prompt("game", "Test", {"records": "x" * MAX_BYTES + " end"})
    sent = []

    def send(req):
        sent.append(json.loads(req.content)["messages"])
        if len(sent) == 2:
            raise httpx.ReadTimeout("late", request=req)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok":true}'}}]})

    with Journal(tmp_path, create=True) as db, httpx.Client(
        transport=httpx.MockTransport(send), headers={"Authorization": "Bearer mock-key"}
    ) as client:
        settings = qwen4.protocol("A", {"guest": "stub"}, 18, full=True)
        db.bind(manifest("screen", [job.scenario], settings, [job]))
        meter = calls.Meter(db, live=True)
        meter.interval = 0
        waits = []
        monkeypatch.setattr(meter, "amd_backoff", waits.append)
        ask = calls.Session(job.record_key, meter, qwen4.Radeon(client, db))
        assert ask("long", question, bool, turn=44) == {"ok": True}
        assert ask("late", question, bool, turn=45) == {"ok": True}
        assert waits == [5] and db.billing()["ambiguous"] == 0
        assert [tuple(r) for r in db.db.execute(
            "select ordinal,state,http,finish from attempts where step='late' order by ordinal"
        )] == [(1, "retry", None, "ReadTimeout"), (2, "ok", 200, None)]
        resumed = calls.Session(job.record_key, calls.Meter(db, live=True), qwen4.Radeon(client, db))
        assert resumed("long", question, bool, turn=44) == {"ok": True}
        assert resumed("late", question, bool, turn=45) == {"ok": True}
        assert sent == [question.messages()] * 3
        assert db.billing()["retries"] == 1


def test_amd_monitor_and_resume(tmp_path, monkeypatch, capsys):
    job = next(j for j in qwen4.panel("A") if j.arm == "Text")
    calls = []

    def send(req):
        body = json.loads(req.content)
        assert str(req.url) == qwen4.URL
        assert body["model"] == "Qwen4-35B-A3B" and body["reasoning_effort"] == "high"
        assert "temperature" not in body
        assert body["response_format"] == {"type": "json_object"}
        assert body["messages"][1]["content"] == '{"visible":1}'
        calls.append(1)
        return httpx.Response(200, headers={"x-ratelimit-remaining-user-daily-usd": "1.2"}, json={
            "choices": [{"message": {"content": '{"ok":true}'}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 23, "completion_tokens": 7},
        })

    def game(task, ask, image):
        assert ask("step", Prompt("game", "Test", {"visible": 1}), lambda r: r["ok"], turn=1)
        return dict(score=1, termination="fixture", turns=[], revisions=[], policy_runs=[])

    monkeypatch.setattr(games, "run", game)
    with Journal(tmp_path, create=True) as db, httpx.Client(
        transport=httpx.MockTransport(send), headers={"Authorization": "Bearer mock-key"}
    ) as client:
        spec = manifest("screen", [job.scenario], qwen4.protocol("A", {"guest": "stub"}, 18), [job])
        db.bind(spec)
        for _ in range(2):
            status = runner.execute(db, [job], sender=qwen4.Radeon(client, db))
            assert status["completed"] == 1 and not status["billing_anomaly"]
            assert status["usage"]["input_tokens"] == 23 and status["booked_usd"] is None
            assert status["account"]["remaining"] == "1.2"
    assert len(calls) == 1
    assert "Qwen4-35B-A3B / A" in capsys.readouterr().err
    report.export(tmp_path)
    assert "mock-key" not in (tmp_path / "requests.jsonl").read_text(encoding="utf8")
    assert "美元" not in (tmp_path / "report.md").read_text(encoding="utf8")


@pytest.fixture
def amd_db(tmp_path, monkeypatch):
    waits = []
    monkeypatch.setattr(calls.Meter, "amd_backoff", lambda self, seconds: waits.append(seconds))
    with Journal(tmp_path, create=True) as db:
        db.bind(manifest("screen", [], qwen4.protocol("A", {"guest": "stub"}, 18, full=True), []))
        meter = calls.Meter(db, live=True)
        meter.interval = 0
        yield db, meter, waits


def test_amd_only_isolate_exhausted_step(amd_db):
    db, meter, waits = amd_db
    prompt = Prompt("game", "test", {})
    down = lambda _: calls.Reply(status=None, kind="transport")
    ask = calls.Session("one", meter, down)
    assert ask("a", prompt, bool, turn=4) is None
    assert ask("b", prompt, bool, turn=4) is None
    assert ask.missing_turn == 4 and not meter.stopped
    assert waits == [5, 15] and db.turn_count("one", 4) == 3
    assert [r[0] for r in db.db.execute("select state from attempts order by id")] == ["retry", "retry", "failed"]
    other = calls.Session("two", meter, lambda _: calls.Reply(text='{"good":true}'))
    assert other("a", prompt, bool, turn=4) == {"good": True}
    assert not meter.stopped and meter.outage_streak == 0
    resumed = calls.Session("one", calls.Meter(db, live=True), lambda _: pytest.fail("reissued"))
    assert resumed("a", prompt, bool, turn=4) is None and resumed.missing_turn == 4


def test_amd_interrupted_retry_preserves_budget_and_prompt(amd_db):
    db, meter, _ = amd_db
    prompt = Prompt("game", "test", {})
    meter.limit = 1
    with pytest.raises(calls.Pause, match="request_limit"):
        calls.Session("one", meter, lambda _: calls.Reply(status=None, kind="transport"))(
            "x", prompt, bool, turn=1)
    resumed = calls.Meter(db, live=True)
    resumed.interval = 0
    ask = calls.Session("one", resumed, lambda _: calls.Reply(text='{"ok":true}'))
    assert ask("x", prompt, bool, turn=1)
    assert db.turn_count("one", 1) == 2
    assert ask("y", prompt, bool, turn=1)
    assert ask("z", prompt, bool, turn=1)
    ask.send = lambda _: calls.Reply(status=503, kind="retry")
    assert ask("too-late", prompt, bool, turn=1) is None
    assert db.turn_count("one", 1) == 5 and not resumed.stopped
    assert db.lookup("one", "too-late", calls.digest(prompt.messages()))["state"] == "failed"


def test_amd_outage_and_manual_pause(amd_db):
    db, meter, _ = amd_db
    prompt = Prompt("game", "test", {})
    down = lambda _: calls.Reply(status=503, kind="retry")
    with pytest.raises(calls.Pause, match="gateway_unavailable"):
        for i in range(10):
            calls.Session(str(i), meter, down)("x", prompt, bool, turn=1)
    assert db.count() == 16 and not meter.active
    assert db.billing()["in_flight"] == db.billing()["ambiguous"] == 0
    meter = calls.Meter(db, live=True)
    db.set("pause", True)
    with pytest.raises(calls.Pause, match="manual_pause"):
        calls.Session("later", meter, down)("x", prompt, bool, turn=1)
    assert db.count() == 16


@pytest.mark.parametrize(("status", "body", "reason"), [
    (401, "unauthorized", "gateway_fatal"), (403, "insufficient balance", "gateway_fatal"),
    (429, "insufficient_quota", "gateway_fatal"), (429, "busy", "rate_limited"),
])
def test_amd_hard_errors_still_stop(amd_db, status, body, reason):
    db, meter, waits = amd_db
    def send(req):
        return httpx.Response(status, text=body, headers={"Retry-After": "301" if body=="busy" else "5"})
    with httpx.Client(transport=httpx.MockTransport(send)) as client:
        with pytest.raises(calls.Pause, match=reason):
            calls.Session("one", meter, qwen4.Radeon(client, db))("x", Prompt("game","test",{}), bool, turn=1)
    assert not waits and db.count() == 1 and not meter.active


def test_amd_bad_envelope_vs_bad_decision(amd_db):
    db, meter, waits = amd_db
    replies = iter([httpx.Response(200, text="broken body"),
                    httpx.Response(502, text="busy"),
                    httpx.Response(200, json={"choices":[{"message":{"content":"not JSON"}}]})])
    with httpx.Client(transport=httpx.MockTransport(lambda _: next(replies)),
                      headers={"Authorization":"Bearer test"}) as client:
        ask = calls.Session("one", meter, qwen4.Radeon(client, db))
        assert ask("x", Prompt("game","test",{}), bool, turn=1) is None
        assert ask.missing_turn is None and not meter.stopped
    assert waits == [5,15] and db.billing()["parse_failures"] == 1 and db.count() == 3


def test_amd_legacy_unconfirmed_stays_sealed(amd_db):
    db, meter, _ = amd_db
    prompt = Prompt("game", "test", {})
    with pytest.raises(calls.Pause, match="gateway_unknown"):
        calls.Session("one", meter, lambda _: calls.Reply(status=None, kind="unknown"))("x", prompt, bool)
    assert calls.Meter(db, live=True).stopped == "unreconciled_receipts"
    db.recover(seal_missing=True)
    ask = calls.Session("one", calls.Meter(db, live=True), lambda _: pytest.fail("reissued"))
    assert ask("x", prompt, bool) is None
    assert db.billing()["sealed_missing"] == 1


def test_amd_power_loss_vs_short_rate_limit(amd_db):
    db, meter, waits = amd_db
    prompt = Prompt("game", "test", {})
    responses = iter([
        httpx.Response(429, text="busy", headers={"retry-after": "2"}),
        httpx.Response(200, json={"choices": [{"message": {"content": "{\"ok\":true}"}}]}),
        httpx.Response(429, text="busy", headers={"x-ratelimit-remaining-user-daily-usd": "0"}),
    ])
    with httpx.Client(transport=httpx.MockTransport(lambda _: next(responses)),
                      headers={"Authorization": "Bearer test"}) as client:
        ask = calls.Session("one", meter, qwen4.Radeon(client, db))
        assert ask("short", prompt, bool, turn=1) == {"ok": True}
        with pytest.raises(calls.Pause, match="gateway_fatal"):
            ask("empty", prompt, bool, turn=2)
        assert db.get("account")["remaining"] == "0"
        assert waits == [5] and db.count() == 3


def test_amd_runner_continues_after_exhaustion(tmp_path, monkeypatch):
    jobs = [j for j in qwen4.panel("A") if j.arm == "Text"][:2]
    monkeypatch.setattr(calls.Meter, "amd_backoff", lambda *a: None)
    original = calls.Meter.__init__

    def sequential(self, *args, **kwargs):
        original(self, *args, **kwargs)
        self.workers, self.interval = 1, 0

    def game(task, ask, image):
        answer = ask("step", Prompt("game", "test", {}), bool, turn=7)
        if answer is None:
            return dict(score=None, failure="invalid_decision", turn=7, turns=[])
        return dict(score=1, turns=[])

    replies = iter([calls.Reply(status=None, kind="transport")] * 3 + [calls.Reply(text='{"ok":true}')])
    monkeypatch.setattr(calls.Meter, "__init__", sequential)
    monkeypatch.setattr(games, "run", game)
    with Journal(tmp_path, create=True) as db:
        db.bind(manifest("screen", [], qwen4.protocol("A", {"guest": "stub"}, 18), jobs))
        for _ in range(2):
            status = runner.execute(db, jobs, show=False, sender=lambda _: next(replies))
            assert status["completed"] == 2 and status["gateway_requests"] == 4
            assert status["retries"] == 2 and not status["ambiguous"]
            assert db.results()[jobs[0].record_key]["failure"] == "missing_response"
            assert db.results()[jobs[1].record_key]["score"] == 1
