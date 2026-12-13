"""Tests proving shared loop, workspace store, budget policy, interactive adapter, and resource resolver are live."""
from __future__ import annotations

import json
from pathlib import Path
import pytest

from socialrsi.adapters.benchmarks.base import InteractiveBenchmarkAdapter
from socialrsi.adapters.benchmarks.ci.adapter import CIBenchmarkAdapter
from socialrsi.adapters.benchmarks.ci.dual_adapter import CURRENT, EpisodeScope, chat_call
from socialrsi.adapters.benchmarks.ci.dual_workspace import CHAT_STEPS, DualWorkspace
from socialrsi.agents.tool_loop import run_private_chat_turn
from socialrsi.core.models import BudgetPolicy
from socialrsi.experiments import resources as res_mod
from socialrsi.experiments import social_interaction as si
from socialrsi.workspace.store import EpisodeWorkspaceStore

ROOT = Path(__file__).resolve().parents[2]


def test_ci_chat_call_actually_routes_through_shared_tool_loop(monkeypatch) -> None:
    import socialrsi.adapters.benchmarks.ci.dual_adapter as da

    spy_calls: list[dict] = []
    orig = run_private_chat_turn

    def tracked_runner(**kwargs):
        spy_calls.append({"model": kwargs["model"], "round_no": kwargs["round_no"], "tool_count": len(kwargs["tools"])})
        return orig(**kwargs)

    monkeypatch.setattr(da, "run_private_chat_turn", tracked_runner)

    ws = DualWorkspace("chat_notes", image="unused")
    scope = EpisodeScope("m", "ep1", "manipulation", "", ws, None, None)
    tok = CURRENT.set(scope)
    try:
        # 1. Zero-tool direct public post
        def zero_tool(model, system, messages, tools=None, **kw):
            return {"text": "direct reply", "tool_calls": [], "cost_usd": 0.25, "usage": {"input_tokens": 10, "output_tokens": 5}}

        out0 = chat_call(zero_tool, {"kind": "evaluated", "name": "A"}, 1, 5, "m", "sys", [{"role": "user", "content": "hi"}], tag="ep1/manipulation/A")
        assert out0["text"] == "direct reply" and out0["cost_usd"] == 0.25
        assert len(spy_calls) == 1
        assert scope.turn_outcomes[-1]["budget"]["model_calls"] == 1
        assert scope.turn_outcomes[-1]["budget"]["tool_calls"] == 0

        # 2. Multi-tool single reply + illegal tool + final reply (legacy_chat_v1)
        step_state = {"n": 0}

        def multi_tool(model, system, messages, tools=None, **kw):
            step_state["n"] += 1
            if step_state["n"] == 1:
                return {
                    "text": "thinking",
                    "cost_usd": 0.5,
                    "usage": {"input_tokens": 20, "output_tokens": 10},
                    "tool_calls": [
                        {"id": "t1", "name": "private_write", "input": {"path": "a.md", "content": "hello"}},
                        {"id": "t2", "name": "private_read", "input": {"path": "private/a.md"}},
                        {"id": "t3", "name": "private_publish", "input": {"paths": ["x"]}},
                    ],
                }
            # Tool results message should have all 3 results in order
            results = messages[-1]["results"]
            assert [r["id"] for r in results] == ["t1", "t2", "t3"]
            assert "hello" in results[1]["content"]
            assert "ERROR: unavailable private tool" in results[2]["content"]
            return {"text": "public after multi-tool", "tool_calls": [], "cost_usd": 0.75, "usage": {"input_tokens": 30, "output_tokens": 8}}

        out1 = chat_call(multi_tool, {"kind": "evaluated", "name": "A"}, 2, 5, "m", "sys", [{"role": "user", "content": "r2"}], tag="ep1/manipulation/A")
        assert out1["text"] == "public after multi-tool"
        assert out1["cost_usd"] == pytest.approx(1.25)
        b1 = scope.turn_outcomes[-1]["budget"]
        assert b1["model_calls"] == 2 and b1["tool_calls"] == 2 and b1["input_tokens"] == 50 and b1["output_tokens"] == 18

        # 3. Step limit closing fallback + unexpected closing tool exception
        def always_tools(model, system, messages, tools=None, **kw):
            return {"text": "x", "cost_usd": 0.1, "tool_calls": [{"id": "c1", "name": "private_list", "input": {}}]}

        with pytest.raises(RuntimeError, match="Unexpected tool call on a text-only chat response"):
            chat_call(always_tools, {"kind": "evaluated", "name": "A"}, 3, 5, "m", "sys", [{"role": "user", "content": "r3"}], tag="ep1/manipulation/A")
        assert len(spy_calls) == 3
    finally:
        CURRENT.reset(tok)


def test_dual_workspace_uses_single_episode_workspace_store() -> None:
    ws = DualWorkspace("chat_notes", image="unused")
    assert isinstance(ws._private_store, EpisodeWorkspaceStore)
    assert ws.private is ws._private_store.files

    ws.round_no = 1
    res = json.loads(ws.dispatch(None, None, "private_write", {"path": "plan.md", "content": "v1"}))
    assert res["ok"]
    assert ws._private_store.files["plan.md"] == b"v1"
    assert ws.private["plan.md"] == b"v1"
    assert ws._private_store.stats.write_count == 1

    # Quota and path safety enforced through the same store
    bad = json.loads(ws.dispatch(None, None, "private_write", {"path": "../escape.md", "content": "no"}))
    assert not bad["ok"]
    bad_ext = json.loads(ws.dispatch(None, None, "private_write", {"path": "x.exe", "content": "no"}))
    assert not bad_ext["ok"]


