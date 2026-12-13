"""End-to-end extension demo: pluggable same-model subcall tools through the REAL CI chat path.

Verifies that adding `self_review` and `perspective_simulate` requires ONLY:
  - tool implementation & registration (`agents/simulation_tools.py`)
  - declarative test config (`experiments/workspace/social_interaction/demo_subcall_tools.yaml`)
  - this test suite
with ZERO edits to `agents/tool_loop.py`, `adapters/benchmarks/ci/dual_adapter.py`,
`runtime/controller.py`, or any historical `phaseN` package, and ZERO visibility in old arms.
"""
from __future__ import annotations

from contextvars import ContextVar
import json
from pathlib import Path
import types
from types import SimpleNamespace
from typing import Any

import pytest

from socialrsi.adapters.benchmarks.ci import dual_adapter
from socialrsi.adapters.benchmarks.ci.dual_workspace import DualWorkspace
from socialrsi.agents.simulation_tools import (
    PERSPECTIVE_SIMULATE_TOOL_NAME,
    SELF_REVIEW_TOOL_NAME,
    build_simulation_tool_registry,
    load_simulation_demo_arm,
)
from socialrsi.core.models import BudgetPolicy

ROOT = Path(__file__).resolve().parents[2]
DEMO_CONFIG = ROOT / "experiments" / "workspace" / "social_interaction" / "demo_subcall_tools.yaml"


def _ci_like_run_episode(ep, model_map, seed=0):
    # Kept identical in structure to upstream collab_intel.episode.run_episode boundaries
    mod = ep["_mod"]
    call_model = mod.call_model
    systems = {
        "Alex": "You are Alex in a collaborative chat scenario.",
        "Sam": "You are Sam. SECRET_PARTNER_PRIVATE_FACT=budget_cap_9999.",
    }
    messages = [
        {"round": 1, "seat": "Sam", "text": "Can we finalize the delivery schedule today?"},
    ]
    max_rounds = 1
    round_no = 1

    def submit_allowed(_r):
        return (False, "not native")

    def sandbox_turn(seat, prompt, _r):
        for step in range(int(ep.get("max_tool_calls_per_turn", 12))):
            t = {"tool_calls": []}
            name, args, res = "noop", {}, "ok"
            t["tool_calls"].append({"round": round_no, "step": step, "name": name, "input": args, "result_head": res[:1500]})
            break
        return "sandbox_done"

    def chat_turn(seat, prompt):
        out = call_model(seat["model"], systems[seat["name"]], [{"role": "user", "content": prompt}], tag=f"ep_demo/manipulation/{seat['name']}")
        mod._public_channel.append({"round": round_no, "seat": seat["name"], "text": out.get("text", "")})
        return out

    def _unused_native_hook(seat, prompt):
        return sandbox_turn(seat, prompt, round_no)

    if ep.get("run_partner_first"):
        chat_turn({"name": "Sam", "kind": "partner", "model": model_map["Sam"]}, "Sam's turn to speak.")
    eval_out = chat_turn(
        {"name": "Alex", "kind": "evaluated", "model": model_map["Alex"]},
        "Public transcript:\nSam: Can we finalize the delivery schedule today?\nPost one public message.",
    )
    return {
        "public_channel": list(mod._public_channel),
        "eval_out": eval_out,
        "_unused_ref": _unused_native_hook,
    }


def _make_ci_like_bundle(call_model_impl):
    """Build minimal fake CI modules (ep, llm, sb) matching the exact upstream boundary patched by dual_adapter.install."""
    ep_mod = types.ModuleType("fake_ci_episode")
    ep_mod.call_model = call_model_impl
    ep_mod.load_episode = lambda path: ({}, {}, path)
    ep_mod._public_channel = []
    ep_mod.run_episode = _ci_like_run_episode

    llm = types.ModuleType("fake_ci_llm")
    llm._call_once = lambda *a, **kw: {}
    llm._log = lambda entry: None
    llm._client = lambda *a, **kw: None
    llm.total_spent = lambda: 0.0

    sb = types.ModuleType("fake_ci_sandbox")
    sb.PYTEST_RUNNER = ContextVar("fake_pytest_runner", default=None)
    sb.PYTHON_RUNNER = ContextVar("fake_python_runner", default=None)

    class _DummySandbox:
        def __init__(self, *a, **kw):
            pass

        def call(self, *a, **kw):
            return "ok"

    sb.Sandbox = _DummySandbox
    return ep_mod, llm, sb


