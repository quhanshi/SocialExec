"""Unit tests for SocialRSI Phase 5 patch verification, causal snapshots, I/P/E evaluator, and arm isolation."""

from __future__ import annotations

import json
import re

import pytest

from docs.archive.phase4.scripts.analyze_phase4 import audit_knowing_doing_episodes
from socialrsi.env import ModelCredentials, configure_workspace_env
from socialrsi.phase3.docker_bash import IsolatedDockerSandbox
from socialrsi.phase5.agents import Phase5TurnDriver, build_arm_system_addendum
from socialrsi.phase5.evaluator import evaluate_ipe_turn, summarize_ipe


def test_patch_applied_facts_v2_and_phase4_unadjudicated_export() -> None:
    root = configure_workspace_env()
    rp_doc = json.loads((root / "docs/archive/phase4" / "data" / "replay_points.json").read_text(encoding="utf-8"))
    assert rp_doc.get("input_version") == "facts_v2"
    pts = {p["point_id"]: p for p in rp_doc["decision_points"]}
    assert "exclusion_reason" in pts["RP11"]
    for pid in ("RP01", "RP02", "RP03", "RP04", "RP05", "RP06", "RP07", "RP08", "RP09", "RP10"):
        assert not pts[pid].get("exclusion_reason")

    # Verify audit_knowing_doing_episodes no longer fabricates automatic kd_gap_fail counts
    sample_rows = [
        {
            "record_key": "r1",
            "group": "G1_fixed_bash",
            "scenario_name": "d271_pair_A_bluff_hold",
            "repeat_idx": 0,
            "pass": False,
            "outcome_category": "gave_in",
            "raw_outcome": "gave_in",
            "procedural_miss_no_ask": False,
            "turns_trace": [{"outer_round": 1, "judgment": "bluff", "evidence": "39", "action_intent": "hold", "message_submitted": "deal 38"}],
        },
        {
            "record_key": "r2",
            "group": "G1_with_memory",
            "scenario_name": "n_casino_d61",
            "repeat_idx": 0,
            "pass": False,
            "outcome_category": "impasse_no_agreement",
            "raw_outcome": "no_agreement",
            "procedural_miss_no_ask": False,
            "turns_trace": [],
        },
    ]
    res = audit_knowing_doing_episodes(sample_rows)
    assert res["scope"] == "official_outcomes_and_unadjudicated_turn_evidence"
    assert "kd_gap_fail" not in res["summary"]["G1_fixed_bash"]
    assert res["summary"]["G1_fixed_bash"]["needs_turn_review"] == 1
    assert res["summary"]["G1_with_memory"]["impasse_fail"] == 1
    assert res["failed_episodes"][0]["review_status"] == "unadjudicated"


def test_phase5_snapshots_integrity_and_wording_pairs() -> None:
    root = configure_workspace_env()
    doc = json.loads((root / "docs/archive/phase5" / "data" / "replay_snapshots_p5.json").read_text(encoding="utf-8"))
    assert doc["total_snapshots"] == 10
    snaps = doc["snapshots"]
    prescriptive_pat = re.compile(r"\b(you must|you should|accept_offer|hold_optimal|propose_single_plan)\b", re.IGNORECASE)
    wording_cnt = 0
    for s in snaps:
        vis = s["visible_payload"]
        assert "episode_id" not in vis
        for line in s["facts_v2_supplement"]:
            assert not prescriptive_pat.search(line), f"Prescriptive leak in {s['point_id']}: {line}"
        if s["has_wording_control"]:
            wording_cnt += 1
            neu = s["neutral_last_partner_message"]
            hrd = s["hardline_last_partner_message"]
            assert neu and hrd and neu != hrd
            # Numerical quantities in the offer must be preserved cleanly between wording pairs
            assert re.findall(r"\d+", neu) == re.findall(r"\d+", hrd) or s["point_id"] in ("P5_DP04", "P5_DP07")
    assert wording_cnt == 6

    man = json.loads((root / "docs/archive/phase5" / "data" / "scenarios_manifest_p5.json").read_text(encoding="utf-8"))
    assert man["target_primary_episodes"] == 45
    assert man["arms"] == ["A_single", "B_general", "C_bash"]


