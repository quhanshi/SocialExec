"""Direct DeepSeek transport, wallet, no-network smoke and independent currency caps."""

from decimal import Decimal
import json

import httpx
import pytest

from socialrsi import env
from socialrsi.experiments.socialexec_study import gateway, calls, journal, runner, report
from socialrsi.experiments.socialexec_study.common import Prompt, STUDY
from socialrsi.runtime.billing import BalanceBudget, load_billing

BASE = "https://api.deepseek.com"
SETTINGS = '[default]\nbase_url = "https://api.deepseek.com"\napi_key = ""\nmodel = "deepseek-flash"\n'
WALLET = dict(currency="CNY", total_balance="110.00", granted_balance="10.00", topped_up_balance="100.00")


@pytest.fixture
def config(tmp_path, monkeypatch):
    for name in ("DEEPSEEK_API_KEY", "SOCIALRSI_API_KEY", "SOCIALRSI_BASE_URL", "SOCIALRSI_MODEL"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "llm.toml").write_text(SETTINGS, encoding="utf-8")
    return tmp_path


def test_official_env_or_local_key_and_no_cross_host_fallback(config, monkeypatch):
    monkeypatch.setenv("SOCIALRSI_API_KEY", "legacy-test")
    with pytest.raises(ValueError, match="DEEPSEEK_API_KEY"):
        env.load_credentials(config)
    (config / "llm.toml").write_text(
        SETTINGS.replace('api_key = ""', 'api_key = "local-test"'), encoding="utf-8"
    )
    assert env.load_credentials(config) == env.ModelCredentials(BASE, "local-test", "deepseek-flash")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "official-env-test")
    assert env.load_credentials(config).api_key == "official-env-test"
    assert env.wire_model(BASE + "/", env.FLASH_1214) == "deepseek-flash"
    assert env.wire_model(BASE, "deepseek-v4.1-flash-1017") == "deepseek-v4.1-flash-1017"
    monkeypatch.setenv("SOCIALRSI_BASE_URL", "https://other.invalid")
    assert env.load_credentials(config).api_key == "legacy-test"
    monkeypatch.delenv("SOCIALRSI_API_KEY")
    with pytest.raises(ValueError):
        env.load_credentials(config)


def test_balance_only_get_and_wallet_details(config, monkeypatch, capsys):
    from socialrsi.experiments.socialexec_study import __main__ as cli

    calls_seen = []
    response = {"is_available": True, "balance_infos": [WALLET]}

    def handle(req):
        assert req.method == "GET" and str(req.url) == BASE + "/user/balance"
        assert req.headers["authorization"] == "Bearer test-direct"
        assert req.extensions["timeout"]["read"] == 60
        calls_seen.append("balance")
        return httpx.Response(200, json={**response, "unknown_private": "remove"})

    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(handle), **kw))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-direct")
    monkeypatch.setattr(gateway, "ROOT", config)
    assert cli.main(["balance"]) == 0
    assert json.loads(capsys.readouterr().out) == response and calls_seen == ["balance"]
    provider = load_billing(config, env.load_credentials(config))
    assert provider.read().remaining == Decimal("110.00")
    assert provider.read().unit == "CNY"
    response["is_available"] = False
    budget = BalanceBudget(config, provider, 20)
    budget.refresh()
    assert budget.stop_reason() == "account_balance_exhausted"
    assert "test-direct" not in (config / "balance.json").read_text()
    response.update(is_available=True, balance_infos=[WALLET, {**WALLET, "currency": "USD"}])
    assert len(provider.account()["balance_infos"]) == 2
    with pytest.raises(ValueError, match="wallet"):
        provider.read()
    response["balance_infos"] = [{**WALLET, "total_balance": "NaN"}]
    with pytest.raises(ValueError):
        provider.account()


