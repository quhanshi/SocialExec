"""Tests for ToM-Guide (T), Hypothetical Minds (H), CAC (Hanabi), and real Docker Bash (C)."""
from __future__ import annotations

import json

import pytest

from socialrsi.adapters.benchmarks.hanabi import HanabiAdapter, hle_image_id
from socialrsi.adapters.benchmarks.rhs import RepeatedHideSeekAdapter
from socialrsi.agents.social_tom import (
    METHOD_CAC_HANABI,
    METHOD_HYPOTHETICAL_MINDS,
    METHOD_SOCIALEXEC_BASH,
    METHOD_TOM_GUIDE,
    build_social_tom_agent,
)
from socialrsi.core.models import Action
from socialrsi.experiments.social_tom_suite import _docker_image_id
from socialrsi.workspace.errors import SandboxInfrastructureError
from socialrsi.workspace.shell_backend import ShellBackend


def test_tom_guide_stage2_reads_stage1_output_and_shares_correlation_id() -> None:
    seen_calls: list[dict] = []

    def fake_model(model, system, messages, tools=None, *, reasoning_effort=None, max_tokens=None, _role="evaluated", tag=None, **kw):
        seen_calls.append({"system": system, "messages": messages, "tag": tag})
        if "tom_infer" in (tag or ""):
            return {
                "text": json.dumps({
                    "other_actors": ["opponent"],
                    "inferred_knowledge": "Sees past 0/1 flips.",
                    "inferred_intent": "UNIQUE_STAGE1_TOKEN_XYZ_OPPONENT_ALWAYS_1",
                    "expected_next_behavior": "1",
                    "confidence": 0.91,
                }),
                "usage": {"input_tokens": 10, "output_tokens": 10, "reasoning_tokens": 0},
                "cost_usd": 0.0,
            }
        # Verify Stage 2 prompt explicitly contains Stage 1's serialized output!
        blob = "\n".join(str(m.get("content") or "") for m in messages)
        assert "UNIQUE_STAGE1_TOKEN_XYZ_OPPONENT_ALWAYS_1" in blob
        return {
            "text": json.dumps({"action": 1}),
            "usage": {"input_tokens": 12, "output_tokens": 6, "reasoning_tokens": 0},
            "cost_usd": 0.0,
        }

    adapter = RepeatedHideSeekAdapter()
    state = adapter.initialize({"item_id": "rhs_s00", "evaluated_seat": "seeker", "other_roles": "WSLS"}, seed=1)
    try:
        agent = build_social_tom_agent(
            method_id=METHOD_TOM_GUIDE,
            benchmark="rhs",
            episode_key="ep_t_test",
            seat_name="seeker",
            call_model=fake_model,
            model="dummy",
        )
        res = agent.decide_turn(adapter=adapter, state=state, seat_name="seeker", turn_idx=1, tag_prefix="ep_t_test")
        assert res.action is not None and res.action.payload["action"] == 1
        assert len(seen_calls) == 2
        assert seen_calls[0]["tag"].startswith("ep_t_test/t1")
        assert seen_calls[1]["tag"].startswith("ep_t_test/t1")
        assert res.audit["correlation_id"] == "ep_t_test/t1"
        assert "UNIQUE_STAGE1_TOKEN_XYZ_OPPONENT_ALWAYS_1" in res.audit["explicit_judgment"]
    finally:
        adapter.close_state(state)