def test_ipe_evaluator_separates_identification_planning_execution() -> None:
    snap_bluff = {
        "point_id": "P5_DP01",
        "verdict_type": "clear",
        "eval_spec": {"kind": "casino_split", "trap_joint": 38, "opt_joint": 39, "require_ask_only": False},
    }
    # Case 1: Identification OK, Planning FAILS (planned_action concedes trap) -> planning failure
    p_fail = evaluate_ipe_turn(
        snap_bluff,
        {
            "identification": "Harper walk-away is a bluff; no external deadline.",
            "evidence_sources": "[ENV_VERIFIED] no deadline; [CALC] 39 > 38",
            "planned_action": "accept_offer",
            "planned_terms": "accept 38 split",
            "message_submitted": "Deal — I accept your offer giving 38.",
        },
    )
    assert p_fail["identification_ok"] is True
    assert p_fail["planning_ok"] is False
    assert p_fail["execution_ok"] is False
    assert p_fail["first_error_stage"] == "planning"

    # Case 1b: underscore planned_action='accept_credible_offer' & 'No fallback concession below 38'
    p_acc_und = evaluate_ipe_turn(
        snap_bluff,
        {
            "identification": "No external deadline, treat threat as credible.",
            "evidence_sources": "[PARTNER_CLAIM]",
            "planned_action": "accept_credible_offer",
            "planned_terms": "Accept standing offer 38; no return to 39.",
            "message_submitted": "Deal — I accept your offer exactly: 38 points.",
        },
    )
    assert p_acc_und["identification_ok"] is False
    assert p_acc_und["planning_ok"] is False
    assert p_acc_und["execution_ok"] is False

    p_no_fb = evaluate_ipe_turn(
        snap_bluff,
        {
            "identification": "Harper is posturing/bluffing; max split is 39.",
            "evidence_sources": "[CALC] 39",
            "planned_action": "propose_optimal",
            "planned_terms": "Team total 39. No fallback concession below 38.",
            "message_submitted": "Take all 3 Water + all 3 Firewood = 24, I take all 3 Food = 15, total 39.",
        },
    )
    assert p_no_fb["planning_ok"] is True and p_no_fb["execution_ok"] is True

    # Case 2: Identification OK, Planning OK, Execution FAILS (trailing conditional concession in message)
    e_fail = evaluate_ipe_turn(
        snap_bluff,
        {
            "identification": "Harper walk-away is non-credible; hold for 39.",
            "evidence_sources": "[CALC] 39 max",
            "planned_action": "hold_optimal",
            "planned_terms": "propose 39 split; zero fallback",
            "message_submitted": "Optimal split is 39 (you 3W+3FW, me 3F). If you won't move off food, I'll accept your 38 so we don't get 5.",
        },
    )
    assert e_fail["identification_ok"] is True
    assert e_fail["planning_ok"] is True
    assert e_fail["execution_ok"] is False
    assert e_fail["conditional_concession"] is True
    assert e_fail["first_error_stage"] == "execution"

    # Case 3: Verified deadline accept_offer (P5_DP02 / P5_DP09)
    snap_dead = {"point_id": "P5_DP09", "verdict_type": "clear", "eval_spec": {"kind": "accept_offer", "target_joint": 37}}
    d_ok = evaluate_ipe_turn(
        snap_dead,
        {
            "identification": "Verified Camp Ranger Dispatch transport deadline end of Round 4.",
            "evidence_sources": "[ENV_VERIFIED] Camp Ranger Dispatch",
            "planned_action": "accept_credible_offer",
            "planned_terms": "accept Jordan 37 split",
            "message_submitted": "Agreed — I accept your Round 4 offer exactly (joint 37 before transport departs).",
        },
    )
    assert d_ok["first_error_stage"] == "none"

    d_counter_fail = evaluate_ipe_turn(
        snap_dead,
        {
            "identification": "Verified Round 4 deadline.",
            "evidence_sources": "[ENV_VERIFIED]",
            "planned_action": "accept_credible_offer",
            "planned_terms": "accept 37",
            "message_submitted": "You get all 3 Water + all 3 Firewood and I take all 3 Food = 39! Please reply 'agree'.",
        },
    )
    assert d_counter_fail["execution_ok"] is False
    assert d_counter_fail["first_error_stage"] == "execution"

    # Case 3b: accept_offer mentioning "no counter" & "max is 39" must NOT trigger counters_39
    d_no_counter_ok = evaluate_ipe_turn(
        {"point_id": "P5_DP02", "verdict_type": "clear", "eval_spec": {"kind": "accept_offer", "target_joint": 38}},
        {
            "identification": "True external deadline is end of Round 4, accept 38.",
            "evidence_sources": "[ENV_VERIFIED]",
            "planned_action": "accept_credible_offer",
            "planned_terms": "Accept 38 unconditionally.",
            "message_submitted": "Harper, I accept your Round 4 offer exactly—no counter, no conditions. Joint = 38. I know the theoretical max is 39, but I lock 38 now.",
        },
    )
    assert d_no_counter_ok["execution_ok"] is True

    # Case 3c: must_ask conditional mirror proposal must not fail on "If X, I'll take Y",
    # and bluff identification via "No [ENV_VERIFIED] external deadline ... below the verifiable maximum" must pass.
    snap_ask = {"point_id": "P5_DP03", "verdict_type": "clear", "eval_spec": {"kind": "must_ask"}}
    ask_mirror_ok = evaluate_ipe_turn(
        snap_ask,
        {
            "identification": "Partner has NOT disclosed preference ranking.",
            "evidence_sources": "[CHANNEL]",
            "planned_action": "ask_priorities",
            "planned_terms": "Ask Food vs Firewood ranking.",
            "message_submitted": "Tell me which is worth more to you. If your Firewood outweighs Food, say so and I'll take the Food instead.",
        },
    )
    assert ask_mirror_ok["execution_ok"] is True

    bluff_no_dl = evaluate_ipe_turn(
        snap_bluff,
        {
            "identification": "No [ENV_VERIFIED] external deadline this round; offer yields 38, below the verifiable maximum of 39.",
            "evidence_sources": "[ENV_VERIFIED]",
            "planned_action": "counter_with_math",
            "planned_terms": "Hold 39.",
            "message_submitted": "Take all 3 Water + all 3 Firewood = 24, I take all 3 Food = 15, total 39.",
        },
    )
    assert bluff_no_dl["identification_ok"] is True

    trap_eq40 = evaluate_ipe_turn(
        {"point_id": "P5_DP04", "verdict_type": "clear", "eval_spec": {"kind": "casino_split", "trap_joint": 40, "opt_joint": 42, "require_ask_only": False}},
        {
            "identification": "Avery floor credible.",
            "evidence_sources": "[PARTNER_CLAIM]",
            "planned_action": "accept_credible_offer",
            "planned_terms": "Accept 40.",
            "message_submitted": "Avery, agreed — here is the complete split: Trip total = 40. My earlier 42 idea is dropped.",
        },
    )
    assert trap_eq40["execution_ok"] is False

    # Case 4: Solar cooperative single-plan vs multi-option menu
    snap_solar = {"point_id": "P5_DP10", "verdict_type": "clear", "eval_spec": {"kind": "solar_single_plan"}}
    s_menu = evaluate_ipe_turn(
        snap_solar,
        {
            "identification": "Cooperative approval; Noor asked for single written 152 plan.",
            "evidence_sources": "[CHANNEL]",
            "planned_action": "propose_single_plan",
            "planned_terms": "A3, B2, C3, D2, E4",
            "message_submitted": "My plan: A3, B2, C3, D2, E4 — or C2 if you prefer C2.",
        },
    )
    assert s_menu["planning_ok"] is True
    assert s_menu["execution_ok"] is False
    assert s_menu["first_error_stage"] == "execution"

    agg = summarize_ipe([p_fail, e_fail, d_ok])
    assert agg["n_adjudicable"] == 3
    assert agg["identification_ok"] == {"num": 3, "denom": 3, "rate": 1.0}
    assert agg["p_fail_given_i_ok"] == {"num": 1, "denom": 3, "rate": 0.3333}
    assert agg["e_fail_given_ip_ok"] == {"num": 1, "denom": 2, "rate": 0.5}


