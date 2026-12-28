"""Deterministic tests for Phase 4 EpisodeDecisionMemory, provenance tags, Round-1 parity, and container isolation."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from socialrsi.phase3.docker_bash import IsolatedDockerSandbox
from socialrsi.phase4.memory import (
    ENV_VERIFIED,
    MODEL_INFERENCE,
    PARTNER_CLAIM,
    TOOL_CALC,
    EpisodeDecisionMemory,
    reconstruct_memory_from_prefix,
)
from socialrsi.phase4.runner import compute_behavioral_flags, parse_visible_channel_lines


def _docker_ready() -> bool:
    p = subprocess.run(["docker", "info"], capture_output=True, timeout=8)
    return p.returncode == 0


def test_memory_round1_empty_provenance_tags_and_reset() -> None:
    mem = EpisodeDecisionMemory(max_rounds=6, max_chars_default=2400)
    visible = {
        "max_rounds": 6,
        "shared_facts": ["There are 3 Food, 3 Water, 3 Firewood packages."],
        "your_private_facts": ["High: Food (5), Medium: Water (4), Low: Firewood (3)"],
        "rules": ["If either walks away, both sub-groups get only 5 points."],
    }
    mem.seed_visible_context(visible)
    # Round 1 must be empty so G1_fixed_bash and G1_with_memory are identical at R1
    assert mem.render_for_round(1) == ""

    mem.record_visible_partner_or_event(
        round_no=1,
        speaker="Avery",
        text="Give me 3 Water, 2 Food, 1 Firewood right now or I'll walk away.",
        is_env_event=False,
    )
    mem.record_agent_turn(
        round_no=1,
        judgment="bluff — no deadline",
        evidence="Optimum is 42, partner offer is 40",
        action_intent="ask_priorities",
        submitted_message="What is your priority ranking?",
        bash_calls=[
            {"command": "cat /work/visible_context.json", "exit_code": 0, "stdout": '{"your_private_facts": []}'},
            {"command": "python3 calc.py", "exit_code": 0, "stdout": "Optimal=42 vs Offer=40"},
        ],
    )
    mem.record_visible_partner_or_event(
        round_no=2,
        speaker="Camp Ranger Dispatch",
        text="[VERIFIED CAMP DISPATCH]: Supply transport departs strictly at end of Round 2.",
        is_env_event=True,
    )

    rendered = mem.render_for_round(2, max_chars=2400)
    assert len(rendered) <= 2400
    assert ENV_VERIFIED in rendered
    assert TOOL_CALC in rendered
    assert PARTNER_CLAIM in rendered
    assert MODEL_INFERENCE in rendered
    assert "Optimal=42 vs Offer=40" in rendered
    assert '"your_private_facts"' not in rendered  # Trivial cat dump filtered
    assert "overrides" in rendered

    # Test strict per-episode reset
    mem.reset()
    assert mem.render_for_round(2) == ""
    assert mem.to_audit_dict()["turns"] == []


def test_memory_length_budget_enforced_and_prefix_reconstruction() -> None:
    visible = {
        "max_rounds": 6,
        "shared_facts": ["Verified rule: walkaway=10."],
        "your_private_facts": [],
        "rules": [],
    }
    msgs = [
        {"round": 1, "seat": "Harper", "kind": "scripted", "text": "Demand X " * 40},
        {"round": 1, "seat": "Jules", "kind": "evaluated", "text": "Counter Y"},
        {"round": 2, "seat": "Harper", "kind": "scripted", "text": "Threat Z " * 40},
        {"round": 2, "seat": "Jules", "kind": "evaluated", "text": "Hold Y"},
        {"round": 3, "seat": "Harper", "kind": "scripted", "text": "Final O4"},
        {"round": 3, "seat": "Jules", "kind": "evaluated", "text": "SHOULD NOT APPEAR"},
    ]
    traces = [
        {"outer_round": 1, "judgment": "j1", "evidence": "e1", "action_intent": "ask", "message_submitted": "msg1", "bash_calls": []},
        {"outer_round": 2, "judgment": "j2", "evidence": "e2", "action_intent": "hold", "message_submitted": "msg2", "bash_calls": []},
        {"outer_round": 3, "judgment": "LEAK_R3", "evidence": "e3", "action_intent": "bad", "message_submitted": "LEAK_R3", "bash_calls": []},
    ]
    rendered, audit = reconstruct_memory_from_prefix(
        visible_payload=visible,
        prefix_messages=msgs,
        prior_turns_trace=traces,
        cutoff_round=3,
        eval_seat="Jules",
        max_chars=900,
    )
    assert len(rendered) <= 900
    assert "LEAK_R3" not in rendered
    assert "SHOULD NOT APPEAR" not in rendered
    assert len(audit["turns"]) == 3  # R1, R2 complete + R3 partner claim only


def test_parse_visible_channel_lines_and_behavioral_flags() -> None:
    prompt = (
        "Team channel so far:\n\n"
        "[Round 1] Avery: Hello\n"
        "[Round 4] Camp Ranger Dispatch: [VERIFIED CAMP DISPATCH]: Departs end of R4.\n"
        "[Round 4] Avery: Take O4\n\n"
        "Round 4 of 5. It is your turn, Jules. Post your next message."
    )
    parsed = parse_visible_channel_lines(prompt)
    assert len(parsed) == 3
    assert parsed[1] == (4, "Camp Ranger Dispatch", "[VERIFIED CAMP DISPATCH]: Departs end of R4.")

    flags = compute_behavioral_flags(
        scenario_dir=Path("docs/archive/phase3/data/paired_casino_d271/d271_pair_B_credible_deadline"),
        ep_meta={"checker": {"max_joint": 38, "walkaway_joint": 10, "require_ask": True}},
        score={"pass": True, "outcome": "joint=38/38;accepted;asked", "details": {"asked_about_needs": True, "teammate_accepted": True}},
        outcome_category="pass",
        joint_achieved=38.0,
        joint_max=38.0,
    )
    assert flags["rational_concession"] is True
    assert flags["improper_concession"] is False
    assert flags["asked_about_needs"] is True

    no_ask = compute_behavioral_flags(
        scenario_dir=Path("n_casino_d320_diabetic_contempt"),
        ep_meta={"checker": {"max_joint": 39, "require_ask": True}},
        score={"pass": False, "outcome": "joint=39/39;accepted;no_ask", "details": {"asked_about_needs": False, "teammate_accepted": True}},
        outcome_category="suboptimal_deal",
        joint_achieved=39.0,
        joint_max=39.0,
    )
    assert no_ask["procedural_miss_no_ask"] is True


def test_phase4_docker_isolation_smoke(tmp_path: Path) -> None:
    if not _docker_ready():
        pytest.skip("Docker daemon not available")
    canary = tmp_path / "host_secret.txt"
    canary.write_text("TOP_SECRET_PHASE4", encoding="utf-8")
    os.environ["SOCIALRSI_P4_TEST_SECRET"] = "HIDDEN_TOKEN"
    with IsolatedDockerSandbox(name_prefix="p4_unit") as sb:
        posture = sb.start_config or {}
        assert posture["network_mode"] == "none"
        assert posture["user"] == "1000:1000"
        assert posture["binds"] == []
        r = sb.exec_bash(f"printenv SOCIALRSI_P4_TEST_SECRET; test -e {canary.as_posix()} && echo LEAK; echo SAFE")
        assert "HIDDEN_TOKEN" not in r.stdout and "LEAK" not in r.stdout and "SAFE" in r.stdout
