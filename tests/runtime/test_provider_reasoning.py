"""No credentials and no network. The model can only receive its own answer on replay."""
import asyncio
from contextlib import closing
from decimal import Decimal
import json
import sqlite3
from types import SimpleNamespace

import httpx
import openai
import pytest

from socialrsi.experiments.socialexec_loop import gateway, ledger
from socialrsi.experiments.socialexec_study import gateway as official
from socialrsi.experiments.socialexec_study.common import Prompt
from socialrsi.experiments.socialexec_study.journal import Journal
from socialrsi.runtime import request_runner
from socialrsi.runtime.accounting import UsageJournal, decision_scope, usage_report
from socialrsi.runtime.reasoning import reasoning_content, response_reasoning
from socialrsi.runtime.storage import read_jsonl
from socialrsi.runtime.transport import raw_chat


TEXT = "第一段\nsecond line  "
ANSWER = '{"move":"run","auto":true}'
MESSAGES = [{"role": "system", "content": "rules"}, {"role": "user", "content": "turn"}]


def test_loop_32k_output_changes_only_limit_and_preserves_historical_trials():
    bodies = [json.loads(gateway.wire(MESSAGES, trial)) for trial in range(4)]
    assert [b.pop("max_tokens") for b in bodies] == [8192, 12288, 16384, 32768]
    assert all(b == bodies[0] for b in bodies)
    assert "temperature" not in bodies[-1]
    with pytest.raises(RuntimeError, match="prompt format"):
        gateway.wire(MESSAGES, 4)


def completion(**fields):
    return dict(id="sample", object="chat.completion", model=gateway.MODEL, created=1,
                choices=[dict(index=0, finish_reason="stop",
                              message=dict(role="assistant", content=ANSWER, **fields))],
                usage=dict(prompt_tokens=11, completion_tokens=10, total_tokens=21, cost=.001,
                           completion_tokens_details={"reasoning_tokens": 7}))


@pytest.mark.parametrize("field", ["reasoning_content", "reasoning", "thinking"])
def test_capture_text_not_tokens_or_answer(field):
    assert response_reasoning(completion(**{field: TEXT})) == TEXT
    assert response_reasoning(completion()) is None
    assert reasoning_content({"reasoning_content": "", "reasoning": TEXT, "thinking": "duplicate"}) == TEXT
    assert reasoning_content({"content": "<think>ordinary answer</think>"}) is None


def test_structured_text_and_guardrails():
    assert reasoning_content({"reasoning_details": [
        {"type": "reasoning.text", "text": "first "}, {"type": "reasoning.text", "text": "part"},
        {"type": "reasoning.encrypted", "data": "secret"}, {"type": "reasoning.summary", "text": "other"},
    ]}) == "first part"
    assert reasoning_content({"thinking": " \n ", "reasoning_tokens": 80}) is None
    assert reasoning_content({"reasoning_details": [{"type": "encrypted", "data": "opaque"}]}) is None
    assert reasoning_content({"thinking": "echo credential-xyz"}, api_key="credential-xyz") == "echo [REDACTED]"
    assert reasoning_content({"thinking": "Bearer key0123456789"}) == "[REDACTED]"