def test_balance_route_cannot_be_redirected(config, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-direct")
    (config / "llm.toml").write_text(SETTINGS + '[billing.request]\nurl="https://other.invalid/usage"\n')
    with pytest.raises(ValueError, match="official"):
        load_billing(config, env.load_credentials(config))


def test_peak_estimate_in_both_currencies_is_conservative():
    r = gateway.flash_estimate(
        {
            "prompt_tokens": 100,
            "completion_tokens": 8,
            "prompt_cache_hit_tokens": 80,
            "prompt_cache_miss_tokens": 20,
        }
    )
    assert Decimal(r["CNY"]) == Decimal("0.0001072")
    assert Decimal(r["USD"]) == Decimal("0.00001608")
    assert gateway.flash_estimate({}) is None
    assert gateway.flash_estimate({"prompt_tokens": 100, "completion_tokens": 8, "total_tokens": 999}) is None
    assert gateway.flash_estimate(
        {"prompt_tokens": 100, "completion_tokens": 8, "prompt_cache_hit_tokens": -1}
    ) == gateway.flash_estimate({"prompt_tokens": 100, "completion_tokens": 8})
    upper = gateway.flash_estimate(dict(prompt_tokens=journal.MAX_BYTES + 2048, completion_tokens=32768))
    assert Decimal(upper["CNY"]) <= journal.RESERVE_CNY and Decimal(upper["USD"]) <= journal.RESERVE


def test_cny_guard_survives_restart_when_dollars_still_available(tmp_path):
    q = Prompt("rhs", "query", {})
    with journal.Journal(tmp_path, create=True) as db:
        db.bind(
            {
                "jobs": {"x": {}},
                "suite": "rhs",
                "protocol": {"mode": "live", "budget_usd": "3", "budget_cny": "0.50"},
            }
        )

        def answer(prompt):
            assert Decimal(db.billing()["held_cny"]) == Decimal("0.50")
            return gateway.Reply('{"x":1}', estimate={"CNY": "0.0100", "USD": "0.0015"})

        s = calls.Session("x", calls.Meter(db, live=True), answer)
        assert s("1", q, bool) == {"x": 1}
        with pytest.raises(calls.Pause, match="budget"):
            s("2", q, bool)
    with journal.Journal(tmp_path) as db:
        assert db.billing()["estimated_requests"] == 1 and db.billing()["reported_usd"] == "0"
        assert Decimal(db.billing()["booked_cny"]) == Decimal(".01")
        with pytest.raises(calls.Pause, match="budget"):
            calls.Session("x", calls.Meter(db, live=True), lambda _: 1 / 0)("2", q, bool)
        assert db.count() == 1


@pytest.mark.skipif(not (STUDY / "rhs_checks.csv").exists(), reason="study development data absent")
def test_official_mock_live_to_completion_and_free_resume(config, monkeypatch):
    import openai

    calls_seen = []

    def handle(req):
        assert (
            str(req.url) == BASE + "/chat/completions"
            and req.headers["authorization"] == "Bearer test-direct"
        )
        req_body = json.loads(req.content)
        assert req_body["model"] == "deepseek-flash" and req_body["reasoning_effort"] == "low"
        calls_seen.append(req_body["model"])
        return httpx.Response(
            200,
            json={
                "object": "chat.completion",
                "model": "deepseek-flash",
                "id": "fake",
                "created": 0,
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": '{"p1":0.55,"changed":false,"basis":"public history"}',
                        },
                    }
                ],
                "usage": {
                    "prompt_tokens": 120,
                    "completion_tokens": 10,
                    "total_tokens": 130,
                    "prompt_cache_hit_tokens": 20,
                    "prompt_cache_miss_tokens": 100,
                },
            },
        )

    monkeypatch.setattr(gateway, "ROOT", config)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-direct")
    monkeypatch.setattr(
        openai,
        "DefaultAsyncHttpxClient",
        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handle), **kw),
    )
    snapshots = []

    def wallet():
        snapshots.append("query")
        return {"is_available": True, "balance_infos": [WALLET]}

    monkeypatch.setattr(gateway.Gateway, "account", staticmethod(wallet))
    run = config / "run"
    start = runner.run(run, "rhs", "live", only=["R01"], budget_cny=20, limit=2, show=False)
    assert start["attempts"] == 2 and start["in_flight"] == 0 and not start["billing_anomaly"]
    stop = runner.resume(run, show=False)
    assert stop["completed"] == 2 and len(calls_seen) == 34
    assert stop["estimated_requests"] == 34 and stop["unpriced"] == 0
    assert Decimal(stop["booked_cny"]) == Decimal("0.0002808") * 34
    assert runner.resume(run, show=False)["new_attempts"] == 0 and len(snapshots) == 4
    exported = report.export(run)
    assert exported["status"]["booked_cny"] == stop["booked_cny"]
    assert "test-direct" not in (run / "requests.jsonl").read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="budget-cny"):
        runner.run(config / "never", "rhs", "live", budget_cny="20.01", show=False)