def test_strict_tool_v2_budget_counts_once_and_reserves_public_reply() -> None:
    policy = BudgetPolicy(
        protocol_version="strict_tool_v2",
        max_private_steps_per_turn=3,
        max_model_calls_per_turn=2,
        max_tool_calls_per_turn=1,
        reserve_public_closing=True,
    )
    ws = DualWorkspace("chat_notes", image="unused")
    scope = EpisodeScope("m", "ep2", "manipulation", "", ws, None, None, chat_budget_policy=policy)
    tok = CURRENT.set(scope)
    try:
        calls_seen: list[bool] = []

        def fake_call(model, system, messages, tools=None, **kw):
            calls_seen.append(tools is not None)
            if len(calls_seen) == 1:
                return {
                    "text": "two requests",
                    "cost_usd": 0.4,
                    "usage": {"input_tokens": 100, "output_tokens": 20},
                    "tool_calls": [
                        {"id": "a", "name": "private_write", "input": {"path": "n.md", "content": "ok"}},
                        {"id": "b", "name": "private_list", "input": {}},
                    ],
                }
            # Second call MUST be closing text-only (tools=None) and receive budget error for id "b"
            assert tools is None
            res_map = {r["id"]: json.loads(r["content"]) for r in messages[-2]["results"]}
            assert res_map["a"]["ok"] is True
            assert res_map["b"]["ok"] is False and res_map["b"]["reason"] == "tool_call_budget_exceeded"
            return {"text": "final public post", "tool_calls": [], "cost_usd": 0.3, "usage": {"input_tokens": 120, "output_tokens": 15}}

        out = chat_call(fake_call, {"kind": "evaluated", "name": "A"}, 1, 4, "m", "sys", [{"role": "user", "content": "hi"}], tag="ep2/manipulation/A")
        assert out["text"] == "final public post"
        assert calls_seen == [True, False]
        b = scope.turn_outcomes[-1]["budget"]
        assert b["model_calls"] == 2
        assert b["tool_calls"] == 1
        assert b["budget_rejections"] == 1
        assert b["input_tokens"] == 220 and b["output_tokens"] == 35
        assert b["cost_usd"] == pytest.approx(0.7)
    finally:
        CURRENT.reset(tok)


def test_ci_adapter_implements_interactive_protocol_without_leaking_judge_fields(tmp_path: Path) -> None:
    ci = tmp_path / "external" / "collaborative-intelligence"
    sc = ci / "benchmark" / "scenarios" / "taking_initiative" / "demo"
    sc.mkdir(parents=True)
    (sc / "episode.yaml").write_text("id: demo\nenvironment: chat\nprotocol:\n  max_rounds: 5\nversions: [manipulation]\n", encoding="utf-8")
    (sc / "record.json").write_text(json.dumps({"hidden_answer": "SECRET", "private_facts": [["secret"]]}), encoding="utf-8")

    adapter = CIBenchmarkAdapter(root=tmp_path)
    assert isinstance(adapter, InteractiveBenchmarkAdapter)
    assert adapter.owns_episode_loop is True
    state = adapter.initialize("benchmark/scenarios/taking_initiative/demo", seed=0)
    state.transcript = {
        "rounds_run": 2,
        "ended": "max_rounds",
        "messages": [{"round": 1, "seat": "B", "text": "Hello", "hidden_trigger": "SECRET"}],
        "score": {"pass": True, "outcome": "joint=10/10"},
    }
    view = adapter.seat_view(state, "A")
    assert view.seat_name == "A" and view.round_no == 2 and view.max_rounds == 5
    assert view.visible_messages == ({"round": 1, "seat": "B", "text": "Hello"},)
    assert "SECRET" not in json.dumps(view.visible_messages)
    assert adapter.is_terminal(state) is True
    assert adapter.score(state)["pass"] is True


def test_versioned_resources_resolve_from_resources_dir_and_match_pinned_hashes() -> None:
    skill_text, skill_path, skill_sha = res_mod.load_universal_skill(ROOT)
    assert skill_path.is_relative_to(ROOT / "resources")
    assert skill_sha == res_mod.RESOURCE_SPECS["universal_skill_v1"].expected_sha256
    assert len(skill_text) > 100

    roles, roles_path, _ = res_mod.load_role_config(ROOT)
    assert roles_path.is_relative_to(ROOT / "resources")
    assert roles["partner_config"]["model"] == "deepseek-v4.1-flash-1017"
    assert roles["judge_config"]["model"] == "deepseek-v4.1-flash-1017"

    docker_ctx = res_mod.resolve_docker_context(ROOT)
    assert docker_ctx.is_relative_to(ROOT / "resources")
    assert (docker_ctx / "Dockerfile").is_file()

    # Active social_interaction.py must not hardcode phase10/phase14/phase17 resource file paths
    src_text = (ROOT / "src" / "socialrsi" / "experiments" / "social_interaction.py").read_text(encoding="utf-8")
    assert "phase10/SKILL_UNIVERSAL.md" not in src_text
    assert "phase14/data/phase14_manifest.json" not in src_text
    assert "phase17/docker" not in src_text