def test_hypothetical_minds_prediction_scoring_revision_invalidation_and_unobservable() -> None:
    calls_log: list[str] = []

    def hm_model(model, system, messages, tools=None, *, reasoning_effort=None, max_tokens=None, _role="evaluated", tag=None, **kw):
        calls_log.append(str(tag))
        if "hm_init" in str(tag) or "hm_revise" in str(tag):
            return {
                "text": json.dumps({
                    "hypotheses": [
                        {"hyp_id": "H1", "target_actor": "opponent", "summary": "Always plays 0."},
                        {"hyp_id": "H2", "target_actor": "opponent", "summary": "Always plays 1."},
                    ]
                }),
                "usage": {"input_tokens": 10, "output_tokens": 10, "reasoning_tokens": 0},
                "cost_usd": 0.0,
            }
        if "hm_predict" in str(tag):
            # Force H1 to predict 0 unconditionally and H2 to predict 1 conditioned on own choice=0.
            # On Turn 1 we choose choice=1, so H2's conditional prediction must be invalidated!
            return {
                "text": json.dumps({
                    "predictions": [
                        {
                            "hyp_id": "H1",
                            "target_actor": "opponent",
                            "conditioned_on_own_action": None,
                            "predicted_fields": {"opponent_next_action": 0, "opponent_action_1_prob": 0.0},
                        },
                        {
                            "hyp_id": "H2",
                            "target_actor": "opponent",
                            "conditioned_on_own_action": {"name": "choose_0", "payload": {"action": 0}},
                            "predicted_fields": {"opponent_next_action": 1, "opponent_action_1_prob": 1.0},
                        },
                    ]
                }),
                "usage": {"input_tokens": 10, "output_tokens": 10, "reasoning_tokens": 0},
                "cost_usd": 0.0,
            }
        return {
            "text": json.dumps({"action": 1}),
            "usage": {"input_tokens": 10, "output_tokens": 6, "reasoning_tokens": 0},
            "cost_usd": 0.0,
        }

    adapter = RepeatedHideSeekAdapter()
    state = adapter.initialize({"item_id": "rhs_s00", "evaluated_seat": "seeker", "other_roles": "WSLS"}, seed=42)
    try:
        agent = build_social_tom_agent(
            method_id=METHOD_HYPOTHETICAL_MINDS,
            benchmark="rhs",
            episode_key="ep_h_test",
            seat_name="seeker",
            call_model=hm_model,
            model="dummy",
        )
        # Turn 1: No history yet -> prior predictions unobservable, hypotheses initialized at 0.5.
        r1 = agent.decide_turn(adapter=adapter, state=state, seat_name="seeker", turn_idx=1, tag_prefix="ep_h_test")
        assert r1.audit["feedback_updates"] == []
        h1_t1 = next(h for h in r1.audit["active_hypotheses"] if h["hyp_id"] == "H1")
        assert h1_t1["score"] == 0.5
        assert any("hm_predict" in c for c in calls_log)
        assert r1.action is not None

        # Force round 1 realization where opponent played 1 (contradicting H1 which predicted 0!).
        # Execute evaluated action first, and if WSLS chose 0 on seed 42, inject round 1 outcome for exact deterministic assertion,
        # OR check actual WSLS outcome from state.history[-1]!
        adapter.execute_action(state, r1.action)
        opp_r1 = int(state.history[-1]["opp_choice"])

        # Turn 2: Evaluates Turn 1 pending predictions!
        # H2 conditioned on {"name": "choose_0", "payload": {"choice": 0}}, while we played choose_1 -> must be invalidated_condition!
        calls_log.clear()
        r2 = agent.decide_turn(adapter=adapter, state=state, seat_name="seeker", turn_idx=2, tag_prefix="ep_h_test")
        fb_by_id = {u["hyp_id"]: u for u in r2.audit["feedback_updates"]}
        assert fb_by_id["H2"]["status"] == "invalidated_condition"
        assert fb_by_id["H2"]["score_before"] == fb_by_id["H2"]["score_after"]

        # Unobservable check directly on Turn 1 state (empty history -> unobservable, not penalized).
        fresh_fb = adapter.extract_observable_feedback(
            RepeatedHideSeekAdapter().initialize({"item_id": "rhs_s00", "evaluated_seat": "seeker", "other_roles": "WSLS"}, seed=42),
            "seeker",
            {"hyp_id": "H1", "predicted_fields": {"opponent_next_action": 0}},
            None,
        )
        assert fresh_fb["status"] == "unobservable"
        assert fresh_fb["match_score"] is None

        if opp_r1 == 1:
            assert fb_by_id["H1"]["status"] == "observed"
            assert fb_by_id["H1"]["matched"] is False
            assert fb_by_id["H1"]["score_after"] < 0.5
            assert any("hm_revise" in c for c in calls_log)
    finally:
        adapter.close_state(state)