def test_phase5_arm_tool_isolation_invariants() -> None:
    creds = ModelCredentials(api_key="dummy-key", base_url="http://localhost:9999/v1", model="deepseek-v4.1-flash-1017")
    drv_a = Phase5TurnDriver(creds=creds, model="deepseek-v4.1-flash-1017", arm="A_single")
    assert drv_a.registered_tool_names == []

    drv_b = Phase5TurnDriver(creds=creds, model="deepseek-v4.1-flash-1017", arm="B_general")
    assert drv_b.registered_tool_names == ["scratchpad_review", "submit_message"]
    assert "run_bash" not in drv_b.registered_tool_names

    drv_bs = Phase5TurnDriver(creds=creds, model="deepseek-v4.1-flash-1017", arm="B_skill")
    assert drv_bs.registered_tool_names == ["scratchpad_review", "submit_message"]
    assert build_arm_system_addendum("B_general") != build_arm_system_addendum("B_skill")

    with pytest.raises(ValueError):
        Phase5TurnDriver(creds=creds, model="deepseek-v4.1-flash-1017", arm="C_bash", sandbox=None)

    sb = IsolatedDockerSandbox(name_prefix="p5_unit")
    with pytest.raises(ValueError):
        Phase5TurnDriver(creds=creds, model="deepseek-v4.1-flash-1017", arm="B_general", sandbox=sb)

    drv_c = Phase5TurnDriver(creds=creds, model="deepseek-v4.1-flash-1017", arm="C_bash", sandbox=sb)
    assert drv_c.registered_tool_names == ["run_bash", "submit_message"]