def test_loop_settlement_cached_reply_and_schema_migration(tmp_path, monkeypatch):
    with closing(ledger.open_db(tmp_path)) as db:
        db.execute("ALTER TABLE req DROP COLUMN reasoning_content")
    with closing(ledger.open_db(tmp_path, True)) as db:
        assert "reasoning_content" not in {x[1] for x in db.execute("PRAGMA table_info(req)")}
        assert ledger.status(db)["states"] == {}
    monkeypatch.setattr(ledger, "safe_account", lambda: SimpleNamespace(api_key="unit-test-key"))
    monkeypatch.setattr(ledger, "balance", lambda account: Decimal("100"))
    replies = [completion(reasoning_content=TEXT), completion()]
    replies[0]["choices"][0].update(finish_reason="length")
    replies[0]["choices"][0]["message"]["content"] = ""
    posted = []

    def send(*args, **kwargs):
        posted.append(json.loads(kwargs["content"]))
        return httpx.Response(200, json=replies[len(posted)-1])

    monkeypatch.setattr(ledger.httpx, "Client", lambda **kw: SimpleNamespace(post=send))
    with closing(ledger.open_db(tmp_path)) as db:
        m = ledger.Meter(tmp_path, db, {"fixture": 1})
        m.delay = 0
        for repeat in range(2):
            assert m.ask("VD05", 2, 0, MESSAGES) == ""
            assert m.ask("VD05", 2, 1, MESSAGES) == ANSWER
        assert len(posted) == 2
        assert not any("reasoning_content" in str(p) for p in posted)
        rows = db.execute("SELECT turn,trial,answer,reason,reasoning_content FROM req ORDER BY id")
        assert list(map(tuple, rows)) == [(2, 0, "", 7, TEXT), (2, 1, ANSWER, 7, None)]
        status = ledger.status(db)
        assert status["usd"] == "0.002"
        assert status["reasoning_saved"] == status["reasoning_tokens_only"] == 1
        assert TEXT not in str(ledger.status(db))
    with closing(ledger.open_db(tmp_path, True)) as db:
        assert ledger.offline(db)("VD05", 2, 1, MESSAGES) == ANSWER
        assert ledger.offline(db)("VD05", 2, 0, MESSAGES) == ""
        with pytest.raises(sqlite3.OperationalError):
            db.execute("UPDATE req SET answer='altered'")


def test_rejections_have_no_reasoning():
    refusal = httpx.Response(429, json={"error": {"message": TEXT}, **completion(reasoning_content=TEXT)})
    result = gateway.decode(refusal, None)
    assert result["state"] == "limit" and result["reasoning_content"] is None


def mock_client(body):
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=body)))
    return openai.AsyncOpenAI(api_key="offline-key", base_url="https://mock.invalid/v1",
                              max_retries=0, http_client=client)


def test_official_and_request_runner_keep_diagnostics_out_of_parsed_data(tmp_path):
    api = official.Gateway.__new__(official.Gateway)
    api.client = mock_client(completion(reasoning=TEXT))
    api.loop = asyncio.Runner()
    prompt = Prompt("rhs", "rules", {"turn": 1})
    try:
        reply = api(prompt)
    finally:
        api.close()
    assert reply.reasoning_content == TEXT and reply.text == ANSWER
    assert reply.usage["reasoning_tokens"] == 7
    with Journal(tmp_path, create=True) as db:
        n = db.reserve("job", "turn/1", 1, 1, prompt, "stamp", ".03")
        db.settle(n, reply, "ok", 0, None, Decimal(reply.estimate["USD"]), {"parsed": 1})
        row = next(db.export())
        assert row["reasoning_content"] == TEXT
        assert row["reply"] == ANSWER and row["parsed"] == {"parsed": 1}
        assert row["prompt"] == prompt.messages()
        assert db.billing()["reasoning_saved"] == 1 and db.billing()["reasoning_tokens_only"] == 0

    async def submit():
        client = request_runner.Gateway.__new__(request_runner.Gateway)
        client.client = mock_client(completion(thinking=TEXT))
        try:
            return await client(dict(model="m", messages=MESSAGES))
        finally:
            await client.close()

    other = asyncio.run(submit())
    journal = request_runner.Ledger(tmp_path, limit=1, reserve=.1, attempts=2)
    pending = journal.begin("job", {}, "evaluated", ["owner"])
    journal.settle(pending, other, None, "invalid")
    actual = json.loads((tmp_path / "job/001.json").read_bytes())
    assert actual["kind"] == "parse_error" and actual["result"] is None
    assert actual["reasoning_content"] == TEXT and actual["content"] == ANSWER


