"""Fault injection for strict chat calls. No network access required."""
import pytest

from socialrsi.agents.registry import ToolBudgetExceededError, ToolRegistry
from socialrsi.agents.simulation_tools import make_self_review_tool
from socialrsi.agents.tool_loop import UnknownUsageError, run_private_chat_turn
from socialrsi.core.models import BudgetPolicy


def _run(model, registry=None, limit=None):
    return run_private_chat_turn(
        call_model=model, model="demo", system="s", messages=[], tools=[],
        allowed_tool_names=set(), dispatch_tool=lambda n, a: "", extra_registry=registry,
        budget_policy=BudgetPolicy(
            protocol_version="strict_tool_v2", max_model_calls_per_turn=3, max_subcalls_per_turn=1,
            max_tool_calls_per_turn=2, max_tokens_per_call=512, max_total_tokens_per_turn=limit,
        ),
    )


@pytest.mark.parametrize("fault", ["exception", "recursive"])
def test_failed_child_is_charged_before_next_tool_and_closing(fault):
    attempts = []

    def model(*args, tools, **kwargs):
        child = "/subcall/" in kwargs.get("tag", "")
        attempts.append((child, kwargs["max_tokens"]))
        if child and fault == "exception":
            raise RuntimeError("provider failed")
        out = {"text": "answer", "usage": {"input_tokens": 10, "output_tokens": 5}}
        if len(attempts) == 1 or child:
            out["tool_calls"] = [{"id": str(i), "name": "self_review", "input": {"candidate_message": "ok"}}
                                 for i in range(2)]
        return out

    result = _run(model, ToolRegistry((make_self_review_tool(),)), limit=5000)
    assert attempts == [(False, 512), (True, 512), (False, 512)]
    assert result.budget["model_calls"] == 3
    assert result.budget["subcalls"] == 1
    assert result.budget["private_steps"] == 2
    assert result.budget["budget_rejections"] == 1
    assert result.budget["total_tokens"] == (30 if fault == "exception" else 45)
    assert bool(result.budget["unverified_tokens_reserved"]) == (fault == "exception")
    assert [r["status"] for r in result.subcall_records] == ["RuntimeError"]


def test_strict_turn_rejects_tiny_allowance_and_clamps_larger_one():
    sent = []

    def model(*args, **kwargs):
        sent.append(kwargs["max_tokens"])
        return {"text": "answer", "usage": {"input_tokens": 10, "output_tokens": 5}}

    with pytest.raises(ToolBudgetExceededError):
        _run(model, limit=20)
    assert not sent
    assert _run(model, limit=100).budget["total_tokens"] == 15
    assert len(sent) == 1 and 0 < sent[0] < 100


@pytest.mark.parametrize("usage", [
    {}, {"input_tokens": None, "output_tokens": 5}, {"input_tokens": -1, "output_tokens": 5},
    {"input_tokens": 99, "output_tokens": 5}, {"input_tokens": 1, "output_tokens": 98},
])
def test_provider_must_report_usage_within_turn_limit(usage):
    with pytest.raises(UnknownUsageError):
        _run(lambda *a, **kw: {"text": "answer", "usage": usage}, limit=100)


def test_legacy_call_preserves_explicit_output_limit():
    def model(*args, **kwargs):
        assert kwargs["max_tokens"] == 123
        return {"text": "done"}

    run_private_chat_turn(
        call_model=model, model="demo", system="s", messages=[], tools=[],
        allowed_tool_names=set(), dispatch_tool=lambda n, a: "", call_kwargs={"max_tokens": 500},
        budget_policy=BudgetPolicy(max_tokens_per_call=123),
    )
