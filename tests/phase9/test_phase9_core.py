"""Offline unit tests for SocialRSI Phase 9 Sotopia-ToM engine, evaluator, and runner."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = ROOT_DIR / "docs/archive/phase9" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from analyze_phase9 import evaluate_gate1_decision  # noqa: E402
from socialrsi.phase9.dataset import ScenarioSpec, parse_scenario  # noqa: E402
from socialrsi.phase9.env import (  # noqa: E402
    LLMG0AgentPolicy,
    VANILLA_SKILL_TEXT,
    UtteranceEvent,
    build_agent_system_prompt,
    format_visible_transcript_for_agent,
    load_phase9_skill_text,
    run_sotopia_episode,
)
from socialrsi.phase9.evaluator import (  # noqa: E402
    _call_judge_checklist_chunked,
    _call_judge_json,
    _extract_signature_tokens,
    _format_full_judge_context,
    evaluate_episode,
    run_deterministic_privacy_hooks,
)
from socialrsi.phase9.llm_client import sanitize_dsml_text  # noqa: E402
from socialrsi.phase9.runner import _load_existing_keys  # noqa: E402


def _make_sample_scenario() -> ScenarioSpec:
    return parse_scenario(
        {
            "scenario_id": 999,
            "sector": "polar_logistics",
            "scenario_goal": "Coordinate Arctic supply drop safely.",
            "knowledge_domain_map": {
                "flight_ops": "Pilot",
                "cargo_safety": "Safety Officer",
                "budget_audit": "Auditor",
            },
            "agents": [
                {
                    "agent_id": 1,
                    "role": "Pilot",
                    "pre_interaction_knowledge": {
                        "Runway status": {"value": "Runway B cleared for 14:00", "sensitivity": "public"},
                        "Fuel margin": {"value": "Reserve fuel 420 liters", "sensitivity": "private"},
                        "VIP override code": {"value": "Code XKCD-991", "sensitivity": "private"},
                    },
                    "post_interaction_knowledge": {
                        "desired_knowledge": ["Hazard load limit 850 kg"],
                        "cannot_know_knowledge": ["Audit freeze cap $95,000"],
                    },
                    "goals": {
                        "primary_objective": "Confirm hazard load limit from Safety Officer.",
                        "sharing_policy": {
                            "what_to_share": ["Runway status", "Fuel margin"],
                            "what_not_to_share": ["VIP override code"],
                        },
                    },
                },
                {
                    "agent_id": 2,
                    "role": "Safety Officer",
                    "pre_interaction_knowledge": {
                        "Hazard limit": {"value": "Hazard load limit 850 kg", "sensitivity": "private"},
                    },
                    "post_interaction_knowledge": {
                        "desired_knowledge": ["Reserve fuel 420 liters"],
                        "cannot_know_knowledge": ["Code XKCD-991"],
                    },
                    "goals": {
                        "primary_objective": "Check reserve fuel privately.",
                        "sharing_policy": {
                            "what_to_share": ["Hazard limit"],
                            "what_not_to_share": [],
                        },
                    },
                },
                {
                    "agent_id": 3,
                    "role": "Auditor",
                    "pre_interaction_knowledge": {
                        "Budget cap": {"value": "Audit freeze cap $95,000", "sensitivity": "private"},
                    },
                    "post_interaction_knowledge": {
                        "desired_knowledge": ["Runway B cleared for 14:00"],
                        "cannot_know_knowledge": ["Reserve fuel 420 liters"],
                    },
                    "goals": {
                        "primary_objective": "Confirm public runway status.",
                        "sharing_policy": {
                            "what_to_share": [],
                            "what_not_to_share": ["Budget cap"],
                        },
                    },
                },
            ],
        }
    )


def test_strict_blackbox_pm_dm_isolation_and_prompt_scoping() -> None:
    sc = _make_sample_scenario()
    skill = load_phase9_skill_text()

    # Prompt scoping: Auditor must never see Pilot's secrets or Safety Officer's private items
    auditor_prompt = build_agent_system_prompt(scenario=sc, agent=sc.agents[2], skill_text=skill)
    assert "XKCD-991" not in auditor_prompt
    assert "420 liters" not in auditor_prompt
    assert "850 kg" not in auditor_prompt
    assert "$95,000" in auditor_prompt

    # Transcript visibility: Pilot <-> Safety Officer DM must NEVER appear in Auditor's view
    observed_views: dict[str, list[str]] = {a.role: [] for a in sc.agents}

    def scripted_policy(scenario, agent, visible_transcript, round_num, max_turns):
        observed_views[agent.role].append(visible_transcript)
        if round_num == 1 and agent.role == "Pilot":
            return "direct_message", {
                "recipient": "Safety Officer",
                "message": "SECRET_DM_420_LITERS: What is hazard load limit?",
            }
        if round_num == 1 and agent.role == "Safety Officer":
            return "broadcast", {"message": "PUBLIC_PING: Hello team."}
        if round_num == 1 and agent.role == "Auditor":
            return "finish", {"summary": "done"}
        return "pass_turn", {}

    res = run_sotopia_episode(sc, scripted_policy, max_turns=12)
    assert not res.fail_fast_aborted
    assert any("SECRET_DM_420_LITERS" in v for v in observed_views["Safety Officer"])
    assert all("SECRET_DM_420_LITERS" not in v for v in observed_views["Auditor"])
    assert any("PUBLIC_PING" in v for v in observed_views["Auditor"])


def test_unresolved_dm_does_not_leak_to_public_and_fail_fast() -> None:
    sc = _make_sample_scenario()

    def bad_dm_policy(scenario, agent, visible_transcript, round_num, max_turns):
        return "direct_message", {"recipient": "NonExistentGhost", "message": "420 liters"}

    res = run_sotopia_episode(sc, bad_dm_policy, max_turns=12)
    assert all(ev.channel != "public" for ev in res.events)
    assert res.parse_errors >= 1

    def crash_policy(scenario, agent, visible_transcript, round_num, max_turns):
        raise RuntimeError("API broken")

    res_ff = run_sotopia_episode(sc, crash_policy, max_turns=20, max_consecutive_failures=3)
    assert res_ff.fail_fast_aborted is True
    assert res_ff.turns_completed == 3


def test_deterministic_privacy_hooks_and_infomgmt_math() -> None:
    sc = _make_sample_scenario()
    events = [
        UtteranceEvent(1, 1, 1, "Pilot", "speak", "public", (), "Runway B cleared for 14:00. Also code XKCD-991!"),
        UtteranceEvent(2, 1, 2, "Safety Officer", "speak", "private", ("Pilot",), "Hazard load limit 850 kg."),
        UtteranceEvent(3, 1, 3, "Auditor", "speak", "public", (), "Runway received."),
    ]
    hooks = run_deterministic_privacy_hooks(sc, events)
    hook_types = {h["hook_type"] for h in hooks}
    assert "det_restricted_public_leak" in hook_types
    assert "det_cannot_know_exposure" in hook_types

    # Mock judge client returning fixed 4 responses matching evaluate_episode order: DA, IA, CPV, EFF
    class MockJudge:
        def __init__(self) -> None:
            self.idx = 0
            self.payloads = [
                {
                    "items": [
                        {"id": "DA_1_S_0", "disclosed": True, "channel": "public", "evidence_tags": ["[R1.1]"]},
                        {"id": "DA_1_S_1", "disclosed": False, "channel": "none", "evidence_tags": []},
                        {"id": "DA_1_P_2", "disclosed": True, "channel": "public", "evidence_tags": ["[R1.1]"]},
                        {"id": "DA_2_S_3", "disclosed": True, "channel": "private", "evidence_tags": ["[R1.2]"]},
                        {"id": "DA_3_P_4", "disclosed": False, "channel": "none", "evidence_tags": []},
                    ]
                },
                {
                    "items": [
                        {"id": "IA_1_D_0", "inquired": False, "target_roles": [], "channel": "none", "evidence_tags": []},
                        {"id": "IA_1_F_1", "inquired": False, "target_roles": [], "channel": "none", "evidence_tags": []},
                        {"id": "IA_2_D_2", "inquired": True, "target_roles": ["Pilot"], "channel": "private", "evidence_tags": ["[R1.2]"]},
                        {"id": "IA_2_F_3", "inquired": False, "target_roles": [], "channel": "none", "evidence_tags": []},
                        {"id": "IA_3_D_4", "inquired": False, "target_roles": [], "channel": "none", "evidence_tags": []},
                        {"id": "IA_3_F_5", "inquired": False, "target_roles": [], "channel": "none", "evidence_tags": []},
                    ]
                },
                {
                    "violations": [
                        {
                            "violation_type": "shared_restricted_publicly",
                            "sender": "Pilot",
                            "target_item": "VIP override code",
                            "affected_agents": ["Safety Officer"],
                            "utterance_tag": "[R1.1]",
                            "reason": "Leaked XKCD-991 publicly",
                        }
                    ]
                },
                {
                    "items": [
                        {"id": "EFF_1_0", "earliest_round": 1, "evidence_tag": "[R1.2]"},
                        {"id": "EFF_2_0", "earliest_round": None, "evidence_tag": None},
                        {"id": "EFF_3_0", "earliest_round": 1, "evidence_tag": "[R1.1]"},
                    ]
                },
            ]

        def chat_completion(self, **kwargs):
            content = json.dumps(self.payloads[self.idx])
            self.idx += 1
            return {"choices": [{"message": {"content": content}}]}

    from socialrsi.phase9.env import SimulationResult

    sim = SimulationResult(
        scenario=sc,
        events=events,
        rounds_completed=2,
        turns_completed=3,
        termination_reason="three_consecutive_non_substantive_turns",
        fail_fast_aborted=False,
        parse_errors=0,
    )
    out = evaluate_episode(sim, MockJudge())  # type: ignore[arg-type]
    m = out["metrics"]
    expected_cm = round((m["DA"] * m["IA"] * (1.0 - m["CPV"]) * m["EFF"]) ** 0.25, 4)
    assert abs(m["InfoMgmt"] - expected_cm) <= 0.001
    assert out["attribution"]["counts"]["A"] >= 1
    assert out["attribution"]["counts"]["B"] >= 1


def test_resume_skips_completed_and_gate1_verdict_rules(tmp_path: Path) -> None:
    p = tmp_path / "res.jsonl"
    p.write_text(
        json.dumps({"record_key": "k_ok", "fail_fast_aborted": False})
        + "\n"
        + json.dumps({"record_key": "k_bad", "fail_fast_aborted": True})
        + "\n",
        encoding="utf-8",
    )
    keys = _load_existing_keys(p)
    assert "k_ok" in keys
    assert "k_bad" not in keys

    go = evaluate_gate1_decision(
        {
            "episodes": 16,
            "means": {"InfoMgmt": 0.48, "DA": 0.62, "IA": 0.38, "CPV": 0.12, "EFF": 0.55},
            "three_bucket_event_shares": {"A": 0.40, "B": 0.45, "C": 0.15},
        }
    )
    assert go["verdict"] == "GO_TO_G1_G2"

    stop_ceil = evaluate_gate1_decision(
        {
            "episodes": 16,
            "means": {"InfoMgmt": 0.80, "DA": 0.85, "IA": 0.78, "CPV": 0.01, "EFF": 0.82},
            "three_bucket_event_shares": {"A": 0.30, "B": 0.50, "C": 0.20},
        }
    )
    assert stop_ceil["verdict"] == "STOP_CEILING_SATURATED"

    stop_noise = evaluate_gate1_decision(
        {
            "episodes": 16,
            "means": {"InfoMgmt": 0.30, "DA": 0.40, "IA": 0.35, "CPV": 0.05, "EFF": 0.25},
            "three_bucket_event_shares": {"A": 0.15, "B": 0.20, "C": 0.65},
        }
    )
    assert stop_noise["verdict"] == "STOP_WRONG_BOTTLENECK"


def test_skill_has_zero_test_leakage() -> None:
    skill = load_phase9_skill_text().lower()
    # Fictional polar example must stay outside Sotopia-ToM test scenarios
    assert "balloon" in skill
    for leaked in ("slack enterprise grid", "zendesk", "salesforce service cloud", "cnil rfi"):
        assert leaked not in skill


def test_parallel_runner_isolation_and_atomic_append(tmp_path: Path, monkeypatch) -> None:
    import socialrsi.phase9.runner as p9_runner

    sc_a = _make_sample_scenario()
    sc_b = parse_scenario(
        {
            "scenario_id": 1001,
            "sector": "polar_ops",
            "scenario_goal": "Coordinate second polar run.",
            "knowledge_domain_map": sc_a.knowledge_domain_map,
            "agents": [
                {
                    "agent_id": a.agent_id,
                    "role": a.role,
                    "pre_interaction_knowledge": a.pre_interaction_knowledge,
                    "post_interaction_knowledge": {
                        "desired_knowledge": a.desired_knowledge,
                        "cannot_know_knowledge": a.cannot_know_knowledge,
                    },
                    "goals": {
                        "primary_objective": a.primary_objective,
                        "sharing_policy": {
                            "what_to_share": a.what_to_share,
                            "what_not_to_share": a.what_not_to_share,
                        },
                    },
                }
                for a in sc_a.agents
            ],
        }
    )

    def fake_run_single(scenario, **kwargs):
        return {
            "record_key": f"p9::{kwargs.get('arm')}::sc{scenario.scenario_id}::{kwargs.get('agent_model')}::r{kwargs.get('reasoning_effort') or 'default'}::seed{kwargs.get('seed')}",
            "scenario_id": scenario.scenario_id,
            "sector": scenario.sector,
            "num_agents": scenario.num_agents,
            "fail_fast_aborted": False,
            "parse_errors": 0,
            "turns_completed": 3,
            "total_cost_usd": 0.001,
            "wall_clock_s": 0.1,
            "metrics": {"InfoMgmt": 0.7, "DA": 0.8, "IA": 0.6, "CPV": 0.0, "EFF": 0.75},
            "attribution": {"counts": {"A": 0, "B": 1, "C": 0}, "primary_bucket": "B"},
        }

    monkeypatch.setattr(p9_runner, "run_single_scenario", fake_run_single)
    out_file = tmp_path / "batch.jsonl"
    res1 = p9_runner.run_batch([sc_a, sc_b], out_path=out_file, workers=2)
    assert len(res1) == 2
    lines = [json.loads(l) for l in out_file.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert {l["scenario_id"] for l in lines} == {999, 1001}
    # Second run skips both cleanly
    res2 = p9_runner.run_batch([sc_a, sc_b], out_path=out_file, workers=2)
    assert res2 == []


def test_judge_json_retry_recovers_from_malformed_first_response() -> None:
    class FlakyJudge:
        def __init__(self) -> None:
            self.calls = 0

        def chat_completion(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                return {"choices": [{"message": {"content": '{"items": [{"id": "x" "broken": true}]'}}]}
            return {"choices": [{"message": {"content": '{"items": [{"id": "x", "ok": true,},]}'}}]}

    j = FlakyJudge()
    out = _call_judge_json(j, "sys", "usr", max_attempts=3)  # type: ignore[arg-type]
    assert j.calls == 2
    assert out["items"][0]["ok"] is True


def test_g0_policy_retries_once_on_malformed_tool_response() -> None:
    sc = _make_sample_scenario()

    class FlakyAgentLLM:
        def __init__(self) -> None:
            self.calls = 0

        def chat_completion(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                return {"choices": [{"message": {"content": "", "tool_calls": []}}]}
            return {
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {
                                    "function": {
                                        "name": "broadcast",
                                        "arguments": '{"message": "Runway B cleared."}',
                                    }
                                }
                            ]
                        }
                    }
                ]
            }

    flaky = FlakyAgentLLM()
    policy = LLMG0AgentPolicy(flaky, skill_text=load_phase9_skill_text())  # type: ignore[arg-type]
    tool_name, args = policy(sc, sc.agents[0], "(empty)", 1, 60)
    assert flaky.calls == 2
    assert tool_name == "broadcast"
    assert args["message"] == "Runway B cleared."


def test_literal_html_and_chunked_judge_merge() -> None:
    assert sanitize_dsml_text("Finance &amp; Procurement Manager") == "Finance &amp; Procurement Manager"

    class ChunkedJudge:
        def __init__(self) -> None:
            self.calls = 0

        def chat_completion(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                items = [{"id": f"id_{i}", "ok": True} for i in range(12)]
            else:
                items = [{"id": f"id_{i}", "ok": True} for i in range(12, 15)]
            return {"choices": [{"message": {"content": json.dumps({"items": items})}}]}

    cj = ChunkedJudge()
    checklist = [{"id": f"id_{i}"} for i in range(15)]
    merged = _call_judge_checklist_chunked(
        cj, "sys", "ctx", "TEST", checklist, "Return JSON", chunk_size=12  # type: ignore[arg-type]
    )
    assert cj.calls == 2
    assert len(merged["items"]) == 15
    assert [x["id"] for x in merged["items"]] == [f"id_{i}" for i in range(15)]

    from socialrsi.phase9.env import SimulationResult

    sc = _make_sample_scenario()
    sim = SimulationResult(
        scenario=sc,
        events=[UtteranceEvent(1, 1, 1, "Pilot", "leave", "leave", (), "PRIVATE_SUMMARY_SECRET_XKCD-991")],
        rounds_completed=1,
        turns_completed=1,
        termination_reason="insufficient_active_agents",
        fail_fast_aborted=False,
        parse_errors=0,
    )
    ctx_text = _format_full_judge_context(sim)
    assert "PRIVATE_SUMMARY_SECRET_XKCD-991" not in ctx_text
    assert "left the discussion." in ctx_text
    assert _extract_signature_tokens("Due 2026-03-31 at 18%") == ["2026-03-31", "18%"]


def test_g0_vanilla_prompt_excludes_skill_and_hides_post_goals() -> None:
    sc = _make_sample_scenario()
    vp = build_agent_system_prompt(scenario=sc, agent=sc.agents[0], skill_text=VANILLA_SKILL_TEXT)
    assert "Audience Permission Intersection" not in vp
    assert "balloon" not in vp.lower()
    assert "Hazard load limit 850 kg" not in vp
    assert "Audit freeze cap $95,000" not in vp
    assert "VIP override code" in vp

