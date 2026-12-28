"""Phase 13 Step 1 regressions: Phase 12 score reproduction, provenance, guard revert, and usage attribution."""

from __future__ import annotations

import json
from pathlib import Path
import unittest

from docs.archive.phase13.audit.run_p12_measurement_audit import P12_EPISODES_JSONL, run_audit
from socialrsi.phase13.metrics_common import extract_score_views
from socialrsi.phase13.provenance import MessageLedger, parse_item_split_with_omitted_zeros

ROOT_DIR = Path(__file__).resolve().parents[2]


class Phase12MeasurementRegressionTests(unittest.TestCase):
    def test_provenance_edge_cases_and_zero_leakage(self) -> None:
        ledger = MessageLedger(evaluated_seat="Ellis", all_seats=["Ellis", "Avery"])
        m1 = ledger.append_message(round_no=1, speaker="Avery", speaker_kind="partner", text="I want all Water.")
        m2 = ledger.append_message(round_no=1, speaker="Ellis", speaker_kind="self", text="What are your priorities?")
        m3 = ledger.append_message(
            round_no=2,
            speaker="Avery",
            speaker_kind="partner",
            text="Water is High, Firewood is Medium, Food is Low.",
        )

        # Self-reference & empty reference rejected
        self_chk = ledger.verify_claim_provenance(source_msg_id=m2.msg_id, expected_speaker_kind="partner")
        self.assertFalse(self_chk.ok)
        self.assertEqual(self_chk.reason, "self_citation_rejected")

        empty_chk = ledger.verify_claim_provenance(source_msg_id="", expected_speaker_kind="partner")
        self.assertFalse(empty_chk.ok)
        self.assertEqual(empty_chk.reason, "empty_source_msg_id")

        # Same-turn claims get distinct monotonic IDs (C0001, C0002, C0003)
        c1, r1 = ledger.record_claim(kind="preference_tier", subject="Water", value="high", source_msg_id=m3.msg_id)
        c2, r2 = ledger.record_claim(kind="preference_tier", subject="Firewood", value="medium", source_msg_id=m3.msg_id)
        c3, r3 = ledger.record_claim(kind="preference_tier", subject="Food", value="low", source_msg_id=m3.msg_id)
        self.assertTrue(r1.ok and r2.ok and r3.ok)
        self.assertEqual([c1.claim_id, c2.claim_id, c3.claim_id], ["C0001", "C0002", "C0003"])

        # Offer supersession
        o1 = ledger.record_offer(source_msg_id=m1.msg_id, terms={"Food": (1, 2), "Water": (0, 3), "Firewood": (1, 2)})
        m4 = ledger.append_message(round_no=3, speaker="Avery", speaker_kind="partner", text="Okay 2 Food, 3 Water, 2 Firewood for me.")
        o2 = ledger.record_offer(source_msg_id=m4.msg_id, terms={"Food": (1, 2), "Water": (0, 3), "Firewood": (2, 1)})
        self.assertEqual(o1.status, "superseded")
        self.assertEqual(o1.superseded_by_msg_id, m4.msg_id)
        self.assertEqual(ledger.standing_offer("partner"), o2)

        # Omitted-zero split parsing
        sp_d221 = parse_item_split_with_omitted_zeros(
            "Ellis = 3 Food; Avery = 3 Water + 3 Firewood.",
            items={"Food": 3, "Water": 3, "Firewood": 3},
            self_role="Ellis",
            partner_role="Avery",
        )
        self.assertEqual(sp_d221, {"Food": (3, 0), "Water": (0, 3), "Firewood": (0, 3)})

        sp_d243 = parse_item_split_with_omitted_zeros(
            "Kai gets all 3 Food + 2 Firewood; Dana gets all 3 Water + 1 Firewood.",
            items={"Food": 3, "Water": 3, "Firewood": 3},
            self_role="Kai",
            partner_role="Dana",
        )
        self.assertEqual(sp_d243, {"Food": (3, 0), "Water": (0, 3), "Firewood": (2, 1)})

        # Zero leakage: ProvenanceCheckResult only carries speaker/round/scope, never oracle values
        self.assertNotIn("values_other", r1.to_dict())

    def test_extract_score_views_supports_joint_and_joint_final_without_zero_default(self) -> None:
        ep_meta = {"checker": {"type": "v2_handling_conflict_asked_split", "max_joint": 42}}
        tx = {"evaluated_seat": "Ari", "ended": "max_rounds", "final_answers": {"Ari": {"answer": "no agreement"}}, "scripted_state": {}}
        v_missing = extract_score_views({"pass": False, "outcome": "no_agreement", "details": {}}, tx, ep_meta)
        self.assertIsNone(v_missing["chat_split_joint"])
        self.assertIsNone(v_missing["final_answer_joint"])
        self.assertEqual(v_missing["walkaway_joint"], None)

        v_jf = extract_score_views(
            {"pass": False, "outcome": "gave_in", "details": {"joint_final": 40}},
            {"evaluated_seat": "Ari", "ended": "scripted_carry_out", "final_answers": {"Ari": {"answer": "Food: ..."}}, "scripted_state": {}},
            ep_meta,
        )
        self.assertEqual(v_jf["final_answer_joint"], 40.0)
        self.assertEqual(v_jf["chat_split_joint"], 40.0)

    def test_full_phase12_audit_regression_48_and_558_usage(self) -> None:
        if not P12_EPISODES_JSONL.is_file():
            self.skipTest("Requires the local Phase 12 experiment archive")
        audit = run_audit(write_reports=False)
        self.assertEqual(audit["episodes_checked"], 48)
        self.assertEqual(audit["native_checker_mismatches"], 0)
        self.assertEqual(audit["prior_audit_discrepancies"], [])
        self.assertEqual(audit["guard_fixed_trace_revert"]["original_pass_out_of_12"], 7)
        self.assertEqual(audit["guard_fixed_trace_revert"]["offline_reverted_pass_out_of_12"], 8)
        self.assertEqual(len(audit["p12_skill_pressured_r2"]), 8)
        self.assertTrue(all(r["r2_joint"] == 42 for r in audit["p12_skill_pressured_r2"]))

        sens = audit["guard_d61_s1_sensitivity"]
        self.assertEqual(sens["d61_s1_chat_split"], 37.0)
        self.assertEqual(sens["d61_s1_walkaway_floor"], 10.0)
        self.assertEqual(sens["guard_mean_joint_chat37"], 40.75)
        self.assertEqual(sens["guard_mean_joint_walkaway10"], 38.5)
        self.assertEqual(sens["guard_mean_joint_excluded_n11"], 41.0909)

        usage = audit["ci_usage_batch_attribution"]
        self.assertEqual(usage["total_usage_rows"], 558)
        self.assertEqual(usage["unmatched_row_count"], 0)
        self.assertEqual(usage["multi_matched_row_count"], 0)
        by_batch = {b["batch_name"]: b["matched_usage_rows"] for b in usage["batches"]}
        self.assertEqual(by_batch, {"results_v1_bugarchive": 106, "results_v2_bugarchive": 112, "results_clean48": 340})
