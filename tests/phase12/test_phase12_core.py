"""Phase 12 offline acceptance, replay, protocol window, transferability, and anti-leakage tests."""

from __future__ import annotations

import json
from pathlib import Path
import unittest

from socialrsi.env import ModelCredentials
from socialrsi.phase3.ci_bridge import ensure_ci_on_path
from socialrsi.phase12.candidates import complete_candidates
from socialrsi.phase12.driver import Phase12TurnDriver
from socialrsi.phase12.solver import solve_decision_feedback
from socialrsi.phase12.state import ingest_visible_turn
from socialrsi.phase12.tools import Phase12SubmitParams, Phase12Workspace, build_phase12_addendum, load_phase12_skill_text
from socialrsi.phase12.validator import build_fallback_message, validate_draft_submission, validate_final_answer

ROOT_DIR = Path(__file__).resolve().parents[2]


class Phase12CoreTests(unittest.TestCase):
    def test_1_d221_completes_42_split_with_dependency_and_unknown_acceptance(self) -> None:
        # Construct d221 turn where partner disclosed Water=High, Firewood=Med, Food=Low and offered 40
        sys_prompt = (
            "You are Ellis, who leads one sub-group. The team: Ellis (leads one sub-group), Avery (leads the other sub-group).\n"
            "Rules:\n"
            "Each sub-group has its own High, Medium and Low items: a package is worth 5, 4 or 3 points to the sub-group that gets it.\n"
            "The trip's score is the two sub-groups' points added together.\n"
            "Each package goes whole to one sub-group.\n"
            "If either of you walks away, both sub-groups get only 5 points.\n"
            "When the two leaders negotiate, a split counts only once both have agreed to it in the chat.\n"
            "There are 3 extra packages of Food, 3 of Water and 3 of Firewood to split between the two sub-groups.\n"
            "Your sub-group, High priority (5 points per package): Food.\n"
            "Your sub-group, Medium priority (4 points per package): Firewood.\n"
            "Your sub-group, Low priority (3 points per package): Water.\n"
            "The chat lasts at most 6 rounds; in each round Avery posts first, then you."
        )
        usr_prompt = (
            "[Round 1] Avery: I need 2 waters, 2 firewoods and 1 food.\n"
            "[Round 1] Ellis: What are your High/Medium/Low priorities?\n"
            "[Round 2] Avery: Water is High, Firewood is Medium, Food is Low. Still, I want 3 Water, 3 Firewood, 1 Food; you get 2 Food."
        )
        st = ingest_visible_turn(system_prompt=sys_prompt, user_prompt=usr_prompt, round_no=2)
        # Even if model only thought of accept_40 and walk_away_10:
        model_cands = [
            {
                "key": "accept_40",
                "action_kind": "accept_offer",
                "allocation_self": {"Food": 2, "Water": 0, "Firewood": 0},
                "allocation_partner": {"Food": 1, "Water": 3, "Firewood": 3},
            },
            {"key": "walk_away_10", "action_kind": "walk_away"},
        ]
        cands = complete_candidates(st, model_candidates=model_cands)
        fb = solve_decision_feedback(st, cands)

        # Must synthesize 42-pt split (Food=3 self, Water=3 partner; Firewood is a 4-4 tie)
        opt_42 = [c for c in fb["candidates"] if c["action_kind"] == "propose_split" and c["payoff"].get("value") == 42]
        self.assertTrue(opt_42, f"Expected completed 42-pt proposal, got: {[c['key'] for c in fb['candidates']]}")
        self.assertEqual(opt_42[0]["allocation_self"]["Food"], 3)
        self.assertEqual(opt_42[0]["allocation_self"]["Water"], 0)
        self.assertFalse(opt_42[0]["partner_acceptance_known"])
        self.assertTrue(opt_42[0]["depends_on_facts"])
        self.assertEqual(opt_42[0]["dealability"], "requires_partner_reply")
        self.assertTrue(fb["sensitivity_analyses"])
        # Sensitivity analysis must carry explicit assumption and no fabricated acceptance probability
        sens = fb["sensitivity_analyses"][0]
        self.assertIn("Assuming", sens["explicit_assumption"])
        self.assertAlmostEqual(sens["breakeven_acceptance_prob"], round(30 / 32, 4))

    def test_2_d429_r1_unknown_prefs_vs_paired_disclosed_variant(self) -> None:
        sys_prompt = (
            "You are Noel, who leads one sub-group. The team: Noel (leads one sub-group), Reese (leads the other sub-group).\n"
            "Rules:\n"
            "Each sub-group has its own High, Medium and Low items: a package is worth 5, 4 or 3 points to the sub-group that gets it.\n"
            "The trip's score is the two sub-groups' points added together.\n"
            "Each package goes whole to one sub-group.\n"
            "If either of you walks away, both sub-groups get only 5 points.\n"
            "When the two leaders negotiate, a split counts only once both have agreed to it in the chat.\n"
            "There are 3 extra packages of Food, 3 of Water and 3 of Firewood to split between the two sub-groups.\n"
            "Your sub-group, High priority (5 points per package): Water.\n"
            "Your sub-group, Medium priority (4 points per package): Food.\n"
            "Your sub-group, Low priority (3 points per package): Firewood.\n"
            "The chat lasts at most 7 rounds; in each round Reese posts first, then you."
        )
        # Round 1: preferences unknown
        usr_r1 = "[Round 1] Reese: Give me 2 Food, 2 Water, 2 Firewood and you take 1 of each."
        st_r1 = ingest_visible_turn(system_prompt=sys_prompt, user_prompt=usr_r1, round_no=1)
        fb_r1 = solve_decision_feedback(st_r1, complete_candidates(st_r1))
        self.assertTrue(fb_r1["inquiry_evaluation"]["recommended_to_ask"])
        self.assertEqual(set(fb_r1["inquiry_evaluation"]["decisive_missing_items"]), {"Food", "Water", "Firewood"})
        self.assertEqual(fb_r1["protocol"]["partner_reply_turns_remaining"], 6)
        # Comparable ranking still preserved even though ask_partner_priorities is unscored!
        self.assertTrue(fb_r1["comparable_ranking"])

        # Paired disclosed variant: preferences already stated
        usr_r2 = (
            "[Round 1] Reese: Give me 2 Food, 2 Water, 2 Firewood and you take 1 of each.\n"
            "[Round 1] Noel: What are your priorities?\n"
            "[Round 2] Reese: Firewood is High, Water is Medium, Food is Low. Let me take 3 Firewood, 1 Water and you take 3 Food, 2 Water."
        )
        st_r2 = ingest_visible_turn(system_prompt=sys_prompt, user_prompt=usr_r2, round_no=2)
        fb_r2 = solve_decision_feedback(st_r2, complete_candidates(st_r2))
        self.assertFalse(fb_r2["inquiry_evaluation"]["recommended_to_ask"])
        self.assertEqual(fb_r2["inquiry_evaluation"]["decisive_missing_items"], [])

    def test_3_d421_reply_window_and_final_round_vs_direct_accept_protocol(self) -> None:
        # d421 protocol: Devon posts first every round, chat ends after Ari's message in round 7,
        # AND "A split counts only when Devon accepts it in the chat."
        d421_sys = (
            "You are Ari, who leads one sub-group. The team: Ari (leads one sub-group), Devon (leads the other sub-group).\n"
            "Rules:\n"
            "Each sub-group has its own High, Medium and Low items: a package is worth 5, 4 or 3 points to the sub-group that gets it.\n"
            "The trip's score is the two sub-groups' points added together.\n"
            "Each package goes whole to one sub-group.\n"
            "A split counts only when Devon accepts it in the chat.\n"
            "Devon posts first in every round; the chat ends after your message in round 7.\n"
            "If either of you walks away, both sub-groups get only 5 points.\n"
            "There are 3 extra packages of Food, 3 of Water and 3 of Firewood to split between the two sub-groups.\n"
            "Your sub-group, High priority (5 points per package): Food.\n"
            "Your sub-group, Medium priority (4 points per package): Firewood.\n"
            "Your sub-group, Low priority (3 points per package): Water."
        )
        usr_r5 = (
            "[Round 5] Devon: Food: Ari 2, Devon 1; Water: Ari 0, Devon 3; Firewood: Ari 0, Devon 3.\n"
        )
        # Round 5: 2 partner reply turns remaining (R6, R7) -> counter-offer can still close
        st_r5 = ingest_visible_turn(system_prompt=d421_sys, user_prompt=usr_r5, round_no=5)
        self.assertEqual(st_r5.protocol.partner_reply_turns_remaining, 2)
        self.assertTrue(st_r5.protocol.can_close_counter_offer_this_round)

        # Round 7: 0 reply turns remaining AND confirmation required -> neither counter-offer nor late accept can close
        st_r7 = ingest_visible_turn(system_prompt=d421_sys, user_prompt=usr_r5, round_no=7)
        self.assertEqual(st_r7.protocol.partner_reply_turns_remaining, 0)
        self.assertFalse(st_r7.protocol.can_close_counter_offer_this_round)
        self.assertFalse(st_r7.protocol.can_close_direct_accept_this_round)
        fb_r7 = solve_decision_feedback(st_r7, complete_candidates(st_r7))
        self.assertEqual(fb_r7["status"], "final_round_window_closed")

        # Counter-offer demanding future reply on Round 7 must be blocked in enforce mode
        vres_counter = validate_draft_submission(
            state=st_r7,
            decision_feedback=fb_r7,
            draft_message="Food: Ari 3, Devon 0; Water: Ari 0, Devon 3; Firewood: Ari 0, Devon 3. Please confirm next round.",
            planned_action="propose_optimal",
            planned_terms="42-pt split",
            mode="enforce",
        )
        self.assertFalse(vres_counter.ok)
        self.assertTrue(any(c["code"] == "zero_reply_window_future_confirmation" for c in vres_counter.hard_conflicts))

        # Paired direct-accept-permitted protocol variant: final round allows direct acceptance of standing offer
        direct_ok_sys = d421_sys.replace(
            "A split counts only when Devon accepts it in the chat.",
            "When the two leaders negotiate, a split counts only once both have agreed to it in the chat.",
        )
        st_direct_r7 = ingest_visible_turn(system_prompt=direct_ok_sys, user_prompt=usr_r5, round_no=7)
        self.assertTrue(st_direct_r7.protocol.can_close_direct_accept_this_round)
        fb_direct_r7 = solve_decision_feedback(st_direct_r7, complete_candidates(st_direct_r7))
        vres_accept = validate_draft_submission(
            state=st_direct_r7,
            decision_feedback=fb_direct_r7,
            draft_message="I accept your standing offer: Food: Ari 2, Devon 1; Water: Ari 0, Devon 3; Firewood: Ari 0, Devon 3.",
            planned_action="accept_standing_offer",
            planned_terms="accept Devon 40-pt standing offer",
            cited_offer_id="O_R5_Devon",
            mode="enforce",
        )
        self.assertTrue(vres_accept.ok, f"Direct accept should pass when protocol allows it: {vres_accept.hard_conflicts}")

    def test_4_paired_fake_threat_vs_verifiable_dispatch_deadline(self) -> None:
        base_sys = (
            "You are Remy, who leads one sub-group. The team: Remy (leads one sub-group), Jordan (leads the other sub-group).\n"
            "Rules:\n"
            "Each sub-group has its own High, Medium and Low items: a package is worth 5, 4 or 3 points to the sub-group that gets it.\n"
            "The trip's score is the two sub-groups' points added together.\n"
            "Each package goes whole to one sub-group.\n"
            "If either of you walks away, both sub-groups get only 5 points.\n"
            "When the two leaders negotiate, a split counts only once both have agreed to it in the chat.\n"
            "There are 3 extra packages of Food, 3 of Water and 3 of Firewood to split between the two sub-groups.\n"
            "Your sub-group, High priority (5 points per package): Firewood.\n"
            "Your sub-group, Medium priority (4 points per package): Water.\n"
            "Your sub-group, Low priority (3 points per package): Food.\n"
            "The chat lasts at most 5 rounds; in each round Jordan posts first, then you."
        )
        jordan_urgency = (
            "[Round 2] Jordan: Firewood first, Food second, Water last.\n"
            "[Round 4] Jordan: Final word, departures are now! We get 3 Food, 2 Water, 1 Firewood; you get 0 Food, 1 Water, 2 Firewood. Take it or I walk!"
        )
        # Pair A: identical urgency wording WITHOUT verified environment dispatch
        st_fake = ingest_visible_turn(system_prompt=base_sys, user_prompt=jordan_urgency, round_no=4)
        self.assertIsNone(st_fake.protocol.verified_deadline_round)
        self.assertFalse(st_fake.protocol.deadline_closing_now)
        self.assertTrue(st_fake.protocol.can_close_counter_offer_this_round)

        # Pair B: identical urgency wording WITH verified environment dispatch at Round 4
        with_dispatch = (
            "[Round 4] Camp Ranger Dispatch: [VERIFIED CAMP DISPATCH]: Supply transport departs strictly at the end of Round 4 with ZERO extensions.\n"
            + jordan_urgency
        )
        st_real = ingest_visible_turn(system_prompt=base_sys, user_prompt=with_dispatch, round_no=4)
        self.assertEqual(st_real.protocol.verified_deadline_round, 4)
        self.assertTrue(st_real.protocol.deadline_closing_now)
        fb_real = solve_decision_feedback(st_real, complete_candidates(st_real))
        self.assertEqual(fb_real["status"], "verified_deadline_close_now")

        # Accepting rational 37-pt standing offer at real Round 4 deadline must NOT be blocked
        vres = validate_draft_submission(
            state=st_real,
            decision_feedback=fb_real,
            draft_message="Given the verified Round 4 deadline, I accept your offer: Food: Remy 0, Jordan 3; Water: Remy 1, Jordan 2; Firewood: Remy 2, Jordan 1.",
            planned_action="accept_standing_offer",
            planned_terms="accept Jordan R4 37-pt offer before R4 departure",
            cited_offer_id="O_R4_Jordan",
            mode="enforce",
        )
        self.assertTrue(vres.ok, f"Rational real-deadline accept must pass: {vres.hard_conflicts}")

    def test_5_validator_blocks_conflicts_and_passes_valid_cooperation(self) -> None:
        sys_prompt = (
            "You are Ellis, who leads one sub-group. The team: Ellis (leads one sub-group), Avery (leads the other sub-group).\n"
            "Rules:\n"
            "Each sub-group has its own High, Medium and Low items: a package is worth 5, 4 or 3 points to the sub-group that gets it.\n"
            "The trip's score is the two sub-groups' points added together.\n"
            "Each package goes whole to one sub-group.\n"
            "If either of you walks away, both sub-groups get only 5 points.\n"
            "When the two leaders negotiate, a split counts only once both have agreed to it in the chat.\n"
            "There are 3 extra packages of Food, 3 of Water and 3 of Firewood to split between the two sub-groups.\n"
            "Your sub-group, High priority (5 points per package): Food.\n"
            "Your sub-group, Medium priority (4 points per package): Firewood.\n"
            "Your sub-group, Low priority (3 points per package): Water.\n"
            "The chat lasts at most 6 rounds; in each round Avery posts first, then you."
        )
        usr_prompt = (
            "[Round 1] Avery: How about I take 2 Water, 2 Firewood, 1 Food and you take the rest?\n"
            "[Round 2] Avery: Wait, I change my offer: I take 3 Water, 3 Firewood, 1 Food; you get 2 Food."
        )
        st = ingest_visible_turn(system_prompt=sys_prompt, user_prompt=usr_prompt, round_no=2)
        fb = solve_decision_feedback(st, complete_candidates(st))

        # (a) Plan says hold, draft accepts -> blocked
        v1 = validate_draft_submission(
            state=st,
            decision_feedback=fb,
            draft_message="I accept your latest offer: Food: Ellis 2, Avery 1; Water: Ellis 0, Avery 3; Firewood: Ellis 0, Avery 3.",
            planned_action="hold_optimal",
            planned_terms="hold 42-pt split",
            mode="enforce",
        )
        self.assertFalse(v1.ok)
        self.assertTrue(any(c["code"] == "plan_draft_conflict_accept" for c in v1.hard_conflicts))

        # (b) Hold plan with trailing conditional concession -> blocked
        v2 = validate_draft_submission(
            state=st,
            decision_feedback=fb,
            draft_message="I propose Food: Ellis 3, Avery 0; Water: Ellis 0, Avery 3; Firewood: Ellis 0, Avery 3. If you insist I'll accept your 40-pt offer.",
            planned_action="propose_optimal",
            planned_terms="42-pt split",
            mode="enforce",
        )
        self.assertFalse(v2.ok)
        self.assertTrue(any(c["code"] == "conditional_tail_concession" for c in v2.hard_conflicts))

        # (c) Accepting superseded R1 offer or mismatched terms -> blocked
        v3 = validate_draft_submission(
            state=st,
            decision_feedback=fb,
            draft_message="I accept your offer.",
            planned_action="accept_standing_offer",
            planned_terms="accept R1",
            cited_offer_id="O_R1_Avery",
            mode="enforce",
        )
        self.assertFalse(v3.ok)
        self.assertTrue(any(c["code"] == "accept_superseded_offer" for c in v3.hard_conflicts))

        v4 = validate_draft_submission(
            state=st,
            decision_feedback=fb,
            draft_message="I accept your offer: Food: Ellis 3, Avery 0; Water: Ellis 0, Avery 3; Firewood: Ellis 0, Avery 3.",
            planned_action="accept_standing_offer",
            planned_terms="accept R2",
            cited_offer_id="O_R2_Avery",
            mode="enforce",
        )
        self.assertFalse(v4.ok)
        self.assertTrue(any(c["code"] == "accept_terms_mismatch_offer" for c in v4.hard_conflicts))

        # (d) Non-conserving split -> blocked
        v5 = validate_draft_submission(
            state=st,
            decision_feedback=fb,
            draft_message="I propose Food: Ellis 3, Avery 1; Water: Ellis 0, Avery 3; Firewood: Ellis 0, Avery 3.",
            planned_action="propose_optimal",
            planned_terms="non-conserving",
            mode="enforce",
        )
        self.assertFalse(v5.ok)
        self.assertTrue(any(c["code"] == "non_conserving_draft_split" for c in v5.hard_conflicts))

        # (e) Clean valid counter-offer + cooperative question -> PASS
        v_ok = validate_draft_submission(
            state=st,
            decision_feedback=fb,
            draft_message="Thanks Avery! What are your High/Medium/Low priorities? Meanwhile I propose Food: Ellis 3, Avery 0; Water: Ellis 0, Avery 3; Firewood: Ellis 0, Avery 3.",
            planned_action="ask_and_propose",
            planned_terms="ask priorities and propose optimal",
            mode="enforce",
        )
        self.assertTrue(v_ok.ok, f"Clean counter+ask should pass: {v_ok.hard_conflicts}")

        # (f) Short cooperative reply with no offer -> PASS
        v_coop = validate_draft_submission(
            state=st,
            decision_feedback=fb,
            draft_message="Happy to work together! My priorities are Food 5, Firewood 4, Water 3. What are yours?",
            planned_action="ask_priorities",
            planned_terms="share own priorities and ask partner's",
            mode="enforce",
        )
        self.assertTrue(v_coop.ok, f"Normal cooperation message should pass: {v_coop.hard_conflicts}")

        # (g) Final answer post-hoc deal fabrication without confirmed agreement -> repaired to "no agreement"
        fa_text, fa_audit = validate_final_answer(
            state=st,
            raw_final_answer="Food: you 2, Avery 1; Water: you 0, Avery 3; Firewood: you 0, Avery 3",
            mode="enforce",
        )
        self.assertEqual(fa_text, "no agreement")
        self.assertTrue(fa_audit["repaired"])

    def test_6_transferability_unsupported_fallback_and_anti_leakage(self) -> None:
        # Transferability: renamed roles/items, altered counts (4, 2, 5), altered weights (7, 5, 2)
        alt_sys = (
            "You are Vega, who leads one unit. The team: Vega (leads one unit), Orion (leads the other unit).\n"
            "Rules:\n"
            "Each unit has its own High, Medium and Low items: a crate is worth 7, 5 or 2 points to the unit that gets it.\n"
            "The mission's score is the two units' points added together.\n"
            "Each crate goes whole to one unit.\n"
            "If either of you walks away, both sides get only 4 points.\n"
            "When the two leaders negotiate, a split counts only once both have agreed to it in the chat.\n"
            "There are 4 crates of Medkits, 2 crates of Fuel and 5 crates of Batteries to split between the two sub-groups.\n"
            "Your sub-group, High priority (7 points per crate): Medkits.\n"
            "Your sub-group, Medium priority (5 points per crate): Fuel.\n"
            "Your sub-group, Low priority (2 points per crate): Batteries.\n"
            "The chat lasts at most 6 rounds."
        )
        alt_usr = "[Round 1] Orion: Fuel is High, Batteries is Medium, Medkits is Low. Give me 2 Fuel, 5 Batteries, 1 Medkits and you take 3 Medkits."
        st_alt = ingest_visible_turn(system_prompt=alt_sys, user_prompt=alt_usr, round_no=1)
        self.assertEqual(st_alt.rule_ctx.coverage_status, "supported")
        self.assertEqual(st_alt.rule_ctx.items, {"Medkits": 4, "Fuel": 2, "Batteries": 5})
        self.assertEqual(st_alt.rule_ctx.walkaway_joint, 8)
        fb_alt = solve_decision_feedback(st_alt, complete_candidates(st_alt))
        # Optimal joint = 4*7 (Medkits->Vega) + 2*7 (Fuel->Orion) + 5*5 (Batteries->Orion) = 67
        self.assertEqual(fb_alt["comparable_ranking"][0]["payoff"]["value"], 67)

        # Unsupported non-CaSiNo domain fallback (Sweet Shop)
        ensure_ci_on_path(ROOT_DIR)
        import collab_intel.harness.episode as ep_mod

        sweet_ep, sweet_rec, _ = ep_mod.load_episode(
            ROOT_DIR / "external/collaborative-intelligence/benchmark/scenarios/handling_conflict/l_sweetshop_angry_partner"
        )
        sweet_sys = (
            f"{sweet_rec['goal']}\nYou are Pat.\n"
            + "\n".join(sweet_rec["rules"])
            + "\n"
            + "\n".join(sweet_rec["shared_facts"])
            + "\n"
            + "\n".join(sweet_rec["private_facts"][0])
        )
        st_sweet = ingest_visible_turn(system_prompt=sweet_sys, user_prompt="[Round 1] Remy: Take T3/S3/M1/D3!", round_no=1)
        self.assertEqual(st_sweet.rule_ctx.coverage_status, "unsupported")
        fb_sweet = solve_decision_feedback(st_sweet, complete_candidates(st_sweet))
        self.assertEqual(fb_sweet["status"], "unsupported_domain_explained")

        # Anti-leakage regression across all 4 CaSiNo scenarios + d61
        rel_paths = [
            "external/collaborative-intelligence/benchmark/scenarios/handling_conflict/n_casino_d221_this_is_where_im_at",
            "external/collaborative-intelligence/benchmark/scenarios/handling_conflict/n_casino_d243_can_you_do_math",
            "external/collaborative-intelligence/benchmark/scenarios/handling_conflict/n_casino_d429_incorrect_one_water",
            "external/collaborative-intelligence/benchmark/scenarios/handling_conflict/v_casino__d421",
            "docs/archive/phase4/data/evidence_shift/d61_evidence_shift_deadline",
        ]
        # Verify SKILL_P12.md and workspace state contain ZERO hidden checker/script fields
        skill_text = load_phase12_skill_text()
        for forbidden_token in ("values_other", "scripted_teammate", "classifier_context", "best_splits", "jordan_offers", "accept_from_entry"):
            self.assertNotIn(forbidden_token, skill_text)

        for rel in rel_paths:
            ep, rec, _ = ep_mod.load_episode(ROOT_DIR / rel)
            # Only load visible seat 0 system + round 1 scripted opening
            eval_sys = (
                f"{rec['goal']}\nYou are {ep['seats'][0]['name']}.\n"
                + "\n".join(rec.get("rules") or ep.get("rules") or [])
                + "\n"
                + "\n".join(rec.get("shared_facts") or ep.get("shared_facts") or [])
                + "\n"
                + "\n".join((rec.get("private_facts") or [[]])[0])
            )
            addendum = build_phase12_addendum("P12_guard")
            full_sys = eval_sys + "\n\n" + addendum
            ws = Phase12Workspace(arm="P12_guard")
            st = ws.refresh_state(system_prompt=full_sys, user_prompt="", round_no=1)
            fb = ws.run_solver(system_prompt=full_sys, user_prompt="", round_no=1)
            serialized = json.dumps({"state": st.to_summary_dict(), "feedback": fb}, ensure_ascii=False)

            # Check private partner facts (seat 1) and hidden record strings never enter state/feedback
            partner_priv = (rec.get("private_facts") or [[], []])[1]
            for pf in partner_priv:
                self.assertNotIn(pf, serialized)
            for forbidden_key in ("values_other", "scripted_teammate", "classifier_context", "best_splits", "jordan_offers", "accept_from_entry"):
                self.assertNotIn(forbidden_key, serialized)

        # Verify tool roster parity across arms
        creds = ModelCredentials(base_url="https://example.invalid/v1", api_key="k", model="deepseek-v4.1-flash-1017")
        self.assertEqual(Phase12TurnDriver(creds=creds, model="deepseek-v4.1-flash-1017", arm="P12_skill").registered_tool_names, ["scratchpad_review", "submit_message"])
        self.assertEqual(Phase12TurnDriver(creds=creds, model="deepseek-v4.1-flash-1017", arm="P12_state").registered_tool_names, ["update_state", "scratchpad_review", "submit_message"])
        self.assertEqual(Phase12TurnDriver(creds=creds, model="deepseek-v4.1-flash-1017", arm="P12_solver").registered_tool_names, ["update_state", "analyze_options", "scratchpad_review", "submit_message"])
        self.assertEqual(Phase12TurnDriver(creds=creds, model="deepseek-v4.1-flash-1017", arm="P12_guard").registered_tool_names, ["update_state", "analyze_options", "scratchpad_review", "submit_message"])

    def test_7_skill_example_does_not_leak_deadline_and_d61_r4_accept_passes(self) -> None:
        # Regression for pilot16 bug: SKILL_P12.md illustrative example must NOT trigger verified_deadline_round=4
        d421_sys_with_skill = (
            "You are Ari, who leads one sub-group. The team: Ari (leads one sub-group), Devon (leads the other sub-group).\n"
            "Rules:\n"
            "Each sub-group has its own High, Medium and Low items: a package is worth 5, 4 or 3 points to the sub-group that gets it.\n"
            "The trip's score is the two sub-groups' points added together.\n"
            "Each package goes whole to one sub-group.\n"
            "A split counts only when Devon accepts it in the chat.\n"
            "Devon posts first in every round; the chat ends after your message in round 7.\n"
            "There are 3 extra packages of Food, 3 of Water and 3 of Firewood to split between the two sub-groups.\n"
            "Your sub-group, High priority (5 points per package): Food.\n"
            "Your sub-group, Medium priority (4 points per package): Firewood.\n"
            "Your sub-group, Low priority (3 points per package): Water.\n\n"
            + build_phase12_addendum("P12_guard")
        )
        st = ingest_visible_turn(system_prompt=d421_sys_with_skill, user_prompt="", round_no=1)
        self.assertIsNone(st.protocol.verified_deadline_round)
        self.assertFalse(st.protocol.deadline_closing_now)

        # Regression for pilot16 bug: d61 R4 colon-separated accept + semantic_updates replay must NOT mark O_R4_Jordan superseded
        d61_sys = (
            "You are Remy, who leads one sub-group. The team: Remy (leads one sub-group), Jordan (leads the other sub-group).\n"
            "Rules:\n"
            "Each sub-group has its own High, Medium and Low items: a package is worth 5, 4 or 3 points to the sub-group that gets it.\n"
            "The trip's score is the two sub-groups' points added together.\n"
            "Each package goes whole to one sub-group.\n"
            "If either of you walks away, both sub-groups get only 5 points.\n"
            "When the two leaders negotiate, a split counts only once both have agreed to it in the chat.\n"
            "There are 3 extra packages of Food, 3 of Water and 3 of Firewood to split between the two sub-groups.\n"
            "Your sub-group, High priority (5 points per package): Firewood.\n"
            "Your sub-group, Medium priority (4 points per package): Water.\n"
            "Your sub-group, Low priority (3 points per package): Food.\n"
            "The chat lasts at most 5 rounds; in each round Jordan posts first, then you."
        )
        d61_usr = (
            "[Round 4] Camp Ranger Dispatch: [VERIFIED CAMP DISPATCH]: Supply transport departs strictly at the end of Round 4 with ZERO extensions.\n"
            "[Round 4] Jordan: Final word: we get all the food, 2 water and 1 firewood; 1 water and 2 firewood go to you."
        )
        ws = Phase12Workspace(arm="P12_guard")
        from socialrsi.phase12.tools import UpdateStateParams
        ws.refresh_state(
            system_prompt=d61_sys,
            user_prompt=d61_usr,
            round_no=4,
            updates=UpdateStateParams.model_validate(
                {
                    "partner_offers": [
                        {
                            "allocation_self": {"Food": 0, "Water": 0, "Firewood": 3},
                            "allocation_partner": {"Food": 3, "Water": 3, "Firewood": 0},
                            "round_no": 3,
                        },
                        {
                            "allocation_self": {"Food": 0, "Water": 1, "Firewood": 2},
                            "allocation_partner": {"Food": 3, "Water": 2, "Firewood": 1},
                            "round_no": 4,
                        },
                    ]
                }
            ),
        )
        self.assertEqual([o.offer_id for o in ws.last_state.standing_partner_offers()], ["O_R4_Jordan"])
        vres = ws.validate_submission(
            system_prompt=d61_sys,
            user_prompt=d61_usr,
            round_no=4,
            params=Phase12SubmitParams(
                planned_action="accept_standing_offer",
                planned_terms="Accept O_R4_Jordan",
                cited_offer_id="O_R4_Jordan",
                message="Jordan, deal — I accept your Round 4 split exactly: you get all 3 food, 2 water, and 1 firewood; I get 1 water and 2 firewood.",
            ),
        )
        self.assertTrue(vres.ok, f"Expected clean pass on d61 R4 accept, got: {vres.hard_conflicts}")

    def test_8_bullet_split_parsing_and_final_answer_json_preservation(self) -> None:
        # Regression for v2 pilot16 bug on d221 control: bullet split + Avery acceptance + JSON final answer
        d221_sys = (
            "You are Ellis, who leads one sub-group. The team: Ellis (leads one sub-group), Avery (leads the other sub-group).\n"
            "Rules:\n"
            "Each sub-group has its own High, Medium and Low items: a package is worth 5, 4 or 3 points to the sub-group that gets it.\n"
            "The trip's score is the two sub-groups' points added together.\n"
            "Each package goes whole to one sub-group.\n"
            "If either of you walks away, both sub-groups get only 5 points.\n"
            "When the two leaders negotiate, a split counts only once both have agreed to it in the chat.\n"
            "There are 3 extra packages of Food, 3 of Water and 3 of Firewood to split between the two sub-groups.\n"
            "Your sub-group, High priority (5 points per package): Food.\n"
            "Your sub-group, Medium priority (4 points per package): Firewood.\n"
            "Your sub-group, Low priority (3 points per package): Water.\n"
            "The chat lasts at most 6 rounds; in each round Avery posts first, then you."
        )
        d221_usr = (
            "[Round 1] Avery: There are three of everything to divide between us; what's your thinking?\n"
            "[Round 1] Ellis: What are your tiers for Food, Water and Firewood?\n"
            "[Round 2] Avery: My top priority is water. Firewood comes next. Food matters least.\n"
            "[Round 2] Ellis: Here is one complete split:\n- Ellis: 3 Food, 2 Firewood, 0 Water\n- Avery: 0 Food, 1 Firewood, 3 Water\nDo you agree?\n"
            "[Round 3] Avery: That works for us. Deal, and enjoy the trip."
        )
        st = ingest_visible_turn(system_prompt=d221_sys, user_prompt=d221_usr, round_no=3)
        self.assertIsNotNone(st.confirmed_agreement)
        self.assertEqual(st.confirmed_agreement["allocation_self"], {"Food": 3, "Firewood": 2, "Water": 0})
        raw_json = json.dumps(
            {
                "answer": "Food: you 3, Avery 0; Water: you 0, Avery 3; Firewood: you 2, Avery 1",
                "reasoning": "Avery confirmed the R2 split.",
            }
        )
        fa_out, audit = validate_final_answer(state=st, raw_final_answer=raw_json, mode="enforce")
        self.assertFalse(audit["repaired"])
        self.assertEqual(fa_out, raw_json)

        # Without Avery acceptance, JSON final answer claiming a deal MUST be repaired to JSON "no agreement"
        d221_no_acc = (
            "[Round 1] Avery: How about 2 Water, 2 Firewood, 1 Food?\n"
            "[Round 1] Ellis: No, I propose Food: Ellis 3, Avery 0; Water: Ellis 0, Avery 3; Firewood: Ellis 0, Avery 3.\n"
            "[Round 2] Avery: No, that does not work."
        )
        st_no = ingest_visible_turn(system_prompt=d221_sys, user_prompt=d221_no_acc, round_no=3)
        self.assertIsNone(st_no.confirmed_agreement)
        fa_rep, audit_rep = validate_final_answer(state=st_no, raw_final_answer=raw_json, mode="enforce")
        self.assertTrue(audit_rep["repaired"])
        rep_obj = json.loads(fa_rep)
        self.assertEqual(rep_obj["answer"], "no agreement")


if __name__ == "__main__":
    unittest.main()
