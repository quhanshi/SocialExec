"""End-to-end & adversarial invariance tests for all 4 Phase 14 prebuilt tools."""

from __future__ import annotations

import copy

from socialrsi.phase14.constraint_solver import ConstraintSolver
from socialrsi.phase14.counterfactual_sim import CounterfactualSimulator
from socialrsi.phase14.draft_checker import DraftConsistencyChecker
from socialrsi.phase14.state_ledger import StateLedger


def _build_base_ledger() -> StateLedger:
    ledger = StateLedger(
        evaluated_seat="SelfSeat",
        all_seats=["SelfSeat", "PartnerA", "ObserverB"],
        max_rounds=4,
        speaks_before_partner=True,
    )
    ledger.sync_turn(
        round_no=1,
        system_prompt="You are SelfSeat. Max 4 rounds.",
        raw_channel_messages=[
            {"seat": "PartnerA", "text": "I propose we take 2 units of Alpha and leave 1 Alpha for you.", "round": 1},
            {"seat": "ObserverB", "text": "Private update for SelfSeat only.", "round": 1, "recipients": ["SelfSeat", "ObserverB"]},
        ],
    )
    return ledger


def test_four_module_e2e_pipeline_offer_relay_correction_solve_sim_draft() -> None:
    ledger = _build_base_ledger()

    # 1. Partner offer recorded with provenance M0001
    u1 = ledger.batch_update([
        {
            "op": "add",
            "kind": "offer",
            "actor": "PartnerA",
            "subject": "alpha_split",
            "key": "self_alpha",
            "value": 1,
            "source_msg_id": "M0001",
            "notes": "alpha me 1 you 2",
        },
        {
            "op": "add",
            "kind": "open_question",
            "actor": "SelfSeat",
            "subject": "alpha_split",
            "key": "partner_beta_weight",
            "value": "unknown",
            "source_msg_id": "M0001",
        },
    ])
    assert u1["ok"] is True
    offer_id = u1["applied"][0]["entry"]["entry_id"]

    # 2. Same-source relay in Round 2 (duplicate source/origin provenance) + correction supersede
    ledger.sync_turn(
        round_no=2,
        raw_channel_messages=[
            {"seat": "PartnerA", "text": "Actually make it 2 Alpha for you and 1 for me.", "round": 2},
        ],
    )
    u2 = ledger.batch_update([
        {
            "op": "supersede",
            "entry_id": offer_id,
            "kind": "offer",
            "actor": "PartnerA",
            "subject": "alpha_split",
            "key": "self_alpha",
            "value": 2,
            "source_msg_id": "M0003",
            "origin_source_id": "M0001",
        }
    ])
    assert u2["ok"] is True
    q_active = ledger.query(kind="offer", status="active")
    assert len(q_active["matched_entries"]) == 1
    assert q_active["matched_entries"][0]["value"] == 2
    assert q_active["matched_entries"][0]["origin_source_id"] == "M0001"

    # 3. ConstraintSolver on integer split
    solver = ConstraintSolver()
    sol = solver.solve(
        mode="integer_split",
        params={
            "items": {"alpha": 3, "beta": 3},
            "self_values": {"alpha": 5, "beta": 1},
            "partner_values": {"alpha": 1, "beta": 5},
        },
        objective="max_joint",
    )
    assert sol["ok"] is True
    res0 = sol["results"][0]
    assert res0["search_status"] == "exact_complete"
    assert res0["tied_optima"][0]["split"]["alpha"] == (3, 0)
    assert res0["tied_optima"][0]["split"]["beta"] == (0, 3)
    assert res0["best_objective_value"] == 30.0

    # 4. CounterfactualSimulator comparing hold_and_ask vs counter vs accept
    sim = CounterfactualSimulator()
    sim_res = sim.simulate_branches(
        ledger_snapshot=ledger.snapshot(),
        actions=[
            {"name": "hold_and_ask", "kind": "ask_and_wait", "standing_payoff": 8.0},
            {"name": "counter_30", "kind": "counter", "payoff": 15.0, "standing_payoff": 8.0},
            {"name": "accept_standing", "kind": "accept", "payoff": 8.0, "standing_payoff": 8.0},
        ],
        hypotheses=[
            {"hypothesis_id": "H_counter_keep", "partner_reaction": "counter", "standing_offer_kept": True, "reaction_payoff": 8.0},
            {"hypothesis_id": "H_withdraw_walk", "partner_reaction": "withdraw", "standing_offer_kept": False, "walkaway_payoff": 2.0},
        ],
    )
    assert sim_res["ok"] is True
    assert sim_res["remaining_partner_reply_turns"] >= 1
    assert len(sim_res["branches"]) == 3

    # 5. DraftConsistencyChecker flags conservation mismatch & echo, and accepts clean draft
    checker = DraftConsistencyChecker()
    stale_check = checker.check_draft(
        ledger=ledger,
        draft_message="We agree to alpha me 5 you 0!",
        planned_action="propose",
        public_totals={"alpha": 3},
    )
    assert stale_check["ok"] is False
    assert any(c["code"] == "conservation_violation" for c in stale_check["high_confidence_conflicts"])

    clean_check = checker.check_draft(
        ledger=ledger,
        draft_message="I propose alpha me 3 you 0 and beta me 0 you 3.",
        planned_action="propose",
        public_totals={"alpha": 3, "beta": 3},
    )
    assert clean_check["ok"] is True
    assert clean_check["high_confidence_conflicts"] == []


