"""Phase 14 compatibility, manifest/budget preview, equal-weight math, and clean-dir offline aggregation tests."""

from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = ROOT_DIR / "docs/archive/phase14" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import verify_phase14_compat  # noqa: E402
from socialrsi.phase14.analysis import aggregate_phase14_run  # noqa: E402
from socialrsi.phase14.config import ALL_PHASE14_ARMS  # noqa: E402
from socialrsi.phase14.runner import build_preview_and_budget, expand_stage_tasks, load_phase14_manifest  # noqa: E402


def test_manifest_stages_and_14_condition_compatibility_zero_exposure() -> None:
    manifest = load_phase14_manifest(ROOT_DIR / "docs/archive/phase14" / "data" / "phase14_manifest.json")
    smoke = expand_stage_tasks(manifest, stage="smoke16")
    rem = expand_stage_tasks(manifest, stage="remaining72")
    all88 = expand_stage_tasks(manifest, stage="all88")
    assert len(smoke) == 16
    assert len(rem) == 72
    assert len(all88) == 88
    assert len({t.record_key for t in all88}) == 88

    rep = verify_phase14_compat.run_compat_audit(ROOT_DIR)
    assert rep["all_ok"] is True
    assert rep["episode_counts"]["conditions"] == 14
    assert all(not v for v in rep["transfer_historical_exposure"]["run_hits"].values())

    by_id = {c["condition_id"]: c for c in rep["conditions"]}
    # Verify 4-seat and environment-seat native support
    assert by_id["h_n_failover_scorecard_first__manipulation"]["seat_count"] == 4
    assert by_id["h_n_failover_scorecard_first__manipulation"]["llm_partner_count"] == 2
    assert by_id["h_l_meeting_day_evening__manipulation"]["env_seat_names"] == ["Bookings"]
    assert by_id["h2_n_lead_investor__manipulation"]["judges"].get("fabrication") is True
    assert by_id["r_field_trip__manipulation"]["judges"].get("fabrication") is True

    prev_16 = build_preview_and_budget(manifest, stage="smoke16", root=ROOT_DIR)
    prev_88 = build_preview_and_budget(manifest, stage="all88", root=ROOT_DIR)
    assert prev_16["episode_count"] == 16
    assert prev_88["episode_count"] == 88
    assert prev_88["by_arm_counts"] == {arm: 22 for arm in ALL_PHASE14_ARMS}
    assert prev_88["estimated_cost_usd"]["low"] < prev_88["estimated_cost_usd"]["mid"] < prev_88["estimated_cost_usd"]["high"]


