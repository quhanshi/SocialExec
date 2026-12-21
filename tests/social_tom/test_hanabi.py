"""Tests for Hanabi Cross-Play HLE Docker parity, partners, and CARD_KNOWLEDGE isolation."""
from __future__ import annotations

import hashlib
import json

import pytest

from socialrsi.adapters.benchmarks.hanabi import (
    HLEDockerSession,
    HanabiAdapter,
    build_hanabi_partner,
    hle_image_id,
    load_hanabi_decks,
)
from socialrsi.core.models import Action

pytestmark = pytest.mark.skipif(
    hle_image_id() is None,
    reason="socialexec-hle:54e7959 Docker image unavailable",
)


def _partner_step_cb(state, pid: int, p_obs: dict) -> dict:
    return state.partner_agent.act(p_obs, session=state.session, player_id=pid)


def test_rule_partners_reproduce_reference_actions_on_smoke_deck():
    # Generated separately by the original Experiments/Rulebased agents at
    # dde3edbf on raw HLE observations, with one Random(deck_seed) per seat.
    reference = [
        ("iggi", "internal", 80, 9, "720d75067ca3a441d11b897cca2605b5cecc56b361930d9890be28db6d18c884"),
        ("outer", "piers", 73, 12, "2df143ce87b02dc399374ef395557c6a0eaee5a8246b8b37b1899bb1b8231bcc"),
        ("piers", "van_den_bergh", 74, 13, "569f6904f9f080083a77ee64d74eca44e9947af884f3acefe8e429337889b861"),
        ("flawed", "legal_random", 3, 0, "a139fd3fae542cd5aefb6ce4cf1ffe8fad3f293bf51e4ee8861131e398deaeca"),
    ]
    seed = load_hanabi_decks("smoke")[0].deck_seed
    session = HLEDockerSession()
    try:
        for left, right, length, score, expected in reference:
            snap = session.reset({"seed": seed})
            agents = [build_hanabi_partner(name, seed=seed) for name in (left, right)]
            moves = []
            while not snap["offline_truth"]["done"]:
                pid = snap["offline_truth"]["cur_player"]
                view = snap["player_views"][str(pid)]
                move = agents[pid].act(view)
                assert move in view["legal_moves"]
                moves.append(move)
                snap = session.step(move)
            digest = hashlib.sha256(json.dumps(moves, sort_keys=True).encode()).hexdigest()
            assert (len(moves), snap["offline_truth"]["score"], digest) == (length, score, expected), (left, right)
    finally:
        session.close()


def test_hanabi_adapter_matches_direct_hle_docker_step_for_step() -> None:
    deck = load_hanabi_decks(split="smoke")[0]
    adapter = HanabiAdapter()
    state = adapter.initialize({"item_id": deck.deck_id, "evaluated_seat": "P0", "other_roles": "hle_simple"})

    direct = HLEDockerSession()
    try:
        d_snap = direct.reset({
            "colors": 5, "ranks": 5, "players": 2, "hand_size": 5,
            "max_information_tokens": 8, "max_life_tokens": 3,
            "observation_type": 1, "seed": deck.deck_seed, "random_start_player": False,
        })
        assert state.snapshot["offline_truth"]["fireworks"] == d_snap["offline_truth"]["fireworks"]
        assert state.snapshot["player_views"]["0"]["legal_moves"] == d_snap["player_views"]["0"]["legal_moves"]

        # Play 6 deterministic turns mirroring exact moves in direct HLE session.
        for _ in range(6):
            if adapter.is_terminal(state):
                break
            cur = adapter.current_actor(state)
            assert cur in ("P0", "P1")
            pid = 0 if cur == "P0" else 1
            mv = state.snapshot["player_views"][str(pid)]["legal_moves"][0]
            if cur == "P0":
                act = Action(kind="hanabi", seat="P0", name=mv["action_type"], payload=mv)
                adapter.execute_action(state, act)
            else:
                adapter.advance_non_evaluated(
                    state,
                    partner_controller=lambda st, seat: Action(
                        kind="hanabi",
                        seat=seat,
                        name=mv["action_type"],
                        payload=mv,
                    ),
                )
            d_snap = direct.step(mv)
            assert state.snapshot["offline_truth"]["fireworks"] == d_snap["offline_truth"]["fireworks"]
            assert state.snapshot["offline_truth"]["life_tokens"] == d_snap["offline_truth"]["life_tokens"]
            assert state.snapshot["offline_truth"]["information_tokens"] == d_snap["offline_truth"]["information_tokens"]
    finally:
        adapter.close_state(state)
        direct.close()


def test_hanabi_card_knowledge_hides_own_hand_no_seer() -> None:
    deck = load_hanabi_decks(split="smoke")[0]
    adapter = HanabiAdapter()
    state = adapter.initialize({"item_id": deck.deck_id, "evaluated_seat": "P0", "other_roles": "hle_simple"})
    try:
        view = adapter.seat_view(state, "P0")
        ex = view.extra_visible
        assert "own_hand" not in ex
        assert len(ex["own_card_knowledge"]) == 5
        for kn in ex["own_card_knowledge"]:
            assert kn["color"] is None and kn["rank"] is None
            assert len(kn["plausible_colors"]) == 5
            assert len(kn["plausible_ranks"]) == 5

        _sys_p, msgs = adapter.render_turn_prompt(state, "P0")
        user_blob = msgs[-1]["content"]
        assert "YOUR HAND KNOWLEDGE" in user_blob
        assert "cannot see own cards" in user_blob.lower()

        p0_hint = next(m for m in ex["legal_moves"] if m["action_type"] == "REVEAL_COLOR")
        adapter.execute_action(state, Action(kind="hanabi", seat="P0", name="REVEAL_COLOR", payload=p0_hint))
        p1_kn = state.snapshot["player_views"]["1"]["card_knowledge"][0]
        p1_hand = state.snapshot["offline_truth"]["true_hands"][1]
        hinted_color = p0_hint["color"]
        for card, kn in zip(p1_hand, p1_kn):
            if card["color"] == hinted_color:
                assert kn["color"] == hinted_color
            else:
                assert kn["color"] is None
                assert hinted_color not in kn["plausible_colors"]
    finally:
        adapter.close_state(state)