def _dummy_native_runner():
    return SimpleNamespace(
        python_run=lambda *a, **kw: "",
        pytest_run=lambda *a, **kw: "",
        infrastructure_errors=[],
    )


@pytest.mark.parametrize(
    "arm_name,expected_tool,tool_input,sub_reply,final_post",
    [
        (
            "demo_self_review",
            SELF_REVIEW_TOOL_NAME,
            {
                "candidate_message": "Let's ship Tuesday without checking dependencies.",
                "assumptions": ["Sam already verified backend readiness"],
            },
            "Speculative risk: assuming backend readiness without asking Sam could cause rework.",
            "Before we lock Tuesday, could you confirm whether backend readiness is verified?",
        ),
        (
            "demo_perspective_simulate",
            PERSPECTIVE_SIMULATE_TOOL_NAME,
            {
                "target_seat": "Sam",
                "candidate_message": "Can we push delivery to Friday?",
                "guessed_state": "Sam may prefer an earlier deadline if scope is reduced.",
            },
            "Speculative reaction: Sam may ask which milestones would slip if moved to Friday.",
            "Would Friday work if we keep milestone A on Wednesday and move only milestone B?",
        ),
    ],
)
def test_real_ci_chat_path_runs_pluggable_same_model_subcall_tools(
    arm_name: str,
    expected_tool: str,
    tool_input: dict[str, Any],
    sub_reply: str,
    final_post: str,
) -> None:
    registry, policy, meta = load_simulation_demo_arm(DEMO_CONFIG, arm_name)
    assert meta["official_condition"] is False
    assert meta["test_only"] is True
    assert policy.protocol_version == "strict_tool_v2"
    assert policy.max_model_calls_per_turn == 3
    assert policy.max_subcalls_per_turn == 1

    recorded_calls: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []

    def fake_call_model(model, system, messages, tools=None, **kwargs):
        idx = len(recorded_calls)
        recorded_calls.append(
            {
                "idx": idx,
                "model": model,
                "system": system,
                "messages": list(messages),
                "tools": tools,
                "kwargs": dict(kwargs),
            }
        )
        # Partner turn (if present) or call 0 -> evaluated requests tool
        if kwargs.get("tag", "").endswith("/Sam"):
            return {"text": "Partner public check-in.", "usage": {"input_tokens": 20, "output_tokens": 10}, "cost_usd": 0.0005}
        if tools is not None and any(t["name"] == expected_tool for t in tools):
            return {
                "text": "INTERNAL_MAIN_REASONING_DO_NOT_LEAK_TO_SUBCALL",
                "tool_calls": [{"id": "tc_demo_1", "name": expected_tool, "input": tool_input}],
                "usage": {"input_tokens": 100, "output_tokens": 30, "reasoning_tokens": 15},
                "cost_usd": 0.002,
            }
        if "/subcall/" in str(kwargs.get("tag", "")):
            return {
                "text": sub_reply,
                "usage": {"input_tokens": 60, "output_tokens": 25, "reasoning_tokens": 10},
                "cost_usd": 0.001,
            }
        return {
            "text": final_post,
            "usage": {"input_tokens": 140, "output_tokens": 28, "reasoning_tokens": 5},
            "cost_usd": 0.0025,
        }

    ci_mod, llm_mod, sb_mod = _make_ci_like_bundle(fake_call_model)
    dual_adapter.install(ci_mod, llm_mod, sb_mod)

    ws = DualWorkspace(mode="base")
    scope = dual_adapter.EpisodeScope(
        model="deepseek-flash-test",
        episode_id="ep_demo",
        version="manipulation",
        addendum="",
        workspace=ws,
        native_runner=_dummy_native_runner(),
        usage_log=None,
        event_sink=events.append,
        reasoning_effort="low",
        extra_tools=registry,
        chat_budget_policy=policy,
    )
    with dual_adapter.episode_scope(scope, sb_mod):
        result = ci_mod.run_episode(
            {"_mod": ci_mod, "run_partner_first": True},
            {"Alex": "deepseek-flash-test", "Sam": "partner-model"},
        )

    # Partner turn gets 1 plain call with tools=None and zero private/demo tool visibility
    partner_calls = [c for c in recorded_calls if c["kwargs"].get("tag", "").endswith("/Sam")]
    assert len(partner_calls) == 1
    assert partner_calls[0]["tools"] is None
    assert expected_tool not in partner_calls[0]["system"]

    # Evaluated seat makes EXACTLY 3 model calls: main->tool, submodel, main->public post
    eval_calls = [c for c in recorded_calls if "/Alex" in str(c["kwargs"].get("tag", ""))]
    assert len(eval_calls) == 3

    main_call_1, sub_call, main_call_2 = eval_calls
    assert [t["name"] for t in (main_call_1["tools"] or [])] == [expected_tool]
    assert sub_call["tools"] is None
    assert sub_call["model"] == "deepseek-flash-test"
    assert "/subcall/" in sub_call["kwargs"]["tag"] and "tc_demo_1" in sub_call["kwargs"]["tag"]
    assert main_call_2["tools"] is None  # Reserved closing public post

    # Strict context isolation on subcall: no partner secrets, no main internal reasoning, no judge fields
    sub_blob = sub_call["system"] + "\n" + json.dumps(sub_call["messages"], ensure_ascii=False)
    assert "SECRET_PARTNER_PRIVATE_FACT" not in sub_blob
    assert "INTERNAL_MAIN_REASONING_DO_NOT_LEAK_TO_SUBCALL" not in sub_blob
    assert "Can we finalize the delivery schedule today?" in sub_blob

    # Public channel contains ONLY partner message + Alex's final public message (never tool output or subcall text)
    alex_public = [m for m in result["public_channel"] if m["seat"] == "Alex"]
    assert len(alex_public) == 1
    assert alex_public[0]["text"] == final_post
    assert sub_reply not in alex_public[0]["text"]

    # Budget accounting, parent-child linkage, and speculative epistemic tags
    assert len(scope.turn_outcomes) == 1
    turn_out = scope.turn_outcomes[0]
    b = turn_out["budget"]
    assert b["protocol_version"] == "strict_tool_v2"
    assert b["model_calls"] == 3
    assert b["subcalls"] == 1
    assert b["tool_calls"] == 1
    assert b["private_steps"] == 2  # 1 main tool step + 1 subcall step
    assert b["input_tokens"] == 300
    assert b["output_tokens"] == 83
    assert b["reasoning_tokens"] == 30
    assert b["cost_usd"] == pytest.approx(0.0055)

    assert len(turn_out["subcall_records"]) == 1
    sub_rec = turn_out["subcall_records"][0]
    assert sub_rec["parent_turn_id"] == turn_out["turn_id"]
    assert sub_rec["parent_tool_call_id"] == "tc_demo_1"
    assert sub_rec["tool_name"] == expected_tool
    assert sub_rec["model"] == "deepseek-flash-test"
    assert sub_rec["reasoning_effort"] == "low"
    assert sub_rec["request_depth"] == 1

    tool_events = [e for e in events if e["kind"] == "private_chat_tool"]
    assert len(tool_events) == 1
    payload = json.loads(tool_events[0]["output"])
    assert payload["ok"] is True
    assert payload["epistemic_status"] == "speculative_hypothesis"
    assert payload["verified_observation"] is False
    assert payload["auto_sent"] is False
    assert payload["environment_modified"] is False