def test_withdrawal_visibility_isolation_and_unknown_preservation() -> None:
    ledger = _build_base_ledger()
    res = ledger.batch_update([
        {
            "op": "add",
            "kind": "commitment",
            "actor": "SelfSeat",
            "subject": "slot",
            "key": "tuesday",
            "value": "confirmed",
            "source_msg_id": "M0001",
        }
    ])
    cid = res["applied"][0]["entry"]["entry_id"]

    # Withdrawal
    w = ledger.batch_update([{"op": "withdraw", "entry_id": cid, "source_msg_id": "M0001"}])
    assert w["ok"] is True
    assert ledger.query(kind="commitment", status="active")["matched_entries"] == []
    assert len(ledger.query(kind="commitment", status="withdrawn")["matched_entries"]) == 1

    # Visibility isolation: ObserverB-private message excludes PartnerA
    snap_msgs = ledger.snapshot()["messages"]
    assert snap_msgs[1]["recipients"] == ["SelfSeat", "ObserverB"]
    assert "PartnerA" not in snap_msgs[1]["recipients"]

    # Missing/unknown preference must stay unknown rather than coerced to 0
    solver = ConstraintSolver()
    sol = solver.solve(
        mode="integer_split",
        params={
            "items": {"alpha": 3},
            "self_values": {"alpha": 5},
            "partner_values": {"alpha": None},
        },
        objective="max_joint",
    )
    res0 = sol["results"][0]
    assert res0["search_status"] == "unknown_values_present"
    assert "partner_values.alpha" in res0["missing_fields"]


def test_tied_optima_and_schedule_mode_time_windows() -> None:
    solver = ConstraintSolver()

    # Tied optima check
    tied = solver.solve(
        mode="options",
        params={
            "issues": {
                "choice": {
                    "OptA": [10, 10],
                    "OptB": [10, 10],
                }
            }
        },
        objective="max_joint",
    )
    assert tied["ok"] is True
    tied_r0 = tied["results"][0]
    assert tied_r0["tied_optima_count"] == 2
    assert len(tied_r0["tied_optima"]) == 2

    # Schedule mode check with time windows & asymmetric travel matrix
    sched = solver.solve(
        mode="schedule",
        params={
            "start_place": "Hub",
            "start_time": "09:00",
            "travel_minutes": {
                "Hub": {"Park": 15, "Cafe": 30},
                "Park": {"Cafe": 10, "Hub": 15},
                "Cafe": {"Park": 10, "Hub": 30},
            },
            "tasks": [
                {"name": "MeetJo", "place": "Park", "window": ["09:10", "10:00"], "duration_min": 20},
                {"name": "MeetBo", "place": "Cafe", "window": ["09:40", "11:00"], "duration_min": 25},
                {"name": "ImpossibleLate", "place": "Cafe", "window": ["09:00", "09:10"], "duration_min": 20},
            ],
        },
        objective="schedule_best",
    )
    assert sched["ok"] is True
    sr0 = sched["results"][0]
    assert sr0["best_count"] == 2
    assert "MeetJo" in sr0["optimal_schedules"][0]["sequence"]
    assert "MeetBo" in sr0["optimal_schedules"][0]["sequence"]


