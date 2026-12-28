"""Deterministic offline tests for Phase 2 poker, exact solver, opponent pool, and negotiation env."""

from __future__ import annotations

from pathlib import Path

from open_spiel.python.algorithms import cfr, exploitability

from socialrsi.phase2.negotiation_env import (
    ScriptedNegPartner,
    build_default_neg_scenarios,
    parse_neg_action,
    verify_textarena_simpleneg_smoke,
)
from socialrsi.phase2.poker_env import (
    PokerDeal,
    apply_poker_deal,
    format_poker_observation,
    friendly_to_action_id,
    get_legal_friendly_actions,
    load_poker_game,
    parse_belief_json,
    parse_poker_action,
    sample_paired_deals,
)
from socialrsi.phase2.poker_opponents import MidMatchSwitchOpponent, build_opponent_pool
from socialrsi.phase2.poker_solver import SolverOracle, exact_ev, solve_or_load_near_gto


def test_kuhn_and_leduc_nash_sanity() -> None:
    kuhn = load_poker_game("kuhn_poker")
    kcfr = cfr.CFRPlusSolver(kuhn)
    for _ in range(300):
        kcfr.evaluate_and_update_policy()
    kpol = kcfr.average_policy()
    k_ev0, k_ev1 = exact_ev(kuhn, kpol, kpol)
    assert abs(k_ev0 - (-1.0 / 18.0)) < 0.015
    assert abs(k_ev0 + k_ev1) < 1e-6

    root = Path(__file__).resolve().parents[2]
    cache_path = root / "docs/archive/phase2" / "data" / "leduc_near_gto.json"
    leduc_pol, nash_conv = solve_or_load_near_gto("leduc_poker", iterations=800, cache_path=cache_path)
    assert nash_conv < 0.05
    lgame = load_poker_game("leduc_poker")
    l_ev0, l_ev1 = exact_ev(lgame, leduc_pol, leduc_pol)
    assert -0.11 < l_ev0 < -0.06
    assert abs(l_ev0 + l_ev1) < 1e-6


def test_no_hidden_card_leakage_and_deterministic_deals() -> None:
    d1 = sample_paired_deals("leduc_poker", seed=77, n_hands=10, alternate_hero_seat=True)
    d2 = sample_paired_deals("leduc_poker", seed=77, n_hands=10, alternate_hero_seat=True)
    assert d1 == d2
    assert d1[0][1] == 0 and d1[1][1] == 1

    game = load_poker_game("leduc_poker")
    # P0 has Js (0), P1 has Kh (5) vs Qs (2) -> P0 observation must be identical (zero hidden card leakage)
    st_kh = apply_poker_deal(game, PokerDeal(hand_idx=0, p0_card=0, p1_card=5, board_card=2))
    st_qs = apply_poker_deal(game, PokerDeal(hand_idx=0, p0_card=0, p1_card=2, board_card=2))
    obs0 = format_poker_observation("leduc_poker", st_kh, hero_seat=0, hand_num=1)
    obs0_alt = format_poker_observation("leduc_poker", st_qs, hero_seat=0, hand_num=1)
    assert obs0["private_card"] == "Js"
    assert obs0["prompt_text"] == obs0_alt["prompt_text"]
    assert "Kh" not in obs0["prompt_text"].split("Your private card:")[-1]
    assert "bet" in obs0["legal_actions"] and "check" in obs0["legal_actions"]


def test_poker_action_and_belief_parsers() -> None:
    p_ok = parse_poker_action('```json\n{"action": "BET"}\n```', ["check", "bet"])
    assert p_ok["parse_status"] == "ok" and p_ok["action"] == "bet" and p_ok["is_legal"] is True

    p_ill = parse_poker_action('{"action": "raise"}', ["check", "bet"])
    assert p_ill["parse_status"] == "illegal_action" and p_ill["is_legal"] is False and p_ill["action"] is None

    p_emp = parse_poker_action("", ["fold", "call"])
    assert p_emp["parse_status"] == "empty" and p_emp["action"] is None

    b_ok = parse_belief_json('<think>thinking</think>{"J": 0.6, "Q": 0.2, "K": 0.2}')
    assert b_ok["parse_status"] == "ok" and abs(sum(b_ok["probs"].values()) - 1.0) < 1e-9

    b_neg = parse_belief_json('{"J": -0.2, "Q": 0.6, "K": 0.6}')
    assert b_neg["parse_status"] == "negative_prob" and b_neg["probs"] is None