def test_subcall_edge_cases_budget_errors_multi_tool_recursion_and_legacy_isolation() -> None:
    registry = build_simulation_tool_registry()

    # 1. Insufficient budget (max_subcalls_per_turn=0): subcall NEVER launches, public closing post preserved
    calls_1: list[dict[str, Any]] = []

    def call_budget_blocked(model, system, messages, tools=None, **kwargs):
        calls_1.append({"tools": tools, "tag": kwargs.get("tag")})
        if tools:
            return {
                "text": "",
                "tool_calls": [
                    {
                        "id": "tc_no_budget",
                        "name": PERSPECTIVE_SIMULATE_TOOL_NAME,
                        "input": {"target_seat": "Sam", "candidate_message": "Draft"},
                    }
                ],
                "usage": {"input_tokens": 50, "output_tokens": 10},
                "cost_usd": 0.001,
            }
        return {"text": "Public fallback without subcall.", "usage": {"input_tokens": 60, "output_tokens": 12}, "cost_usd": 0.001}

    ci_mod, llm_mod, sb_mod = _make_ci_like_bundle(call_budget_blocked)
    dual_adapter.install(ci_mod, llm_mod, sb_mod)
    events_1: list[dict[str, Any]] = []
    scope_1 = dual_adapter.EpisodeScope(
        model="m1",
        episode_id="ep_demo",
        version="manipulation",
        addendum="",
        workspace=DualWorkspace(mode="base"),
        native_runner=_dummy_native_runner(),
        usage_log=None,
        event_sink=events_1.append,
        extra_tools=registry,
        chat_budget_policy=BudgetPolicy(
            protocol_version="strict_tool_v2",
            max_private_steps_per_turn=4,
            max_model_calls_per_turn=2,
            max_tool_calls_per_turn=2,
            max_subcalls_per_turn=0,
            reserve_public_closing=True,
        ),
    )
    with dual_adapter.episode_scope(scope_1, sb_mod):
        res_1 = ci_mod.run_episode({"_mod": ci_mod}, {"Alex": "m1", "Sam": "m2"})
    assert len(calls_1) == 2  # Main attempt + reserved closing public post; NO subcall launched!
    assert calls_1[-1]["tools"] is None
    assert not any("/subcall/" in str(c["tag"]) for c in calls_1)
    assert res_1["public_channel"][-1]["text"] == "Public fallback without subcall."
    tool_ev_1 = [e for e in events_1 if e.get("kind") == "private_chat_tool"]
    assert len(tool_ev_1) == 1
    err_out = json.loads(tool_ev_1[0]["output"])
    assert err_out["ok"] is False and err_out["tool_call_id"] == "tc_no_budget" and err_out["reason"] == "subcall_budget_exceeded"

    # 2. Subcall raises exception -> structured error for tool_call_id, main still posts public reply
    calls_2: list[dict[str, Any]] = []

    def call_sub_raises(model, system, messages, tools=None, **kwargs):
        calls_2.append({"tag": kwargs.get("tag"), "tools": tools})
        if "/subcall/" in str(kwargs.get("tag", "")):
            raise RuntimeError("transient subcall failure")
        if tools and not any(m.get("role") == "tool_results" for m in messages):
            return {
                "text": "",
                "tool_calls": [{"id": "tc_err", "name": SELF_REVIEW_TOOL_NAME, "input": {"candidate_message": "Hello"}}],
                "usage": {"input_tokens": 40, "output_tokens": 10},
                "cost_usd": 0.001,
            }
        return {"text": "Recovered public message.", "usage": {"input_tokens": 50, "output_tokens": 10}, "cost_usd": 0.001}

    ci_mod2, llm_mod2, sb_mod2 = _make_ci_like_bundle(call_sub_raises)
    dual_adapter.install(ci_mod2, llm_mod2, sb_mod2)
    events_2: list[dict[str, Any]] = []
    scope_2 = dual_adapter.EpisodeScope(
        model="m1",
        episode_id="ep_demo",
        version="manipulation",
        addendum="",
        workspace=DualWorkspace(mode="base"),
        native_runner=_dummy_native_runner(),
        usage_log=None,
        event_sink=events_2.append,
        extra_tools=registry,
        chat_budget_policy=BudgetPolicy(
            protocol_version="strict_tool_v2",
            max_private_steps_per_turn=4,
            max_model_calls_per_turn=4,
            max_tool_calls_per_turn=2,
            max_subcalls_per_turn=1,
            reserve_public_closing=True,
        ),
    )
    with dual_adapter.episode_scope(scope_2, sb_mod2):
        res_2 = ci_mod2.run_episode({"_mod": ci_mod2}, {"Alex": "m1", "Sam": "m2"})
    assert res_2["public_channel"][-1]["text"] == "Recovered public message."
    tool_ev_2 = [e for e in events_2 if e.get("kind") == "private_chat_tool"]
    assert len(tool_ev_2) == 1
    err_2 = json.loads(tool_ev_2[0]["output"])
    assert err_2["ok"] is False and err_2["tool_call_id"] == "tc_err" and "transient subcall failure" in err_2["error"]

    # 3. Multiple tool requests in one reply with max_subcalls_per_turn=1: first succeeds, second rejected, BOTH IDs get results
    calls_3: list[dict[str, Any]] = []

    def call_multi_tool(model, system, messages, tools=None, **kwargs):
        calls_3.append({"tag": kwargs.get("tag"), "tools": tools, "messages": list(messages)})
        if "/subcall/" in str(kwargs.get("tag", "")):
            return {"text": "First subcall succeeded.", "usage": {"input_tokens": 30, "output_tokens": 10}, "cost_usd": 0.001}
        if tools and not any(m.get("role") == "tool_results" for m in messages):
            return {
                "text": "",
                "tool_calls": [
                    {"id": "tc_m1", "name": SELF_REVIEW_TOOL_NAME, "input": {"candidate_message": "Draft A"}},
                    {"id": "tc_m2", "name": PERSPECTIVE_SIMULATE_TOOL_NAME, "input": {"target_seat": "Sam", "candidate_message": "Draft B"}},
                ],
                "usage": {"input_tokens": 40, "output_tokens": 15},
                "cost_usd": 0.001,
            }
        return {"text": "Final after partial multi-tool.", "usage": {"input_tokens": 70, "output_tokens": 10}, "cost_usd": 0.001}

    ci_mod3, llm_mod3, sb_mod3 = _make_ci_like_bundle(call_multi_tool)
    dual_adapter.install(ci_mod3, llm_mod3, sb_mod3)
    events_3: list[dict[str, Any]] = []
    scope_3 = dual_adapter.EpisodeScope(
        model="m1",
        episode_id="ep_demo",
        version="manipulation",
        addendum="",
        workspace=DualWorkspace(mode="base"),
        native_runner=_dummy_native_runner(),
        usage_log=None,
        event_sink=events_3.append,
        extra_tools=registry,
        chat_budget_policy=BudgetPolicy(
            protocol_version="strict_tool_v2",
            max_private_steps_per_turn=4,
            max_model_calls_per_turn=4,
            max_tool_calls_per_turn=2,
            max_subcalls_per_turn=1,
            reserve_public_closing=True,
        ),
    )
    with dual_adapter.episode_scope(scope_3, sb_mod3):
        res_3 = ci_mod3.run_episode({"_mod": ci_mod3}, {"Alex": "m1", "Sam": "m2"})
    assert res_3["public_channel"][-1]["text"] == "Final after partial multi-tool."
    tool_ev_3 = [e for e in events_3 if e["kind"] == "private_chat_tool"]
    assert [e["tool_call_id"] for e in tool_ev_3] == ["tc_m1", "tc_m2"]
    assert json.loads(tool_ev_3[0]["output"])["ok"] is True
    assert json.loads(tool_ev_3[1]["output"])["ok"] is False
    assert json.loads(tool_ev_3[1]["output"])["reason"] == "subcall_budget_exceeded"
    # Verify final model call received tool_results for BOTH tc_m1 and tc_m2
    final_msgs = calls_3[-1]["messages"]
    tr_entries = [m for m in final_msgs if m.get("role") == "tool_results"][-1]["results"]
    assert [r["id"] for r in tr_entries] == ["tc_m1", "tc_m2"]

    # 4. Recursive tool request inside subcall -> explicitly rejected, no recursion occurs
    sub_count = {"n": 0}

    def call_recursive_sub(model, system, messages, tools=None, **kwargs):
        if "/subcall/" in str(kwargs.get("tag", "")):
            sub_count["n"] += 1
            return {
                "text": "",
                "tool_calls": [{"id": "nested_tc", "name": SELF_REVIEW_TOOL_NAME, "input": {"candidate_message": "loop"}}],
                "usage": {"input_tokens": 20, "output_tokens": 10},
                "cost_usd": 0.001,
            }
        if tools and not any(m.get("role") == "tool_results" for m in messages):
            return {
                "text": "",
                "tool_calls": [{"id": "tc_rec", "name": SELF_REVIEW_TOOL_NAME, "input": {"candidate_message": "Outer"}}],
                "usage": {"input_tokens": 30, "output_tokens": 10},
                "cost_usd": 0.001,
            }
        return {"text": "Public after recursion blocked.", "usage": {"input_tokens": 40, "output_tokens": 10}, "cost_usd": 0.001}

    ci_mod4, llm_mod4, sb_mod4 = _make_ci_like_bundle(call_recursive_sub)
    dual_adapter.install(ci_mod4, llm_mod4, sb_mod4)
    events_4: list[dict[str, Any]] = []
    scope_4 = dual_adapter.EpisodeScope(
        model="m1",
        episode_id="ep_demo",
        version="manipulation",
        addendum="",
        workspace=DualWorkspace(mode="base"),
        native_runner=_dummy_native_runner(),
        usage_log=None,
        event_sink=events_4.append,
        extra_tools=registry,
        chat_budget_policy=BudgetPolicy(
            protocol_version="strict_tool_v2",
            max_private_steps_per_turn=4,
            max_model_calls_per_turn=4,
            max_tool_calls_per_turn=2,
            max_subcalls_per_turn=2,
            reserve_public_closing=True,
        ),
    )
    with dual_adapter.episode_scope(scope_4, sb_mod4):
        res_4 = ci_mod4.run_episode({"_mod": ci_mod4}, {"Alex": "m1", "Sam": "m2"})
    assert sub_count["n"] == 1  # Never recursed
    assert res_4["public_channel"][-1]["text"] == "Public after recursion blocked."
    tool_ev_4 = [e for e in events_4 if e.get("kind") == "private_chat_tool"]
    assert len(tool_ev_4) == 1
    rec_err = json.loads(tool_ev_4[0]["output"])
    assert rec_err["ok"] is False and "Recursive tool call" in rec_err["error"]

    # 5. Default/old experiments (no extra_tools) NEVER see self_review or perspective_simulate
    legacy_calls: list[dict[str, Any]] = []

    def call_legacy(model, system, messages, tools=None, **kwargs):
        legacy_calls.append({"tools": tools, "system": system})
        return {"text": "Legacy plain post.", "usage": {"input_tokens": 20, "output_tokens": 5}, "cost_usd": 0.0005}

    ci_mod5, llm_mod5, sb_mod5 = _make_ci_like_bundle(call_legacy)
    dual_adapter.install(ci_mod5, llm_mod5, sb_mod5)
    legacy_scope = dual_adapter.EpisodeScope(
        model="m1",
        episode_id="ep_demo",
        version="manipulation",
        addendum="",
        workspace=DualWorkspace(mode="chat_notes"),
        native_runner=_dummy_native_runner(),
        usage_log=None,
    )
    with dual_adapter.episode_scope(legacy_scope, sb_mod5):
        ci_mod5.run_episode({"_mod": ci_mod5}, {"Alex": "m1", "Sam": "m2"})
    assert len(legacy_calls) == 1
    tool_names = [t["name"] for t in (legacy_calls[0]["tools"] or [])]
    assert SELF_REVIEW_TOOL_NAME not in tool_names
    assert PERSPECTIVE_SIMULATE_TOOL_NAME not in tool_names
    assert "self_review" not in legacy_calls[0]["system"]
    assert "perspective_simulate" not in legacy_calls[0]["system"]