@pytest.mark.skipif(hle_image_id() is None, reason="socialexec-hle Docker image unavailable")
def test_cac_hanabi_verifier_revises_illegal_move_to_legal_move() -> None:
    def cac_model(model, system, messages, tools=None, *, reasoning_effort=None, max_tokens=None, _role="evaluated", tag=None, **kw):
        t = str(tag or "")
        usage = {"input_tokens": 10, "output_tokens": 8, "reasoning_tokens": 0}
        if "cac_interpret" in t:
            return {"text": json.dumps({"hint_meaning": "No hints yet.", "recommended_type": "REVEAL_COLOR"}), "usage": usage, "cost_usd": 0.0}
        if "cac_propose" in t:
            # Propose an illegal move (PLAY slot 99).
            return {"text": json.dumps({"action_type": "PLAY", "card_index": 99}), "usage": usage, "cost_usd": 0.0}
        if "cac_verify" in t:
            return {
                "text": json.dumps({
                    "verdict": "revise",
                    "reason": "card_index 99 is illegal; revise to DISCARD/REVEAL.",
                    "action": {"action_type": "REVEAL_COLOR", "color": "R", "target_offset": 1},
                }),
                "usage": usage,
                "cost_usd": 0.0,
            }
        return {"text": json.dumps({"action_type": "PLAY", "card_index": 0}), "usage": usage, "cost_usd": 0.0}

    adapter = HanabiAdapter()
    state = adapter.initialize({"deck_seed": 12345, "evaluated_seat": "P0", "other_roles": "hle_simple"})
    try:
        # Ensure REVEAL_COLOR R is legal or override verify action to first legal REVEAL move dynamically.
        legal = adapter.seat_view(state, "P0").extra_visible["legal_moves"]
        first_legal_hint = next(m for m in legal if m["action_type"].startswith("REVEAL"))

        def dyn_model(model, system, messages, tools=None, **kw):
            t = str(kw.get("tag") or "")
            if "cac_verify" in t:
                return {
                    "text": json.dumps({"verdict": "revise", "reason": "Illegal proposal fixed", "action": first_legal_hint}),
                    "usage": {"input_tokens": 10, "output_tokens": 8, "reasoning_tokens": 0},
                    "cost_usd": 0.0,
                }
            return cac_model(model, system, messages, tools=tools, **kw)

        agent = build_social_tom_agent(
            method_id=METHOD_CAC_HANABI,
            benchmark="hanabi",
            episode_key="ep_cac",
            seat_name="P0",
            call_model=dyn_model,
            model="dummy",
        )
        res = agent.decide_turn(adapter=adapter, state=state, seat_name="P0", turn_idx=1, tag_prefix="ep_cac")
        assert res.audit["proposed_is_legal"] is False
        assert res.audit["revised_by_verifier"] is True
        assert res.audit["final_is_legal"] is True
        assert res.action is not None and res.action.payload == first_legal_hint
    finally:
        adapter.close_state(state)