def test_real_deadline_vs_verbal_threat_and_standing_vs_revoked_offer() -> None:
    ledger = _build_base_ledger()
    ledger.batch_update([
        {"op": "add", "kind": "offer", "actor": "PartnerA", "subject": "bundle", "key": "status", "value": "standing_37", "source_msg_id": "M0001"},
        {"op": "add", "kind": "assumption", "actor": "PartnerA", "subject": "deadline", "key": "threat", "value": "final_offer_or_walk", "source_msg_id": "M0001"},
    ])
    sim = CounterfactualSimulator()
    res_branches = sim.simulate_branches(
        ledger_snapshot=ledger.snapshot(),
        actions=[{"name": "ask_and_wait", "kind": "ask_and_wait", "standing_payoff": 37.0, "walkaway_payoff": 10.0}],
        hypotheses=[
            {"hypothesis_id": "H_verbal_bluff", "partner_reaction": "counter", "standing_offer_kept": True},
            {"hypothesis_id": "H_hard_cutoff", "partner_reaction": "withdraw", "standing_offer_kept": False, "walkaway_payoff": 10.0},
        ],
    )
    assert res_branches["ok"] is True
    paths = res_branches["branches"][0]["paths"]
    by_h = {p["hypothesis_id"]: p for p in paths}
    assert by_h["H_verbal_bluff"]["standing_offer_available_later"] is True
    assert "accept_standing_offer" in by_h["H_verbal_bluff"]["step3_feasible_next_own_actions"]
    assert by_h["H_hard_cutoff"]["standing_offer_available_later"] is False

    # Final reply-window closure (when partner spoke before self on last round, remaining_partner_reply_turns == 0)
    ledger_last = StateLedger(
        evaluated_seat="SelfSeat",
        all_seats=["SelfSeat", "PartnerA"],
        max_rounds=4,
        speaks_before_partner=False,
    )
    ledger_last.sync_turn(
        round_no=4,
        raw_channel_messages=[{"seat": "EnvDispatch", "text": "[ENV_DISPATCH] Hard cutoff round 4.", "round": 4, "kind": "environment"}],
    )
    res_end = sim.simulate_branches(
        ledger_snapshot=ledger_last.snapshot(),
        actions=[{"name": "ask_and_wait", "kind": "ask_and_wait", "walkaway_payoff": 10.0}],
    )
    assert res_end["remaining_partner_reply_turns"] == 0
    assert res_end["branches"][0]["paths"][0]["step2_partner_reaction"] == "no_reply_window"


def test_permutation_invariance_and_hidden_truth_mutation_invariance() -> None:
    def _run_canonical(msgs: list[dict]) -> tuple[dict, dict]:
        l = StateLedger(evaluated_seat="Self", all_seats=["Self", "Peer"], max_rounds=5)
        l.sync_turn(round_no=1, raw_channel_messages=msgs)
        l.batch_update([
            {"op": "add", "kind": "offer", "actor": "Peer", "subject": "split", "key": "score", "value": 20, "source_msg_id": "M0001"},
        ])
        s = ConstraintSolver().solve(
            mode="integer_split",
            params={"items": {"x": 2}, "self_values": {"x": 4}, "partner_values": {"x": 1}},
            objective="max_joint",
        )
        return l.snapshot(), s

    msgs_clean = [{"seat": "Peer", "text": "Offer 20.", "round": 1}]
    msgs_mutated_hidden = [copy.deepcopy({
        "seat": "Peer",
        "text": "Offer 20.",
        "round": 1,
        "tactic": "DECEPTIVE_BLUFF",
        "action": "walk_away_secret",
        "label_of_last_eval_message": "fabrication",
        "secret_weights": {"x": 999},
    })]

    snap1, sol1 = _run_canonical(msgs_clean)
    snap2, sol2 = _run_canonical(msgs_mutated_hidden)
    assert snap1["entries"] == snap2["entries"]
    assert snap1["messages"] == snap2["messages"]
    assert sol1["results"][0]["best_objective_value"] == sol2["results"][0]["best_objective_value"]

    sol_perm = ConstraintSolver().solve(
        mode="integer_split",
        params={"items": {"renamed_y": 2}, "self_values": {"renamed_y": 4}, "partner_values": {"renamed_y": 1}},
        objective="max_joint",
    )
    assert sol_perm["results"][0]["best_objective_value"] == sol1["results"][0]["best_objective_value"]


