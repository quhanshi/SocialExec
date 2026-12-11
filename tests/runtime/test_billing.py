"""Offline tests of account extraction, durable limits and request admission."""
from decimal import Decimal
import json
from types import SimpleNamespace

import httpx
import pytest

from socialrsi.env import ModelCredentials
from socialrsi.runtime.billing import BalanceBudget, BalanceReading, BillingProvider, BudgetStop, load_billing
from socialrsi.runtime.accounting import UsageJournal, guard_paid_request, record_request
from socialrsi.runtime.controller import execute_batch


class FakeBalance:
    url="https://mock.invalid/v1/usage"
    timeout=1
    poll_seconds=60

    def __init__(self,value="100"):
        self.value=value
        self.unit="USD"
        self.failure=False

    def read(self):
        if self.failure:
            raise RuntimeError("unavailable")
        return BalanceReading(Decimal(self.value),self.unit)


def test_extractor_and_default_url(tmp_path,monkeypatch):
    creds=ModelCredentials("https://mock.invalid/v1","test-key","m")
    real_client=httpx.Client
    def handle(request):
        assert str(request.url)=="https://mock.invalid/v1/usage"
        assert request.headers["authorization"]=="Bearer test-key"
        return httpx.Response(200,json={"remaining":"8.75","quota":10,"unit":"USD","mode":"account"})
    monkeypatch.setattr(httpx,"Client",lambda **kw:real_client(transport=httpx.MockTransport(handle),**kw))
    provider=load_billing(tmp_path,creds)
    assert provider.read()==BalanceReading(Decimal("8.75"),"USD",Decimal("10"),"account")


def test_nested_extractor_and_bad_unit(monkeypatch):
    real_client=httpx.Client
    monkeypatch.setattr(httpx,"Client",lambda **kw:real_client(transport=httpx.MockTransport(
        lambda _:httpx.Response(200,json={"data":{"balance":5,"currency":"CNY"}})),**kw))
    provider=BillingProvider(url="https://mock.invalid/usage",api_key="test-key",
                extractor={"remaining":"data.balance","unit":"data.currency"})
    assert provider.read().remaining==Decimal(5)
    assert provider.read().unit=="CNY"
    with pytest.raises(ValueError):
        BillingProvider(url="https://mock.invalid/usage",api_key="test-key",
                        extractor={"remaining":"data.balance"}).read()


def test_durable_drawdown_and_recharge(tmp_path):
    provider=FakeBalance()
    budget=BalanceBudget(tmp_path,provider,"2")
    budget.refresh()
    provider.value="98"
    budget.refresh()
    assert budget.stop_reason()=="balance_budget_reached"
    with pytest.raises(BudgetStop):
        budget.require()
    provider.value="101"
    budget.refresh()
    assert budget.snapshot()["drawdown"]=="2"
    resumed=BalanceBudget(tmp_path,provider,"2")
    resumed.refresh()
    assert resumed.stop_reason()=="balance_budget_reached"
    raised_cap=BalanceBudget(tmp_path,provider,"3")
    raised_cap.refresh()
    assert raised_cap.stop_reason() is None


def test_balance_failure_blocks_requests(tmp_path):
    provider=FakeBalance()
    budget=BalanceBudget(tmp_path,provider,10)
    budget.refresh()
    journal=UsageJournal(tmp_path,{})
    journal.admission=budget.stop_reason
    with journal.scope(record_key="a",attempt=1,evaluated_model="m"):
        guard_paid_request()
        provider.failure=True
        budget.refresh()
        with pytest.raises(BudgetStop,match="balance_query_failed"):
            guard_paid_request()
    assert journal.snapshot()["requests"]==0


def test_initial_query_failure_never_runs_worker(tmp_path):
    provider=FakeBalance()
    provider.failure=True
    task=SimpleNamespace(record_key="a",model="m")
    def fail(*args):
        pytest.fail("No worker or prepare should run")
    result=execute_batch(tasks=[task],run_dir=tmp_path,
        frozen={"tasks":[{"record_key":"a"}]},prepare=fail,worker=fail,prices={},
        billing_provider=provider,max_balance_drop=1,show_progress=False)
    assert result["state"]=="paused"
    assert result["stop_reason"]=="balance_query_failed"
    assert result["pending"]==1


def test_token_stop_defers_active_episode_without_retries(tmp_path):
    task=SimpleNamespace(record_key="a",model="m")
    calls=[]
    def worker(task,scheduler):
        calls.append(task.record_key)
        guard_paid_request()
        record_request(model="m",role="evaluated",usage={"prompt_tokens":3,"completion_tokens":2})
        guard_paid_request()
        pytest.fail("Second call must not be admitted")
    result=execute_batch(tasks=[task],run_dir=tmp_path,
        frozen={"tasks":[{"record_key":"a"}]},prepare=lambda _:None,worker=worker,prices={},
        billing_provider=FakeBalance(),max_balance_drop=10,max_tokens=5,
        initial_concurrency=1,max_concurrency=1,show_progress=False)
    assert calls==["a"]
    assert result["state"]=="paused"
    assert result["stop_reason"]=="token_budget_reached"
    assert result["pending"]==1 and result["error_count"]==0


def test_missing_cost_does_not_stop_batch(tmp_path):
    tasks=[SimpleNamespace(record_key=str(i),model="m") for i in range(2)]
    def worker(task,scheduler):
        guard_paid_request()
        record_request(model="m",role="evaluated",usage={"prompt_tokens":3,"completion_tokens":2})
        return {"record_key":task.record_key,"error":None}
    result=execute_batch(tasks=tasks,run_dir=tmp_path,
        frozen={"tasks":[{"record_key":t.record_key} for t in tasks]},prepare=lambda _:None,
        worker=worker,prices={},billing_provider=FakeBalance(),max_balance_drop=10,
        initial_concurrency=1,max_concurrency=1,show_progress=False)
    assert result["state"]=="completed"
    assert result["usage"]["unpriced_successes"]==2


@pytest.mark.parametrize("quota",["unlimited","",None,"NaN",False,{},[]])
def test_optional_quota_does_not_block_valid_balance(monkeypatch,quota):
    real_client=httpx.Client
    monkeypatch.setattr(httpx,"Client",lambda **kw:real_client(transport=httpx.MockTransport(
        lambda _:httpx.Response(200,json={"remaining":"98.125","unit":"USD","quota":quota})),**kw))
    provider=BillingProvider(url="https://mock.invalid/v1/usage",api_key="test-key")
    assert provider.read()==BalanceReading(Decimal("98.125"),"USD",None,None)


@pytest.mark.parametrize("remaining",[None,"","unlimited","NaN",False,{},[]])
def test_invalid_remaining_still_fails_closed(monkeypatch,remaining):
    real_client=httpx.Client
    monkeypatch.setattr(httpx,"Client",lambda **kw:real_client(transport=httpx.MockTransport(
        lambda _:httpx.Response(200,json={"remaining":remaining,"unit":"USD","quota":"100"})),**kw))
    provider=BillingProvider(url="https://mock.invalid/v1/usage",api_key="test-key")
    with pytest.raises(ValueError,match="Invalid remaining balance at JSON field 'remaining'"):
        provider.read()