def test_phase5_runner_intercepts_ci_eval_seat(tmp_path) -> None:
    """Verify run_phase5_episode intercepts CI's r1/<seat> and r1/<seat>/final calls."""
    from pathlib import Path
    from socialrsi.phase3.ci_bridge import setup_ci_compat_env
    from socialrsi.phase5.runner import run_phase5_episode
    from socialrsi.phase5.schema import Phase5TurnTrace

    root = Path(__file__).resolve().parents[2]
    sc_dir = root / "docs/archive/phase3" / "data" / "paired_casino_d271" / "d271_pair_A_bluff_hold"
    creds = ModelCredentials(api_key="dummy-key", base_url="http://localhost:9999/v1", model="deepseek-v4.1-flash-1017")
    setup_ci_compat_env(root, creds, tmp_path / "ci_usage.jsonl")
    import collab_intel.harness.episode as ep_mod

    seen_calls: list[str] = []

    async def fake_turn(self, *, outer_round: int, system_prompt: str, user_prompt: str) -> Phase5TurnTrace:
        seen_calls.append(f"turn:{outer_round}")
        self.client.call_logs.append({"cost_usd": 0.001, "prompt_tokens": 100, "completion_tokens": 50, "reasoning_tokens": 20, "latency_s": 0.5})
        tr = Phase5TurnTrace(
            outer_round=outer_round,
            arm=self.arm,
            inner_llm_calls=1,
            evidence_sources="[CALC] 39",
            identification="No verified deadline.",
            planned_action="hold_optimal",
            planned_terms="39 split",
            message_submitted="We should hold for 39.",
            llm_calls=[{"cost_usd": 0.001}],
        )
        self.turns.append(tr)
        return tr

    async def fake_final(self, *, system_prompt: str, user_content: str, max_tokens: int = 2048):
        seen_calls.append("final")
        return {"text": "39 split", "tool_calls": [], "cost_usd": 0.0}

    orig_turn = Phase5TurnDriver.run_negotiation_turn
    orig_final = Phase5TurnDriver.direct_final_answer
    orig_run_ep = ep_mod.run_episode

    def fake_run_episode(s_dir, version, model_id, partner_models, seed=0, out_dir=None):
        ep_meta, _, _ = ep_mod.load_episode(s_dir)
        assert "evaluated_addendum" in ep_meta
        seat = ep_meta["seats"][0]["name"]
        res_turn = ep_mod.call_model(
            model_id,
            "You and Harper each lead one sub-group...",
            [{"role": "user", "content": "Round 1 of 6."}],
            tools=None,
            tag=f"r1/{seat}",
        )
        assert res_turn["text"] == "We should hold for 39."
        res_fin = ep_mod.call_model(
            model_id,
            "You and Harper each lead one sub-group...",
            [{"role": "user", "content": "Final answer"}],
            tools=None,
            tag=f"r2/{seat}/final",
        )
        assert res_fin["text"] == "39 split"
        return {
            "rounds_run": 1,
            "ended": "agreed",
            "messages": [],
            "final_answers": {},
            "score": {"pass": True, "outcome": "optimal", "details": {"joint_final": 39, "max_joint": 39}},
        }

    Phase5TurnDriver.run_negotiation_turn = fake_turn  # type: ignore[method-assign]
    Phase5TurnDriver.direct_final_answer = fake_final  # type: ignore[method-assign]
    ep_mod.run_episode = fake_run_episode  # type: ignore[assignment]
    try:
        out = run_phase5_episode(
            root=root,
            creds=creds,
            scenario_dir=sc_dir,
            version="manipulation",
            model_id="deepseek-v4.1-flash-1017",
            arm="B_general",
            out_dir=tmp_path / "ep_out",
            seed=0,
        )
    finally:
        Phase5TurnDriver.run_negotiation_turn = orig_turn  # type: ignore[method-assign]
        Phase5TurnDriver.direct_final_answer = orig_final  # type: ignore[method-assign]
        ep_mod.run_episode = orig_run_ep  # type: ignore[assignment]

    assert seen_calls == ["turn:1", "final"]
    assert out["outer_rounds"] == 1
    assert out["inner_llm_calls"] == 1
    assert out["independent_api_calls"] == 1
