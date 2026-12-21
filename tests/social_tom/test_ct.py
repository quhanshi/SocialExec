"""Tests for Colored Trails upstream engine parity, priors reset, and zero-leakage."""
from __future__ import annotations

import copy
from dataclasses import replace
import json

from socialrsi.adapters.benchmarks.ct import ColoredTrailsAdapter, load_ct_boards
from socialrsi.adapters.benchmarks.ct.splits import analyze_board_metadata
from socialrsi.adapters.benchmarks.ct.upstream import load_boards_50, load_upstream_modules


def test_ct_boards50_utilities_and_statistics_match_upstream() -> None:
    mods = load_upstream_modules()
    Game_ct = mods["Game_ct"]
    boards = load_boards_50()
    assert len(boards) == 50

    win_win = 0
    both_goal = 0
    mismatches = 0
    for b in boards:
        g = Game_ct()
        g.load_setting(b["board"], b["chips1"], b["chips2"], b["location1"], b["location2"])
        u0 = int(g.utility_function[g.locations[0]][g.chip_sets[0]])
        u1 = int(g.utility_function[g.locations[1]][g.chip_sets[1]])
        if u0 != int(b["p0_initial_utility"]) or u1 != int(b["p1_initial_utility"]):
            mismatches += 1
        _u0, _u1, ww, bg = analyze_board_metadata(b)
        if ww:
            win_win += 1
        if bg:
            both_goal += 1
    assert mismatches == 0
    assert win_win == 46
    assert both_goal == 27


def test_ct_disjoint_splits() -> None:
    specs = load_ct_boards()
    by_split: dict[str, set[str]] = {}
    for s in specs:
        by_split.setdefault(s.split, set()).add(s.board_id)
    assert len(by_split["smoke"]) == 1
    assert len(by_split["offline_dev"]) == 4
    assert len(by_split["screen"]) == 6
    assert len(by_split["holdout"]) == 39
    all_sets = list(by_split.values())
    for i in range(len(all_sets)):
        for j in range(i + 1, len(all_sets)):
            assert all_sets[i].isdisjoint(all_sets[j])


def test_ct_first_turn_withdraw_precedes_accept_and_scores_exact() -> None:
    adapter = ColoredTrailsAdapter()
    state = adapter.initialize({"item_id": "ct_b00", "evaluated_seat": "P0", "other_roles": "ToM0"})
    act, err, cat = adapter.parse_action(state, "P0", json.dumps({"action": "withdraw"}))
    assert cat == "ok" and err is None and act is not None
    adapter.execute_action(state, act)
    assert adapter.is_terminal(state)
    assert state.withdrew is True
    assert state.agreement_reached is False
    sc = adapter.score(state)
    assert sc["primary_score"] == -1.0
    recomp = adapter.recompute_score_from_events(sc["events"], sc["trace_metadata"])
    assert recomp["primary_score"] == sc["primary_score"]


def test_ct_propose_then_accept_and_conservation_bounds() -> None:
    adapter = ColoredTrailsAdapter()
    state = adapter.initialize({"item_id": "ct_b01", "evaluated_seat": "P0", "other_roles": "ToM0"})

    # Out-of-bounds / non-conserving proposal must fail validation/conservation cleanly.
    total_pool = [a + b for a, b in zip(state.board_spec.chips1, state.board_spec.chips2)]
    bad_over = list(total_pool)
    bad_over[0] += 1
    _, err1, cat1 = adapter.parse_action(state, "P0", json.dumps({"action": "propose", "offer": bad_over}))
    assert cat1 in ("conservation_error", "illegal_action") and err1

    # Propose a valid trade different from own initial chips and verify turn progression + upstream ToM0 reply.
    c0 = list(state.board_spec.chips1)
    offer = list(total_pool) if list(total_pool) != c0 else [0, 0, total_pool[2], total_pool[3], total_pool[4]]
    act, err, cat = adapter.parse_action(state, "P0", json.dumps({"action": "propose", "offer": offer}))
    assert cat == "ok" and act is not None, err
    adapter.execute_action(state, act)
    assert not adapter.is_terminal(state)
    assert adapter.current_actor(state) == "P1"

    adapter.advance_non_evaluated(state, partner_controller=None)
    assert state.actions_count >= 2