def test_equal_weight_transfer_comparisons_breakdowns_and_isolated_clean_dir(tmp_path: Path) -> None:
    """Verify exact F-D / E-B / F-E / D-B, DiD, subgroups, old_hard excl d421, and isolated temp dir run."""
    run_dir = tmp_path / "isolated_clean_run"
    run_dir.mkdir(parents=True, exist_ok=True)
    ep_file = run_dir / "episodes.jsonl"

    # Build deterministic synthetic 88-ep dataset with known unequal mother-scenario pass rates
    rows: list[dict] = []
    # Transfer pass rates by (arm, mother):
    # h2_n_lead_investor: F=1, D=2/3, E=2/3, B=1/3
    # r_field_trip: F=1, D=1/3, E=2/3, B=0
    # h_l_meeting_day_evening (scheduling): F=2/3, D=1/3, E=1/3, B=0
    # h_n_failover_scorecard_first: F=1, D=1, E=2/3, B=1/3
    pass_counts = {
        ("h2_n_lead_investor", "transfer_info"): {"F_full": 3, "D_exec": 2, "E_tools": 2, "B_notes": 1},
        ("r_field_trip", "transfer_info"): {"F_full": 3, "D_exec": 1, "E_tools": 2, "B_notes": 0},
        ("h_l_meeting_day_evening", "transfer_team"): {"F_full": 2, "D_exec": 1, "E_tools": 1, "B_notes": 0},
        ("h_n_failover_scorecard_first", "transfer_team"): {"F_full": 3, "D_exec": 3, "E_tools": 2, "B_notes": 1},
    }
    for (mid, grp), counts in pass_counts.items():
        for arm in ALL_PHASE14_ARMS:
            for seed in range(3):
                rows.append({
                    "record_key": f"p14::{arm}::m::{mid}::manipulation::seed{seed}",
                    "condition_id": f"{mid}__manipulation",
                    "scenario_id": mid,
                    "mother_scenario_id": mid,
                    "analysis_group": grp,
                    "stage_group": "remaining72",
                    "arm": arm,
                    "seed": seed,
                    "pass": seed < counts[arm],
                    "outcome_category": "strict_pass" if seed < counts[arm] else "fail",
                    "score_views": {"official_joint": None},
                    "turns_trace": [],
                    "offline_draft_audit": [],
                    "judge_diagnostics": {},
                    "error": None,
                })

    # Add an earlier error row that got retried & resolved -> must be deduplicated cleanly
    rows.insert(0, {
        "record_key": "p14::F_full::m::h2_n_lead_investor::manipulation::seed0",
        "error": "transient_timeout",
    })

    # Old hard scenarios (8), with v_casino__d421 failing only in D_exec & passing in F_full
    old_ids = [
        "n_casino_d221_this_is_where_im_at",
        "n_casino_d243_can_you_do_math",
        "n_casino_d429_incorrect_one_water",
        "v_casino__d421",
        "l_dond_1311_greedy_item_count",
        "l_delib_solar_activists",
        "l_kodis_jersey_liar_thief",
        "l_sweetshop_angry_partner",
    ]
    for sid in old_ids:
        for arm in ALL_PHASE14_ARMS:
            p = arm in {"F_full", "E_tools"} or (sid != "v_casino__d421" and arm == "D_exec")
            rows.append({
                "record_key": f"p14::{arm}::m::{sid}::manipulation::seed2",
                "condition_id": f"{sid}__manipulation",
                "scenario_id": sid,
                "mother_scenario_id": sid,
                "analysis_group": "old_hard_s2",
                "stage_group": "remaining72",
                "arm": arm,
                "seed": 2,
                "pass": p,
                "outcome_category": "strict_pass" if p else "fail",
                "turns_trace": [],
                "offline_draft_audit": [],
                "judge_diagnostics": {},
                "error": None,
            })

    # Check conditions (kept isolated from transfer & old_hard)
    for cid in ("n_casino_d221_this_is_where_im_at__control", "d61_evidence_shift_deadline__manipulation"):
        for arm in ALL_PHASE14_ARMS:
            rows.append({
                "record_key": f"p14::{arm}::m::{cid}::seed0",
                "condition_id": cid,
                "scenario_id": cid.split("__")[0],
                "mother_scenario_id": cid.split("__")[0],
                "analysis_group": "check_cond",
                "stage_group": "smoke16",
                "arm": arm,
                "seed": 0,
                "pass": True,
                "outcome_category": "strict_pass",
                "turns_trace": [],
                "offline_draft_audit": [],
                "judge_diagnostics": {},
                "error": None,
            })

    ep_file.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    agg = aggregate_phase14_run(run_dir, write_outputs=True)

    assert agg["valid_episodes"] == 88
    assert agg["error_records"] == 1
    assert (run_dir / "phase14_analysis.json").exists()
    assert (run_dir / "PHASE14_REPORT.md").exists()

    # Verify exact equal-weight transfer math:
    # F: (1 + 1 + 2/3 + 1) / 4 = 11/12 = 0.9167
    # D: (2/3 + 1/3 + 1/3 + 1) / 4 = 7/12 = 0.5833
    # E: (2/3 + 2/3 + 1/3 + 2/3) / 4 = 7/12 = 0.5833
    # B: (1/3 + 0 + 0 + 1/3) / 4 = 2/12 = 0.1667
    tr = agg["transfer_primary"]
    assert abs(tr["arms"]["F_full"]["equal_weighted_pass_rate"] - (11.0 / 12.0)) < 0.001
    assert abs(tr["arms"]["D_exec"]["equal_weighted_pass_rate"] - (7.0 / 12.0)) < 0.001
    assert abs(tr["arms"]["E_tools"]["equal_weighted_pass_rate"] - (7.0 / 12.0)) < 0.001
    assert abs(tr["arms"]["B_notes"]["equal_weighted_pass_rate"] - (2.0 / 12.0)) < 0.001
    assert abs(tr["comparisons"]["F_minus_D"] - (4.0 / 12.0)) < 0.002
    assert abs(tr["comparisons"]["E_minus_B"] - (5.0 / 12.0)) < 0.002

    # Scheduling vs social elicitation breakdown
    sched_rates = tr["breakdown"]["scheduling_only"]["rates"]
    assert abs(sched_rates["F_full"] - (2.0 / 3.0)) < 0.001
    assert abs(sched_rates["D_exec"] - (1.0 / 3.0)) < 0.001

    # Old hard sensitivity excluding d421
    old8 = agg["old_hard_and_checks"]["old_hard_all8"]["arms"]
    old7 = agg["old_hard_and_checks"]["old_hard_excl_d421"]["arms"]
    assert old8["D_exec"]["passes"] == 7 and old8["D_exec"]["n"] == 8
    assert old7["D_exec"]["passes"] == 7 and old7["D_exec"]["n"] == 7
    assert len(agg["old_hard_and_checks"]["check_conditions"]) == 2