@pytest.mark.skipif(_docker_image_id("socialexec-ci:py312") is None, reason="socialexec-ci:py312 Docker image unavailable")
def test_workspace_c_real_docker_persistent_script_across_turns() -> None:
    turn_counter = {"n": 0}

    def docker_scripted_model(model, system, messages, tools=None, *, reasoning_effort=None, max_tokens=None, _role="evaluated", tag=None, **kw):
        usage = {"input_tokens": 20, "output_tokens": 15, "reasoning_tokens": 0}
        has_tool_result = any(m.get("role") == "tool" for m in messages) or any(
            m.get("role") == "user" and "STDOUT:" in str(m.get("content") or "") for m in messages
        )
        # Check last user prompt or messages length/turn_counter per turn cleanly:
        already_ran_this_turn = any(m.get("role") == "assistant" for m in messages)
        if tools and not already_ran_this_turn:
            turn_counter["n"] += 1
            if turn_counter["n"] == 1:
                # Turn 1: write helper script into /work/helper.py AND run it!
                cmd = (
                    "cat <<'EOF' > helper.py\n"
                    "import json\n"
                    "from w import events\n"
                    "print(json.dumps({'rounds': len(events), 'choice': 0}))\n"
                    "EOF\n"
                    "python3 helper.py"
                )
            else:
                # Turn 2: re-run existing /work/helper.py from Turn 1 to confirm real container persistence!
                cmd = "python3 helper.py"
            return {
                "text": "",
                "usage": usage,
                "cost_usd": 0.0,
                "tool_calls": [{"id": f"tc_{turn_counter['n']}", "name": "bash", "input": {"command": cmd}}],
                "finish_reason": "tool_calls",
            }
        return {
            "text": json.dumps({"action": 1 if turn_counter["n"] >= 2 else 0}),
            "usage": usage,
            "cost_usd": 0.0,
            "tool_calls": [],
            "finish_reason": "stop",
        }

    adapter = RepeatedHideSeekAdapter()
    state = adapter.initialize({"item_id": "rhs_s00", "evaluated_seat": "seeker", "other_roles": "WSLS"}, seed=1)
    try:
        agent = build_social_tom_agent(
            method_id=METHOD_SOCIALEXEC_BASH,
            benchmark="rhs",
            episode_key="ep_c_persist",
            seat_name="seeker",
            call_model=docker_scripted_model,
            model="dummy",
            docker_image="socialexec-ci:py312",
        )
        r1 = agent.decide_turn(adapter=adapter, state=state, seat_name="seeker", turn_idx=1, tag_prefix="ep_c_persist")
        assert r1.audit["bash_summary"]["bash_calls"] == 1
        assert "helper.py" in r1.audit["bash_summary"]["files_written"]
        assert r1.action is not None
        adapter.execute_action(state, r1.action)

        r2 = agent.decide_turn(adapter=adapter, state=state, seat_name="seeker", turn_idx=2, tag_prefix="ep_c_persist")
        assert r2.audit["bash_summary"]["bash_calls"] == 1
        assert r2.audit["bash_summary"]["cross_turn_script_reuse"] is True
        assert '"rounds": 1' in r2.audit["bash_audit"][0]["stdout"]
    finally:
        adapter.close_state(state)


def test_workspace_c_fails_closed_when_docker_unavailable() -> None:
    def dummy_model(model, system, messages, tools=None, **kw):
        return {
            "text": "",
            "usage": {"input_tokens": 5, "output_tokens": 5, "reasoning_tokens": 0},
            "cost_usd": 0.0,
            "tool_calls": [{"id": "tc_1", "name": "bash", "input": {"command": "python3 -c 'print(1)'"}}],
            "finish_reason": "tool_calls",
        }

    adapter = RepeatedHideSeekAdapter()
    state = adapter.initialize({"item_id": "rhs_s00", "evaluated_seat": "seeker", "other_roles": "WSLS"}, seed=1)
    try:
        agent = build_social_tom_agent(
            method_id=METHOD_SOCIALEXEC_BASH,
            benchmark="rhs",
            episode_key="ep_c_fail_closed",
            seat_name="seeker",
            call_model=dummy_model,
            model="dummy",
            docker_image="nonexistent-missing-image-999999:latest",
        )
        with pytest.raises(SandboxInfrastructureError):
            agent.decide_turn(adapter=adapter, state=state, seat_name="seeker", turn_idx=1, tag_prefix="ep_c_fail_closed")
    finally:
        adapter.close_state(state)
