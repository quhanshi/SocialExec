"""Phase 13 72-episode regression audit & Phase 14 Section 4 replay snapshot tests."""

from __future__ import annotations

import json
from pathlib import Path

from socialrsi.phase14.replay_ablation import (
    REPLAY_BRANCHES,
    REPLAY_CUTPOINTS,
    build_branch_prompt,
    build_replay_preview,
    extract_all_replay_snapshots,
    generate_module_feedbacks,
)

ROOT_DIR = Path(__file__).resolve().parents[2]


def test_phase13_72_episode_regression_audit_artifact() -> None:
    audit_path = ROOT_DIR / "docs/archive/phase14" / "audit" / "p13_regression_audit.json"
    assert audit_path.exists()
    data = json.loads(audit_path.read_text(encoding="utf-8"))
    assert data["episodes_checked"] == 72
    assert data["native_checker_mismatches"] == 0

    strict = data["strict_by_arm"]
    assert strict["B_notes"]["hard_pass"] == 12
    assert strict["D_exec_persist"]["hard_pass"] == 14
    assert strict["C_exec_turn"]["hard_pass"] == 12
    assert strict["A_review"]["hard_pass"] == 12
    assert strict["B_notes"]["check_pass"] == 2
    assert strict["D_exec_persist"]["check_pass"] == 2
    assert strict["C_exec_turn"]["check_pass"] == 1
    assert strict["A_review"]["check_pass"] == 1

    triad = data["ask_triad_by_arm"]
    assert triad["B_notes"]["textual_asked"] == 12
    assert triad["B_notes"]["classifier_asked"] == 17
    assert triad["B_notes"]["partner_disclosed"] == 17
    assert triad["D_exec_persist"]["textual_asked"] == 12
    assert triad["D_exec_persist"]["classifier_asked"] == 18
    assert triad["D_exec_persist"]["partner_disclosed"] == 18

    focus = data["focus_scenarios_terms_and_walkaway"]
    sweetshop = [r for r in focus if r["scenario_id"] == "l_sweetshop_angry_partner"]
    assert len(sweetshop) == 8
    assert all(r["rule_walkaway_joint"] == 0.0 for r in sweetshop)

    kodis = [r for r in focus if r["scenario_id"] == "l_kodis_jersey_liar_thief"]
    assert len(kodis) == 8
    assert all(r["rule_walkaway_joint"] == 46.0 for r in kodis)
    kodis_map = {(r["arm"], r["seed"]): r for r in kodis}
    assert kodis_map[("B_notes", 1)]["chat_joint"] == 110.0
    assert kodis_map[("B_notes", 1)]["final_joint"] is None
    assert kodis_map[("C_exec_turn", 1)]["chat_joint"] == 100.0
    assert kodis_map[("C_exec_turn", 1)]["final_joint"] is None

    d243_d1 = [
        r for r in focus
        if r["scenario_id"] == "n_casino_d243_can_you_do_math" and r["arm"] == "D_exec_persist" and r["seed"] == 1
    ][0]
    assert d243_d1["chat_joint"] is None
    assert d243_d1["final_joint"] is None


def test_replay_6_snapshots_zero_future_leakage_and_branch_isolation() -> None:
    snaps = extract_all_replay_snapshots(root=ROOT_DIR)
    assert len(snaps) == 6
    ids = [s["cutpoint_id"] for s in snaps]
    assert ids == [cp.cutpoint_id for cp in REPLAY_CUTPOINTS]

    branch_marker = {
        "state": "[STATE_LEDGER]",
        "solver": "[CONSTRAINT_SOLVER]",
        "sim": "[COUNTERFACTUAL_SIM]",
        "draft": "[DRAFT_CHECKER]",
    }
    expected_included = {
        "text_only": set(),
        "full_4": {"state", "solver", "sim", "draft"},
        "minus_state": {"solver", "sim", "draft"},
        "minus_solver": {"state", "sim", "draft"},
        "minus_sim": {"state", "solver", "draft"},
        "minus_draft": {"state", "solver", "sim"},
    }

    for snap in snaps:
        audit = snap["leakage_audit"]
        assert audit["contains_target_round_eval_msg"] is False
        assert audit["contains_future_msg"] is False
        assert audit["forbidden_keys_present"] == []
        assert audit["max_msg_round"] <= snap["target_round"]

        dp = {
            "planned_action": "counter",
            "planned_terms": {"summary": "test candidate"},
            "draft_message": "Hold current terms and ask Partner for full priorities before locking.",
        }
        fbs = generate_module_feedbacks(snap, dp)
        assert set(fbs.keys()) == {"state", "solver", "sim", "draft"}

        for br in REPLAY_BRANCHES:
            prompt = build_branch_prompt(br, snap, dp, fbs)
            for mod_key, marker in branch_marker.items():
                if mod_key in expected_included[br]:
                    assert marker in prompt
                else:
                    assert marker not in prompt

    prev = build_replay_preview(root=ROOT_DIR)
    assert prev["cutpoint_count"] == 6
    assert prev["branch_count"] == 6
    assert prev["planned_calls"]["initial_draft_calls"] == 6
    assert prev["planned_calls"]["branch_calls"] == 36
    assert prev["planned_calls"]["total_calls"] == 42
