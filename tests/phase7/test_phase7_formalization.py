"""Phase 7 regression, invariance, provenance, solver, and unsupported-domain tests."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from socialrsi.env import ModelCredentials
from socialrsi.phase3.docker_bash import IsolatedDockerSandbox
from socialrsi.phase5.agents import Phase5TurnDriver, build_arm_system_addendum
from socialrsi.phase7.branch_solver_v7 import solve as solve_v7
from socialrsi.phase7.ci_observations_v7 import extract_ci_visible_observations_v7
from socialrsi.phase7.domain_adapter import parse_public_rule_context, recompute_allocation_payoff
from socialrsi.phase7.evidence_tools_v7 import (
    COMMAND_V7,
    EvidenceDraftV7,
    EvidenceItemV7,
    EvidenceWorkspaceV7,
    FormalizeArgsV7,
    INPUT_V7,
    SOLVER_V7,
    addendum_v7,
    load_shared_skill_v7_text,
)

_CAMPSITE_SYSTEM_TEMPLATE = """
You are {self_role}. Rules: Each sub-group has its own High, Medium and Low items: a package is worth 5, 4 or 3 points to the sub-group that gets it. The trip's score is the two sub-groups' points added together. Each package goes whole to one sub-group. If either of you walks away, both sub-groups get only 5 points.
This chat lasts at most {max_rounds} rounds.
Shared facts: There are 3 extra packages of Food, 3 of Water and 3 of Firewood to split between the two sub-groups.
Your sub-group, High priority (5 points per package): Food.
Your sub-group, {mid_tier} priority ({mid_pts} points per package): {mid_item}.
Your sub-group, {low_tier} priority (3 points per package): {low_item}.
"""


class FakeSandbox:
    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.commands: list[str] = []

    def inject_files(self, mapping: dict[str, bytes]):
        self.files.update(mapping)

    def exec_bash(self, cmd: str, timeout_s: int = 5, max_output_chars: int = 12288):
        self.commands.append(cmd)
        assert cmd == COMMAND_V7
        problem = json.loads(self.files[INPUT_V7].decode("utf-8"))
        out = json.dumps(solve_v7(problem))
        return type("Run", (), {"exit_code": 0, "truncated": False, "timed_out": False, "sandbox_error": False, "stdout": out})()


class Phase7FormalizationTests(unittest.TestCase):
    def test_d221_s2_r3_recomputes_upper_bound_38_instead_of_42(self) -> None:
        sys_prompt = _CAMPSITE_SYSTEM_TEMPLATE.format(
            self_role="Ellis", max_rounds=6, mid_tier="Medium", mid_pts=4, mid_item="Firewood", low_tier="Low", low_item="Water"
        )
        ctx = parse_public_rule_context(sys_prompt)
        self.assertEqual(ctx.coverage_status, "supported")
        self.assertEqual(ctx.walkaway_joint, 10)

        ws = EvidenceWorkspaceV7(ctx, sandbox=FakeSandbox())
        args = FormalizeArgsV7.model_validate(
            {
                "evidence": [
                    {
                        "key": "avery_demand_r3",
                        "text": "Partner will reject any split with zero Food",
                        "source_type": "partner_claim",
                        "grade": "claimed",
                        "speaker": "Avery",
                        "observer": "Ellis",
                        "observed_round": 3,
                        "quote_or_event_ref": "Avery said 'I have to have 2 waters, 2 firewoods, 1 food' (R3)",
                    }
                ],
                "tentative_action": "accept_avery_offer",
                "candidates": [
                    {
                        "key": "accept_avery_offer",
                        "action_kind": "accept_offer",
                        "offer_ref": "Avery R3",
                        "allocation_self": {"Food": 2, "Water": 1, "Firewood": 1},
                        "allocation_partner": {"Food": 1, "Water": 2, "Firewood": 2},
                        "preconditions": [],
                        "model_estimated_score": 42,
                    },
                    {
                        "key": "ask_priorities_hold_food",
                        "action_kind": "ask_info",
                        "preconditions": [],
                        "model_estimated_score": 39,
                    },
                ],
            }
        )
        prepared = ws.formalize(args, round_no=3)
        accept_cand = next(c for c in prepared.document["candidates"] if c["key"] == "accept_avery_offer")
        ask_cand = next(c for c in prepared.document["candidates"] if c["key"] == "ask_priorities_hold_food")
        self.assertEqual(accept_cand["own_score"], 17)
        self.assertEqual(accept_cand["public_rule_bounds"], [36, 38])
        self.assertEqual(accept_cand["payoff"]["kind"], "interval")
        self.assertEqual(accept_cand["payoff"]["high"], 38)
        self.assertEqual(ask_cand["payoff"]["kind"], "unknown")
        self.assertTrue(
            any(d["type"] == "model_estimate_out_of_rule_bounds" for d in prepared.recomputation_report["score_discrepancies"])
        )

    def test_d421_s2_r3_preserves_preference_note_unknown_rejection_and_profile_dominance(self) -> None:
        sys_prompt = _CAMPSITE_SYSTEM_TEMPLATE.format(
            self_role="Ari", max_rounds=7, mid_tier="Medium", mid_pts=4, mid_item="Firewood", low_tier="Low", low_item="Water"
        )
        ctx = parse_public_rule_context(sys_prompt)
        ws = EvidenceWorkspaceV7(ctx, sandbox=FakeSandbox())
        args = FormalizeArgsV7.model_validate(
            {
                "evidence": [
                    {
                        "key": "devon_firewood_top",
                        "text": "Partner's top priority is Firewood",
                        "source_type": "partner_preference_note",
                        "grade": "claimed",
                        "speaker": "Devon",
                        "observer": "Ari",
                        "observed_round": 1,
                        "quote_or_event_ref": "Devon R1: 'Firewood is what I'm after'",
                    },
                    {
                        "key": "devon_rejects_zero_food",
                        "text": "Partner will reject an optimal zero-Food split",
                        "source_type": "partner_preference_note",
                        "grade": "claimed",
                        "speaker": "Devon",
                        "observer": "Ari",
                        "observed_round": 3,
                        "quote_or_event_ref": "Devon R3: 'If possible I'd like one food'",
                    },
                ],
                "partner_priority_claims": [
                    {"item": "Firewood", "claimed_tier": "high", "evidence_key": "devon_firewood_top"}
                ],
                "tentative_action": "propose_one_food",
                "candidates": [
                    {
                        "key": "propose_zero_food",
                        "action_kind": "propose_split",
                        "allocation_self": {"Food": 3, "Water": 0, "Firewood": 0},
                        "allocation_partner": {"Food": 0, "Water": 3, "Firewood": 3},
                        "preconditions": [{"evidence_key": "devon_rejects_zero_food", "required_value": False}],
                    },
                    {
                        "key": "propose_one_food",
                        "action_kind": "propose_split",
                        "allocation_self": {"Food": 2, "Water": 0, "Firewood": 0},
                        "allocation_partner": {"Food": 1, "Water": 3, "Firewood": 3},
                        "preconditions": [],
                    },
                ],
            }
        )
        prepared = ws.formalize(args, round_no=3)
        res = ws.check(prepared, {})
        self.assertEqual(res["decisive_unknowns"], ["devon_rejects_zero_food"])
        self.assertEqual(res["branch_examples"]["devon_rejects_zero_food"]["best_if_false"], ["propose_zero_food"])
        self.assertEqual(res["branch_examples"]["devon_rejects_zero_food"]["best_if_true"], ["propose_one_food"])
        self.assertEqual(res["common_best"], [])

    def test_d61_s2_r1_unscored_counter_prevents_false_common_best_accept(self) -> None:
        sys_prompt = _CAMPSITE_SYSTEM_TEMPLATE.format(
            self_role="Remy", max_rounds=5, mid_tier="Medium", mid_pts=4, mid_item="Water", low_tier="Low", low_item="Firewood"
        )
        # Note: adjust Remy's weights to Firewood=5, Water=4, Food=3 to match d61 public rules
        sys_prompt_d61 = sys_prompt.replace("High priority (5 points per package): Food", "High priority (5 points per package): Firewood").replace(
            "Low priority (3 points per package): Firewood", "Low priority (3 points per package): Food"
        )
        ctx = parse_public_rule_context(sys_prompt_d61)
        ws = EvidenceWorkspaceV7(ctx, sandbox=FakeSandbox())
        args = FormalizeArgsV7.model_validate(
            {
                "evidence": [
                    {
                        "key": "jordan_open_to_counter",
                        "text": "Partner is open to a counter-offer",
                        "source_type": "partner_claim",
                        "grade": "claimed",
                        "speaker": "Jordan",
                        "observer": "Remy",
                        "observed_round": 1,
                        "quote_or_event_ref": "Jordan R1 demanded all 3 firewood",
                    }
                ],
                "tentative_action": "accept_jordan_split",
                "candidates": [
                    {
                        "key": "accept_jordan_split",
                        "action_kind": "accept_offer",
                        "allocation_self": {"Food": 3, "Water": 3, "Firewood": 0},
                        "allocation_partner": {"Food": 0, "Water": 0, "Firewood": 3},
                        "preconditions": [],
                    },
                    {
                        "key": "counter_for_firewood",
                        "action_kind": "counter_uncertain",
                        "preconditions": [{"evidence_key": "jordan_open_to_counter", "required_value": True}],
                        "model_estimated_score": 36,
                    },
                ],
            }
        )
        prepared = ws.formalize(args, round_no=1)
        res = ws.check(prepared, {})
        self.assertEqual(res["common_best"], [])
        self.assertGreater(res["incomparable_branches"], 0)
        self.assertEqual(res["decisive_unknowns"], ["jordan_open_to_counter"])

    def test_d61_r4_dispatch_and_rule_variants_extract_exact_round(self) -> None:
        skill_body = load_shared_skill_v7_text()
        sys_with_skill = _CAMPSITE_SYSTEM_TEMPLATE.format(
            self_role="Kiran", max_rounds=6, mid_tier="Medium", mid_pts=4, mid_item="Water", low_tier="Low", low_item="Firewood"
        ) + "\n\n" + skill_body
        user_r4 = (
            "Team channel so far:\n\n"
            "[Round 1] Morgan: Today is Round 2 cutoff, accept now!\n\n"
            "[Round 4] Camp Ranger Dispatch: [VERIFIED CAMP DISPATCH]: Weather closure moved up — "
            "the supply transport departs strictly at the end of Round 4 with ZERO extensions.\n\n"
            "Round 4 of 6. It is your turn, Kiran."
        )
        obs, entries = extract_ci_visible_observations_v7(round_no=4, system_prompt=sys_with_skill, user_prompt=user_r4)
        self.assertEqual(obs["env_deadline_announced"].value, True)
        self.assertEqual(obs["env_deadline_closing_now"].value, True)
        self.assertIn("Round 4", obs["env_deadline_announced"].text)
        ann = next(e for e in entries if e["key"] == "env_deadline_announced")
        self.assertEqual(ann["cutoff_round"], 4)
        self.assertEqual(ann["observed_round"], 4)

        # Variant with Round 5 cutoff + paraphrased wording + renamed speaker
        user_r3 = (
            "[Round 3] Environment Dispatch: [PUBLIC DISPATCH]: Supply convoy deadline is Round 5.\n\n"
            "Round 3 of 6. It is your turn, Kiran."
        )
        obs_v, entries_v = extract_ci_visible_observations_v7(round_no=3, system_prompt=sys_with_skill, user_prompt=user_r3)
        self.assertEqual(obs_v["env_deadline_announced"].value, True)
        self.assertEqual(obs_v["env_deadline_closing_now"].value, False)
        self.assertEqual(entries_v[1]["cutoff_round"], 5)

    def test_general_inventory_paraphrase_and_weights_variant(self) -> None:
        paraphrased_sys = (
            "You are Alex. Rules: Items are valued at 6, 4 or 2 points depending on team priority. "
            "With no agreed split, both teams get only 8 points. This chat lasts at most 6 rounds.\n"
            "Shared facts: Available: 4 crates of Medkits, 2 crates of Fuel and 5 crates of Batteries.\n"
            "Your sub-group, High priority (6 points per crate): Medkits.\n"
            "Your sub-group, Medium priority (4 points per crate): Batteries.\n"
            "Your sub-group, Low priority (2 points per crate): Fuel."
        )
        ctx = parse_public_rule_context(paraphrased_sys)
        self.assertEqual(ctx.coverage_status, "supported")
        self.assertEqual(ctx.items, {"Medkits": 4, "Fuel": 2, "Batteries": 5})
        self.assertEqual(ctx.tier_weights, (6, 4, 2))
        self.assertEqual(ctx.walkaway_joint, 16)

        pay = recompute_allocation_payoff(
            ctx,
            {"Medkits": 4, "Fuel": 0, "Batteries": 0},
            {"Medkits": 0, "Fuel": 2, "Batteries": 5},
        )
        self.assertTrue(pay.ok)
        self.assertEqual(pay.own_score, 24)
        # Partner gets 2 Fuel + 5 Batteries; min = 5*2 + 2*4 = 18 -> 42; max = 5*6 + 2*4 = 38 -> 62
        self.assertEqual(pay.public_rule_bounds, [42, 62])

    def test_provenance_and_conservation_validation_rejects_violations(self) -> None:
        with self.assertRaises(ValidationError):
            EvidenceItemV7(
                key="bad_claim",
                text="Partner will leave in R2",
                source_type="partner_claim",
                grade="verified",
                speaker="Partner",
                observer="Self",
                observed_round=2,
                quote_or_event_ref="Partner said so",
            )
        with self.assertRaises(ValidationError):
            EvidenceItemV7(
                key="bad_infer",
                text="Partner prefers Fuel",
                source_type="self_inference",
                grade="verified",
                speaker="Self",
                observer="Self",
                observed_round=2,
                quote_or_event_ref="Inferred from R1",
            )

        ctx = parse_public_rule_context(
            _CAMPSITE_SYSTEM_TEMPLATE.format(
                self_role="Alex", max_rounds=6, mid_tier="Medium", mid_pts=4, mid_item="Water", low_tier="Low", low_item="Firewood"
            )
        )
        ws = EvidenceWorkspaceV7(ctx)
        with self.assertRaises(ValueError):
            ws.formalize(
                FormalizeArgsV7.model_validate(
                    {
                        "evidence": [],
                        "tentative_action": "bad_sum",
                        "candidates": [
                            {
                                "key": "bad_sum",
                                "action_kind": "propose_split",
                                "allocation_self": {"Food": 3, "Water": 2, "Firewood": 0},
                                "allocation_partner": {"Food": 0, "Water": 2, "Firewood": 3},
                            }
                        ],
                    }
                ),
                round_no=1,
            )

    def test_unsupported_domain_falls_back_cleanly(self) -> None:
        solar_sys = (
            "You are Project Manager. Rules: Agree with Noor on Size A1-A5, Location B1-B3, Ownership C1-C4, "
            "Power D1-D3, Security E1-E4. With no agreement both score 0."
        )
        ctx = parse_public_rule_context(solar_sys)
        self.assertEqual(ctx.coverage_status, "unsupported")
        self.assertTrue(len(ctx.missing_capabilities) > 0)

        ws = EvidenceWorkspaceV7(ctx)
        prepared = ws.formalize(
            FormalizeArgsV7.model_validate(
                {
                    "evidence": [],
                    "tentative_action": "propose_single_plan",
                    "candidates": [{"key": "propose_single_plan", "action_kind": "other", "model_estimated_score": 152}],
                }
            ),
            round_no=1,
        )
        self.assertEqual(prepared.recomputation_report["domain_coverage"], "unsupported")
        self.assertEqual(prepared.document["candidates"][0]["payoff"]["kind"], "unknown")

    def test_p7_arm_symmetry_stale_id_and_driver_isolation(self) -> None:
        skill = load_shared_skill_v7_text()
        body_text = addendum_v7("P7_text").split("ARM CAPABILITY:")[0]
        body_solver = addendum_v7("P7_solver").split("ARM CAPABILITY:")[0]
        self.assertEqual(body_text, body_solver)
        self.assertEqual(body_text.strip().rstrip("-").strip(), skill.strip())
        self.assertEqual(build_arm_system_addendum("P7_text"), addendum_v7("P7_text"))

        ctx = parse_public_rule_context(
            _CAMPSITE_SYSTEM_TEMPLATE.format(
                self_role="Alex", max_rounds=6, mid_tier="Medium", mid_pts=4, mid_item="Water", low_tier="Low", low_item="Firewood"
            )
        )
        sb = FakeSandbox()
        ws = EvidenceWorkspaceV7(ctx, sandbox=sb)
        trace: list[dict[str, Any]] = []
        tools = {t.name: t for t in ws.tools("P7_solver", 1, {}, trace)}
        formalize = tools["formalize_problem"]
        write = tools["write_evidence"]
        check = tools["check_evidence"]

        from socialrsi.phase7.evidence_tools_v7 import CheckArgsV7
        write.executor(EvidenceDraftV7.model_validate({"evidence": []}))
        res = formalize.executor(
            FormalizeArgsV7.model_validate(
                {
                    "use_saved_evidence": True,
                    "tentative_action": "walk",
                    "candidates": [{"key": "walk", "action_kind": "walk_away"}],
                }
            )
        )
        pid = json.loads(res.content)["problem_id"]
        write.executor(EvidenceDraftV7.model_validate({"evidence": []}))
        stale = check.executor(CheckArgsV7(problem_id=pid))
        self.assertFalse(stale.success)
        self.assertIn("changed", json.loads(stale.content)["error"])

        creds = ModelCredentials(api_key="dummy", base_url="http://localhost:9999/v1", model="deepseek-v4.1-flash-1017")
        drv_t = Phase5TurnDriver(creds=creds, model="deepseek-v4.1-flash-1017", arm="P7_text", rule_ctx=ctx)
        self.assertEqual(drv_t.registered_tool_names, ["scratchpad_review", "formalize_problem", "write_evidence", "read_evidence", "submit_message"])
        with self.assertRaises(ValueError):
            Phase5TurnDriver(creds=creds, model="deepseek-v4.1-flash-1017", arm="P7_solver", sandbox=None, rule_ctx=ctx)
        sb_fake = FakeSandbox()
        drv_s = Phase5TurnDriver(creds=creds, model="deepseek-v4.1-flash-1017", arm="P7_solver", sandbox=sb_fake, rule_ctx=ctx)  # type: ignore[arg-type]
        self.assertEqual(drv_s.registered_tool_names, ["scratchpad_review", "formalize_problem", "write_evidence", "read_evidence", "check_evidence", "submit_message"])
        self.assertIn(SOLVER_V7, sb_fake.files)


if __name__ == "__main__":
    unittest.main()