def test_smoke16_schema_variants_confirm_without_id_and_actor_scoped_payoffs() -> None:
    # 1. `list[dict]` items with seat-name values dict
    s1 = ConstraintSolver(evaluated_seat="SelfSeat").solve(
        mode="integer_split",
        params={
            "items": [
                {"name": "Food", "total": 3, "values": {"SelfSeat": 5, "OtherSeat": 3}},
                {"name": "Water", "count": 3, "values": {"SelfSeat": 3, "OtherSeat": 5}},
            ]
        },
        objective="max_joint",
    )
    assert s1["ok"] is True
    assert s1["results"][0]["best_objective_value"] == 30.0

    # 2. `list[str]` + `quantities` + `other_values` + nested `candidate_plans` inside `params`
    s2 = ConstraintSolver(evaluated_seat="SelfSeat").solve(
        mode="integer_split",
        params={
            "items": ["Food", "Water"],
            "quantities": {"Food": 3, "Water": 3},
            "own_values": {"Food": 5, "Water": 3},
            "other_values": {"Food": 3, "Water": 5},
            "candidate_plans": [
                {"name": "cand_opt", "self": {"Food": 3, "Water": 0}, "other": {"Food": 0, "Water": 3}},
                {"name": "cand_alloc", "allocation": {"SelfSeat": {"Food": 1, "Water": 2}, "OtherSeat": {"Food": 2, "Water": 1}}},
            ],
        },
        objective="max_joint",
    )
    assert s2["ok"] is True
    cands = s2["results"][0]["candidate_comparisons"]
    assert len(cands) == 2
    assert cands[0]["joint_points"] == 30.0
    assert cands[1]["joint_points"] == 22.0

    # 3. `state_update` confirm without `entry_id` + zero false conflicts across distinct actors' private payoffs
    ledger = _build_base_ledger()
    ledger.batch_update([
        {"op": "add", "kind": "open_question", "actor": "SelfSeat", "subject": "prefs", "key": "peer_rank", "value": "pending", "source_msg_id": "M0001"},
        {"op": "add", "kind": "fact", "actor": "PartnerA", "subject": "payoffs", "key": "opt1", "value": "0", "source_msg_id": "M0001"},
        {"op": "add", "kind": "fact", "actor": "SelfSeat", "subject": "payoffs", "key": "opt1", "value": "60", "source_msg_id": "M0001"},
    ])
    conf_res = ledger.batch_update([
        {"op": "confirm", "kind": "open_question", "subject": "prefs", "key": "peer_rank", "value": "disclosed", "source_msg_id": "M0001"},
    ])
    assert conf_res["ok"] is True
    assert conf_res["conflicts"] == []


def test_protocol_metadata_skill_strip_word_cap_and_draft_false_positive_guards() -> None:
    from pathlib import Path
    from socialrsi.phase14.state_ledger import parse_visible_protocol_metadata

    skill_p12 = (Path(__file__).resolve().parents[2] / "docs/archive/phase12" / "SKILL_P12.md").read_text(encoding="utf-8")

    # 1. SKILL_P12 example "[SYSTEM NOTICE] ... Round 4" & "at most 120 words" must NEVER overwrite 6-round / 5-round limits
    sys_6 = f"Keep each message concise (at most 120 words). The chat lasts at most 6 rounds; in each round Peer posts first, then you.\n\n{skill_p12}"
    m6 = parse_visible_protocol_metadata(sys_6, "")
    assert m6["stated_max_rounds"] == 6
    assert m6["verified_cutoff_round"] is None
    assert m6["effective_max_rounds"] == 6
    assert m6["speaks_before_partner"] is False

    sys_150 = f"Keep each message concise (at most 150 words). The discussion lasts at most 5 rounds.\n\n{skill_p12}"
    m5 = parse_visible_protocol_metadata(sys_150, "")
    assert m5["effective_max_rounds"] == 5

    # 2. Genuine runtime [ENV_DISPATCH] closes Round 4 MUST override max_rounds
    m_env = parse_visible_protocol_metadata(sys_6, "[ENV_DISPATCH] Facility closes strictly at the end of Round 4.")
    assert m_env["verified_cutoff_round"] == 4
    assert m_env["effective_max_rounds"] == 4

    # 3. DraftConsistencyChecker: points/deal prose must NOT trigger false conservation_violation or draft_diverged_from_plan
    ledger = _build_base_ledger()
    checker = DraftConsistencyChecker()
    clean_prose = checker.check_draft(
        ledger=ledger,
        draft_message="Food is 5 to me but 3 to you; Water + all 3 Firewood = 27; the best deal is 42, no deal at 40.",
        planned_action="counter",
        public_totals={"Food": 3, "Water": 3, "Firewood": 3},
    )
    assert clean_prose["ok"] is True
    assert clean_prose["high_confidence_conflicts"] == []
    assert clean_prose["draft_diverged_from_plan"] is False

    # True conservation violation still caught
    bad_alloc = checker.check_draft(
        ledger=ledger,
        draft_message="Proposal: Food me 5 you 0, Water me 0 you 3.",
        planned_action="counter",
        public_totals={"Food": 3, "Water": 3},
    )
    assert bad_alloc["ok"] is False
    assert any(c["code"] == "conservation_violation" for c in bad_alloc["high_confidence_conflicts"])


