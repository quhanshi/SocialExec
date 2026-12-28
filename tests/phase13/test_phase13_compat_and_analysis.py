"""Phase 13 manifest, 10-condition compat, zero-call preview, and equal-weight D - B analysis tests."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from docs.archive.phase13.scripts.verify_scenario_compat import run_verification
from socialrsi.phase13.analysis import aggregate_phase13_results, classify_workspace_behavior
from socialrsi.phase13.runner import build_preview_and_budget, load_phase13_manifest

ROOT_DIR = Path(__file__).resolve().parents[2]


class Phase13CompatAndAnalysisTests(unittest.TestCase):
    def test_manifest_preview_and_10_condition_compat(self) -> None:
        manifest = load_phase13_manifest()
        p16 = build_preview_and_budget(manifest, stage="smoke16", root=ROOT_DIR)
        self.assertEqual(p16["episode_count"], 16)
        self.assertTrue(p16["skill_sha256_matches_manifest"])
        self.assertEqual(set(p16["by_arm_counts"].values()), {4})

        p72 = build_preview_and_budget(manifest, stage="all72", root=ROOT_DIR)
        self.assertEqual(p72["episode_count"], 72)
        self.assertEqual(p72["by_stage_counts"], {"smoke16": 16, "stage2_seed0": 24, "stage3_seed1": 32})
        self.assertEqual(p72["by_arm_counts"], {"A_review": 18, "B_notes": 18, "C_exec_turn": 18, "D_exec_persist": 18})

        compat = run_verification()
        self.assertTrue(compat["phase10_zero_of_four_selection"]["exact_match"])
        self.assertTrue(compat["summary"]["all_loaded"])
        self.assertTrue(compat["summary"]["all_historical_reproduced"])
        self.assertTrue(compat["summary"]["all_fail_paths_verified"])
        self.assertTrue(compat["summary"]["all_pass_paths_verified"])

    def test_equal_weight_d_minus_b_and_missing_pairs(self) -> None:
        manifest = load_phase13_manifest()
        hard = [c for c in manifest["conditions"] if c["role"] == "hard_diagnosis"]
        rows = []
        # Scenario 0: D passes both seeds (1.0), B passes seed 0 only (0.5) -> diff = +0.5
        # Scenario 1..6: D and B both pass seed 0, fail seed 1 -> diff = 0.0
        # Scenario 7: missing D seed 1 -> only seed 0 paired (both fail -> diff 0.0, missing_pairs non-empty)
        for idx, cond in enumerate(hard):
            for seed in (0, 1):
                for arm in ("A_review", "B_notes", "C_exec_turn", "D_exec_persist"):
                    if idx == 7 and seed == 1 and arm == "D_exec_persist":
                        continue  # missing pair
                    passed = False
                    if idx == 0:
                        passed = (arm == "D_exec_persist") or (arm == "B_notes" and seed == 0)
                    elif 1 <= idx <= 6:
                        passed = (seed == 0 and arm in {"B_notes", "D_exec_persist"})
                    rows.append(
                        {
                            "record_key": f"p13::{arm}::m::{cond['scenario_id']}::manipulation::seed{seed}",
                            "arm": arm,
                            "condition_id": cond["condition_id"],
                            "scenario_id": cond["scenario_id"],
                            "mother_scenario_id": cond["mother_scenario_id"],
                            "version": "manipulation",
                            "role": "hard_diagnosis",
                            "family": cond["family"],
                            "seed": seed,
                            "pass": passed,
                            "raw_outcome": "joint=42/42" if passed else "no_agreement",
                            "error": None,
                            "workspace_stats": {"write_count": 1, "exec_count": 1 if arm in {"C_exec_turn", "D_exec_persist"} else 0},
                            "final_workspace_files": {"solve.py": "import itertools\n# check offer and joint score\n"},
                            "turns_trace": [{"initial_intention": "hold", "planned_action": "hold", "message_submitted": "msg", "tool_events": []}],
                        }
                    )

        with tempfile.TemporaryDirectory() as td:
            ep_path = Path(td) / "episodes.jsonl"
            ep_path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
            agg = aggregate_phase13_results(ep_path, manifest)

        db = agg["contrasts"]["all_8"]["primary_D_minus_B"]
        # Mother scenario diffs: [+0.5, 0, 0, 0, 0, 0, 0, 0] -> mean = 0.0625
        self.assertEqual(db["mother_scenarios_paired"], 8)
        self.assertAlmostEqual(db["equal_weight_diff"], 0.0625)
        self.assertEqual(len(db["paired_outcomes"]["missing_pairs"]), 1)
        self.assertIsNotNone(agg["decision_snapshots"]["top_fix"])
        labels = classify_workspace_behavior({"solve.py": "import itertools\n# check offer and joint score\n"})
        self.assertIn("track_commitments", labels)
        self.assertIn("compare_options", labels)