def test_general_journal_captures_on_disk_only(tmp_path):
    seen = []
    journal = UsageJournal(tmp_path, {})
    journal.observer = lambda *args, **kwargs: seen.append(kwargs)

    async def submit():
        async with mock_client(completion(reasoning_content=TEXT)) as client:
            with journal.scope(record_key="case", attempt=1, evaluated_model="m"), decision_scope(3, 5):
                return await raw_chat(client, {"model": "m", "messages": MESSAGES}, max_retries=0)

    raw = asyncio.run(submit())
    assert raw["dumped"]["choices"][0]["message"]["content"] == ANSWER
    row, = read_jsonl(journal.path)
    assert (row["turn_idx"], row["round_no"], row["reasoning_content"]) == (3, 5, TEXT)
    assert row["usage"]["reasoning_tokens"] == 7
    assert all("reasoning_content" not in item.get("row", {}) for item in seen)
    report = usage_report(tmp_path)
    assert "reasoning_content" not in json.dumps(report)
    assert report["reasoning_saved"] == 1 and report["reasoning_tokens_only"] == 0


def test_structured_stream_preserves_separators_and_redacts_across_fragments():
    from socialrsi.runtime.streaming import Collector

    collector = Collector("sample")
    for part in ("one", " ", "two", "\n", "secret-", "value"):
        collector.feed(dict(id="a", choices=[dict(index=0, delta={"thinking": [{"text": part}]})]))
    collector.feed(dict(id="a", choices=[dict(index=0, delta={}, finish_reason="stop")]))
    assert response_reasoning(collector.finish(), api_key="secret-value") == "one two\n[REDACTED]"


@pytest.mark.parametrize("version", [8, 9])
def test_legacy_http_receipts_are_local(monkeypatch, version):
    import requests

    from socialrsi.runtime.legacy_agentworld import Phase8LLMClient
    from socialrsi.runtime.legacy_http import Phase9LLMClient

    def post(self, url, *, json, timeout):
        assert json["messages"] == MESSAGES
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None,
                               json=lambda: completion(reasoning_content=TEXT + "dummy-token"))

    monkeypatch.setattr(requests.Session, "post", post)
    creds = SimpleNamespace(api_key="dummy-token", base_url="https://mock.invalid")
    if version == 8:
        client = Phase8LLMClient(model="model", creds=creds)
        result = client.chat_tools(messages=MESSAGES, tools=[])
    else:
        client = Phase9LLMClient(model="model", creds=creds)
        result = client.chat_completion(messages=MESSAGES)
    assert result["choices"][0]["message"]["content"] == ANSWER
    assert client.call_logs[0]["reasoning_content"] == TEXT + "[REDACTED]"
    assert client.usage_summary()["reasoning_tokens"] == 7
    assert "reasoning_content" not in client.usage_summary()


def test_old_study_schema_remains_readable_until_a_new_reservation(tmp_path):
    prompt = Prompt("rhs", "rules", {"turn": 1})
    with Journal(tmp_path, create=True) as db:
        n = db.reserve("job", "one", 1, 1, prompt, "one", ".03")
        reply = official.Reply(text=ANSWER, usage={"reasoning_tokens": 7})
        db.settle(n, reply, "ok", 0, Decimal(".01"), Decimal(".01"), {"valid": True})
        with db.db:
            db.db.execute("ALTER TABLE attempts DROP COLUMN reasoning_content")
    with Journal(tmp_path) as db:
        assert db.billing()["reasoning_tokens_only"] == 1
        assert next(db.export())["reasoning_content"] is None
        assert "reasoning_content" not in {r[1] for r in db.db.execute("PRAGMA table_info(attempts)")}
    with Journal(tmp_path, create=True) as db:
        n = db.reserve("job", "two", 1, 2, prompt, "two", ".03")
        reply = official.Reply(text="", finish="length", reasoning_content=TEXT)
        db.settle(n, reply, "invalid", 0, Decimal(".01"), Decimal(".01"), None)
        assert [r["reasoning_content"] for r in db.export()] == [None, TEXT]
        assert db.billing()["reasoning_tokens_only"] == db.billing()["reasoning_saved"] == 1
        assert db.billing()["booked_usd"] == "0.02"