def test_oracle_infoset_invariance_over_hidden_card() -> None:
    """Crucial evaluator test: SolverOracle Q*(I, a) & posterior MUST depend ONLY on hero infoset, NOT opp private card."""
    root = Path(__file__).resolve().parents[2]
    pool = build_opponent_pool("leduc_poker", near_gto_cache=root / "docs/archive/phase2" / "data" / "leduc_near_gto.json")
    oracle = SolverOracle("leduc_poker", pool["maniac_bluffer"]["policy"])
    game = load_poker_game("leduc_poker")

    s_vs_j = apply_poker_deal(game, PokerDeal(hand_idx=0, p0_card=4, p1_card=0, board_card=2))  # K vs Js
    s_vs_q = apply_poker_deal(game, PokerDeal(hand_idx=0, p0_card=4, p1_card=2, board_card=3))  # K vs Qs
    a1 = oracle.analyze_decision_state(s_vs_j, hero_seat=0)
    a2 = oracle.analyze_decision_state(s_vs_q, hero_seat=0)
    assert a1.infostate == a2.infostate
    assert a1.q_values == a2.q_values
    assert a1.posterior_opp_rank == a2.posterior_opp_rank
    assert abs(sum(a1.posterior_opp_rank.values()) - 1.0) < 1e-6


def test_opponent_adaptivity_headroom_and_conflict() -> None:
    root = Path(__file__).resolve().parents[2]
    pool = build_opponent_pool("leduc_poker", near_gto_cache=root / "docs/archive/phase2" / "data" / "leduc_near_gto.json")
    leduc = load_poker_game("leduc_poker")
    gto = pool["near_gto"]["policy"]

    for name in ("nit_folder", "maniac_bluffer", "calling_station", "street_switcher", "card_tell_trapper"):
        oracle = SolverOracle("leduc_poker", pool[name]["policy"])
        br_ev = oracle.avg_exploitable_ev()
        ev0, _ = exact_ev(leduc, gto, pool[name]["policy"])
        _, ev1 = exact_ev(leduc, pool[name]["policy"], gto)
        gto_ev = 0.5 * (ev0 + ev1)
        assert (br_ev - gto_ev) >= 0.25, f"{name} headroom too small: {br_ev - gto_ev}"

    # Verify cross-opponent conflict: BR(nit) loses to maniac relative to BR(maniac)
    o_nit = SolverOracle("leduc_poker", pool["nit_folder"]["policy"])
    o_man = SolverOracle("leduc_poker", pool["maniac_bluffer"]["policy"])
    br_nit0 = o_nit.best_response_policy(0)
    br_man0 = o_man.best_response_policy(0)
    nit_vs_man, _ = exact_ev(leduc, br_nit0, pool["maniac_bluffer"]["policy"])
    man_vs_man, _ = exact_ev(leduc, br_man0, pool["maniac_bluffer"]["policy"])
    assert man_vs_man - nit_vs_man >= 0.50

    # Verify MidMatchSwitchOpponent switches policy silently at switch_hand
    sw = MidMatchSwitchOpponent(pool["nit_folder"]["policy"], pool["maniac_bluffer"]["policy"], switch_hand=25)
    assert sw.active_policy(24).name == "nit_folder"
    assert sw.active_policy(25).name == "maniac_bluffer"


def test_negotiation_env_and_textarena_smoke() -> None:
    scenarios = build_default_neg_scenarios()
    assert len(scenarios) == 18
    sc = scenarios[0]
    best_j, best_alloc = sc.max_rational_joint_value()
    assert sc.is_valid_allocation(best_alloc)
    assert best_j <= sc.max_joint_value()
    assert sc.hero_value_of(best_alloc) >= sc.hero_batna()
    assert sc.opp_value_of(best_alloc) >= sc.opp_batna()

    # Parser test
    ok = parse_neg_action('{"action": "offer", "hero_keep": {"Food": 3, "Water": 1, "Firewood": 2}}', sc)
    assert ok["is_legal"] is True and ok["hero_keep"] == {"Food": 3, "Water": 1, "Firewood": 2}
    oob = parse_neg_action('{"action": "offer", "hero_keep": {"Food": 99, "Water": 0, "Firewood": 0}}', sc)
    assert oob["is_legal"] is False and oob["parse_status"] == "out_of_bounds"

    # Scripted pressure bluffer accepts rational deal with >=2 surplus after round 3
    p_sc = [s for s in scenarios if s.partner_type == "pressure_bluffer"][0]
    partner = ScriptedNegPartner(p_sc)
    resp = partner.respond(turn_idx=3, incoming_alloc=p_sc.max_rational_joint_value()[1])
    assert resp["action"] == "accept"

    # Upstream TextArena smoke test
    ta_res = verify_textarena_simpleneg_smoke(seed=42)
    assert ta_res["initial_pid"] == 0 and ta_res["obs_len"] > 100