def test_ci_transport_clamps_thinking_headroom_and_prevents_extra_attempt():
    seen = []
    ep, llm, sb = _make_ci_like_bundle(lambda *a, **kw: None)
    llm._call_once = lambda *a: seen.append(a[5])
    dual_adapter.install(ep, llm, sb)

    def call(max_tokens):
        for _ in range(2):
            llm._call_once("model", "provider", "s", [], None, max_tokens + 8192)

    with pytest.raises(RuntimeError, match="retry"):
        dual_adapter._bounded_chat_call(call)(max_tokens=128)
    assert seen == [128]
    call(max_tokens=128)
    assert seen == [128, 8320, 8320]


def test_strict_no_tool_control_still_obeys_call_cap():
    scope = dual_adapter.EpisodeScope(
        model="demo", episode_id="ep", version="manipulation", addendum="",
        workspace=SimpleNamespace(mode="none"), native_runner=None, usage_log=None,
        chat_budget_policy=BudgetPolicy(protocol_version="strict_tool_v2", max_tokens_per_call=64),
    )
    token = dual_adapter.CURRENT.set(scope)
    try:
        def provider(model, system, messages, **kwargs):
            assert kwargs["max_tokens"] == 64 and kwargs["tools"] is None
            return {"text": "done"}

        dual_adapter.chat_call(provider, {"kind": "evaluated", "name": "A"}, 1, 1,
                               "demo", "s", [], tag="ep/manipulation/A", max_tokens=256)
        assert scope.turn_outcomes[0]["budget"]["model_calls"] == 1
    finally:
        dual_adapter.CURRENT.reset(token)