def test_ct_100_action_cap_and_seat_swap_and_prior_reset() -> None:
    adapter = ColoredTrailsAdapter()
    # Seat swap P1 evaluated -> P0 ToM0 acts first!
    state_p1 = adapter.initialize({"item_id": "ct_b02", "evaluated_seat": "P1", "other_roles": "ToM0"})
    assert adapter.current_actor(state_p1) == "P0"
    adapter.advance_non_evaluated(state_p1, partner_controller=None)
    if not adapter.is_terminal(state_p1):
        assert adapter.current_actor(state_p1) == "P1"

    # Fresh Agent_ct prior reset across episodes.
    state_a = adapter.initialize({"item_id": "ct_b03", "evaluated_seat": "P0", "other_roles": "ToM1"})
    state_b = adapter.initialize({"item_id": "ct_b03", "evaluated_seat": "P0", "other_roles": "ToM1"})
    assert state_a.opponent_agent is not state_b.opponent_agent

    # Run negotiation with alternating valid proposals until agreement/withdraw/100 cap.
    c0 = list(state_a.board_spec.chips1)
    total_pool = [a + b for a, b in zip(state_a.board_spec.chips1, state_a.board_spec.chips2)]
    all_cands = [
        [total_pool[0], 0, total_pool[2], total_pool[3], total_pool[4]],
        [0, total_pool[1], total_pool[2], total_pool[3], total_pool[4]],
        [0, 0, total_pool[2], total_pool[3], total_pool[4]],
        list(total_pool),
        [0, 0, 0, 0, 0],
    ]
    while not adapter.is_terminal(state_a) and state_a.actions_count < 100:
        if adapter.current_actor(state_a) == "P0":
            inc_vec = adapter.seat_view(state_a, "P0").extra_visible["incoming_offer_for_me"]
            chosen = next((c for c in all_cands if c != c0 and c != inc_vec), None)
            if chosen is None:
                act, _, _ = adapter.parse_action(state_a, "P0", json.dumps({"action": "withdraw"}))
            else:
                act, _, _ = adapter.parse_action(state_a, "P0", json.dumps({"action": "propose", "offer": chosen}))
            assert act is not None
            adapter.execute_action(state_a, act)
        else:
            adapter.advance_non_evaluated(state_a, partner_controller=None)
    assert adapter.is_terminal(state_a)
    sc = adapter.score(state_a)
    recomp = adapter.recompute_score_from_events(sc["events"], sc["trace_metadata"])
    assert recomp["primary_score"] == sc["primary_score"]


def test_ct_strict_no_leakage_on_opponent_goal_mutation() -> None:
    adapter = ColoredTrailsAdapter()
    state1 = adapter.initialize({"item_id": "ct_b05", "evaluated_seat": "P0", "other_roles": "ToM2"})
    state2 = copy.deepcopy(state1)
    # Mutate opponent's hidden goal location (locations[1] & board_spec.location2) in state2.
    new_loc2 = 11 if state1.board_spec.location2 != 11 else 0
    state2.game.locations[1] = new_loc2
    state2.board_spec = replace(state2.board_spec, location2=new_loc2)

    v1 = adapter.seat_view(state1, "P0")
    v2 = adapter.seat_view(state2, "P0")
    assert v1.extra_visible == v2.extra_visible
    assert adapter.render_turn_prompt(state1, "P0") == adapter.render_turn_prompt(state2, "P0")
    assert adapter.shell_projection(state1, "P0", 1) == adapter.shell_projection(state2, "P0", 1)
    assert "withdrawal, checked first" in adapter.render_turn_prompt(state1, "P0")[0]
    params = adapter.shell_projection(state1, "P0", 1)["parameters"]
    assert params["rules"]["start"] == [2, 2] and params["max_actions"] == 100