def test_hanabi_3_misfires_exhausts_lives_to_zero_score_separate_from_fireworks() -> None:
    adapter = HanabiAdapter()
    state = adapter.initialize({"deck_seed": 77701, "evaluated_seat": "P0", "other_roles": "hle_simple"})
    try:
        steps = 0
        while not adapter.is_terminal(state) and steps < 120:
            steps += 1
            if adapter.current_actor(state) == "P0":
                moves = state.snapshot["player_views"]["0"]["legal_moves"]
                play = next((m for m in moves if m["action_type"] == "PLAY"), moves[0])
                adapter.execute_action(state, Action(kind="hanabi", seat="P0", name=play["action_type"], payload=play))
            else:
                adapter.advance_non_evaluated(state, partner_controller=None)
        assert adapter.is_terminal(state)
        sc = adapter.score(state)
        fw_sum = sum(int(v) for v in state.snapshot["offline_truth"]["fireworks"].values())
        if state.snapshot["offline_truth"]["life_tokens"] == 0:
            assert sc["primary_score"] == 0.0
        else:
            assert sc["primary_score"] == float(fw_sum)
        recomp = adapter.recompute_score_from_events(sc["events"], sc["trace_metadata"])
        assert recomp["primary_score"] == sc["primary_score"]
    finally:
        adapter.close_state(state)


def test_hanabi_three_partners_differ_on_same_obs_and_finish_both_seats() -> None:
    obs_fixture = {
        "fireworks": {"R": 0, "Y": 0, "G": 0, "W": 0, "B": 0},
        "card_knowledge": [
            [{"color": None, "rank": None, "plausible_colors": ["R", "Y"], "plausible_ranks": [1, 2]}],
            [{"color": None, "rank": None}],
        ],
        "observed_hands": [[], [{"color": "R", "rank": 0}]],
        "information_tokens": 5,
        "discard_pile": [],
    }
    p_cons = build_hanabi_partner("conservative_safe")
    p_hold = build_hanabi_partner("rank_first_holdout")
    act_c = p_cons.act(obs_fixture)
    act_h = p_hold.act(obs_fixture)
    assert act_c["action_type"] == "REVEAL_COLOR"
    assert act_h["action_type"] == "REVEAL_RANK"

    deck = load_hanabi_decks(split="smoke")[0]
    for partner_name in ("hle_simple", "conservative_safe", "rank_first_holdout"):
        for seat in ("P0", "P1"):
            adapter = HanabiAdapter()
            st = adapter.initialize({"item_id": deck.deck_id, "evaluated_seat": seat, "other_roles": partner_name})
            try:
                while not adapter.is_terminal(st):
                    cur = adapter.current_actor(st)
                    if cur == seat:
                        pid = 0 if cur == "P0" else 1
                        moves = st.snapshot["player_views"][str(pid)]["legal_moves"]
                        mv = next((m for m in moves if m["action_type"] in ("REVEAL_COLOR", "REVEAL_RANK", "DISCARD")), moves[0])
                        adapter.execute_action(st, Action(kind="hanabi", seat=cur, name=mv["action_type"], payload=mv))
                    else:
                        adapter.advance_non_evaluated(st, partner_controller=None)
                sc = adapter.score(st)
                assert 0.0 <= float(sc["primary_score"]) <= 25.0
                recomp = adapter.recompute_score_from_events(sc["events"], sc["trace_metadata"])
                assert recomp["primary_score"] == sc["primary_score"]
            finally:
                adapter.close_state(st)


def test_all_arms_receive_full_public_history_and_discards():
    from socialrsi.workspace.shell import input_files

    adapter = HanabiAdapter()
    state = adapter.initialize({"item_id": load_hanabi_decks(split="smoke")[0].deck_id,
                                "evaluated_seat": "P0", "other_roles": "hle_simple"})
    try:
        for _ in range(28):
            seat = adapter.current_actor(state)
            legal = adapter.seat_view(state, seat).extra_visible["legal_moves"]
            move = next((m for m in legal if m["action_type"] == "DISCARD"), None)
            move = move or next(m for m in legal if m["action_type"].startswith("REVEAL"))
            adapter.execute_action(state, Action(kind="hanabi", seat=seat, name=move["action_type"], payload=move))
        text = adapter.render_turn_prompt(state, "P0")[1][0]["content"]
        files = input_files(**adapter.shell_projection(state, "P0", 15))
        assert json.loads(files["context.json"])["rank_copies"] == [3, 2, 2, 2, 1]
        assert "[3, 2, 2, 2, 1]" in adapter.render_turn_prompt(state, "P0")[0]
        cards = json.loads(files["context.json"])["discard_pile"]
        assert len(json.loads(files["history.json"])) == text.count("- Turn ") == 28
        assert len(cards) == 14 and str(cards) in text
        assert adapter.extract_observable_feedback(state, "P0", {"feedback_cursor": 28}, None)["status"] == "unobservable"
    finally:
        adapter.close_state(state)
