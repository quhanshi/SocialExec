"""No-network coverage of actual OpenAI SDK sync and async streaming paths."""
import asyncio
import json
from types import SimpleNamespace
import time

import httpx
import openai
import pytest

from socialrsi.runtime.accounting import UsageJournal
from socialrsi.runtime.ci_gateway import StreamingClient, _CAPTURE, _on_request, _on_response
from socialrsi.runtime.transport import raw_chat
from socialrsi.runtime.streaming import StreamInterruptedError
from socialrsi.runtime.monitor import RuntimeMonitor, parse_record_key


def event(delta=None, finish=None, usage=None):
    return {"id":"chatcmpl-test","created":1,"object":"chat.completion.chunk","model":"m",
            "choices":[] if delta is None else [{"index":0,"delta":delta,"finish_reason":finish}],
            **({"usage":usage} if usage is not None else {})}


def sse(*, complete=True, usage=True):
    rows=[
        event({"role":"assistant","reasoning_content":"think "}),
        event({"reasoning_content":"more","tool_calls":[{"index":0,"id":"call_1","type":"function",
            "function":{"name":"echo","arguments":"{\"value\":"}}]}),
        event({"tool_calls":[{"index":0,"function":{"arguments":"\"ok\"}"}}]})
    ]
    if complete:
        rows.append(event({},finish="tool_calls"))
    if complete and usage:
        rows.append(event(usage={"prompt_tokens":100,"completion_tokens":25,"total_tokens":125,
                                 "completion_tokens_details":{"reasoning_tokens":12},"cost":0.0012}))
    return "".join("data: "+json.dumps(row)+"\n\n" for row in rows)+"data: [DONE]\n\n"


def handler(payload):
    def request(req):
        body=json.loads(req.content)
        assert body["stream"] is True
        assert body["stream_options"]["include_usage"] is True
        return httpx.Response(200,headers={"content-type":"text/event-stream"},text=payload)
    return request


def test_sync_actual_sdk_stream_accounted_once(tmp_path):
    journal=UsageJournal(tmp_path,{},streaming=True)
    client=openai.OpenAI(api_key="test-key",base_url="https://mock.invalid/v1",max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(handler(sse())),
                                 event_hooks={"request":[_on_request],"response":[_on_response]}))
    try:
        with journal.scope(record_key="e",attempt=1,evaluated_model="m"):
            cap={"model":"m","alias":"m","role":"evaluated","rows":[],"started":time.perf_counter()}
            token=_CAPTURE.set(cap)
            try:
                reply=StreamingClient(client).create(model="m",messages=[{"role":"user","content":"echo"}])
            finally:
                _CAPTURE.reset(token)
        assert reply.choices[0].message.tool_calls[0].function.arguments=='{"value":"ok"}'
        assert reply.choices[0].message.reasoning_content=="think more"
        assert json.loads(journal.path.read_bytes())["reasoning_content"] == "think more"
        assert "reasoning_content" not in cap["rows"][0]
        assert journal.snapshot()["requests"]==1
        assert journal.snapshot()["provider_reported_usd"]==pytest.approx(.0012)
        assert journal.snapshot()["reasoning_tokens"]==12
    finally:
        client.close()


@pytest.mark.parametrize("complete,usage",[(True,True),(True,False),(False,False)])
def test_async_actual_sdk_stream_and_incomplete(tmp_path,complete,usage):
    journal=UsageJournal(tmp_path,{},streaming=True)
    async def run():
        async with openai.AsyncOpenAI(api_key="test-key",base_url="https://mock.invalid/v1",max_retries=0,
                    http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler(sse(complete=complete,usage=usage))))) as client:
            with journal.scope(record_key="e",attempt=1,evaluated_model="m"):
                return await raw_chat(client,{"model":"m","messages":[{"role":"user","content":"echo"}]},max_retries=2)
    reply=asyncio.run(run())
    assert journal.snapshot()["requests"]==1
    assert reply["ok"]==complete
    assert json.loads(journal.path.read_bytes())["reasoning_content"] == "think more"
    if not complete:
        assert reply["kind"]=="stream_interrupted"
        assert journal.snapshot()["successful_requests"]==0
    else:
        msg=reply["dumped"]["choices"][0]["message"]
        assert msg["reasoning_content"]=="think more"
        assert msg["tool_calls"][0]["function"]["arguments"]=='{"value":"ok"}'
        if usage:
            assert journal.snapshot()["provider_reported_usd"]==pytest.approx(.0012)
        else:
            assert journal.snapshot()["unpriced_successes"]==1


@pytest.mark.parametrize("opt_in, recover", [(False, False), (True, False), (True, True)])
def test_accepted_disconnect_retry_is_opt_in_and_bounded(tmp_path, monkeypatch, opt_in, recover):
    monkeypatch.setenv("SOCIALEXEC_RETRY_STREAM_DISCONNECT", "1" if opt_in else "0")
    journal = UsageJournal(tmp_path, {}, streaming=True)

    class Broken(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield ("data: " + json.dumps(event({"content": "partial"})) + "\n\n").encode()
            raise httpx.ReadError("connection interrupted")

    def respond(req):
        if recover and journal.snapshot()["requests"]:
            return handler(sse())(req)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Broken())

    async def run():
        async with openai.AsyncOpenAI(api_key="test-key", base_url="https://mock.invalid/v1",
                max_retries=0, http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond))) as client:
            with journal.scope(record_key="e", attempt=1, evaluated_model="m"):
                return await raw_chat(client, {"model": "m", "messages": []}, backoff_cap=0)

    reply = asyncio.run(run())
    assert journal.snapshot()["requests"] == 1 + int(opt_in)
    assert reply["ok"] == recover
    if recover:
        assert "partial" not in str(reply["dumped"])
    else:
        assert reply["kind"] == "stream_interrupted"


def test_monitor_uses_scenario_and_safe_pause():
    key="p17::exec::m::low::benchmark/scenarios/taking_over/scenario_a::manipulation::seed0"
    assert parse_record_key(key)==("exec","taking_over/scenario_a")
    mon=RuntimeMonitor("test",[SimpleNamespace(record_key=key,arm="exec",scenario="scenario_a")],enabled=False)
    mon.event(key,"request_start",role="judge",streaming=True)
    assert mon.active_status([key])[key]["phase"]=="WAIT_CHUNK"
    mon.event(key,"chunk")
    assert mon.active_status([key])[key]["phase"]=="STREAM"
    mon._interrupt()
    mon._interrupt()
    assert mon.interrupt_requested
