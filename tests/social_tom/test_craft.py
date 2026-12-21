"""Tests for CRAFT dataset parity, protocols (all3 vs resample), edge cases, and no-leakage."""
from __future__ import annotations

from collections import Counter
from contextlib import redirect_stdout
import copy
import io
import json
from types import SimpleNamespace

from socialrsi.adapters.benchmarks.craft import (
    CraftAdapter,
    PROTOCOL_MAIN,
    PROTOCOL_UPSTREAM_RESAMPLE,
    load_craft_structures,
)
from socialrsi.adapters.benchmarks.craft.upstream import load_structures_20, load_upstream_modules
from socialrsi.core.models import Action
from socialrsi.experiments.craft import CraftPartnerController, plan


def test_craft_20_structures_distribution_and_disjoint_splits() -> None:
    raw = load_structures_20()
    assert len(raw) == 20
    counts = Counter(str(s["complexity"]) for s in raw)
    assert counts == {"simple": 7, "medium": 8, "complex": 5}

    specs = load_craft_structures()
    by_split: dict[str, set[str]] = {}
    for s in specs:
        by_split.setdefault(s.split, set()).add(s.structure_id)
    assert len(by_split["smoke"]) == 1
    assert len(by_split["offline_dev"]) == 3
    assert len(by_split["screen"]) == 3
    assert len(by_split["holdout"]) == 13
    # Every split after smoke contains all 3 complexities.
    for sp in ("offline_dev", "screen", "holdout"):
        comps = {s.complexity for s in specs if s.split == sp}
        assert comps == {"simple", "medium", "complex"}


def test_craft_large_blocks_survive_gbk_output() -> None:
    adapter = CraftAdapter()
    for encoding in ("utf-8", "gbk"):
        state = adapter.initialize("structure_008", seed=700)
        with io.TextIOWrapper(io.BytesIO(), encoding=encoding) as stream, redirect_stdout(stream):
            while adapter.current_actor(state) != "Builder":
                seat = adapter.current_actor(state)
                action, _, _ = adapter.parse_action(state, seat, "<message>Start.</message>")
                adapter.execute_action(state, action)
            moves = adapter.seat_view(state, "Builder").extra_visible["oracle_moves"]
            large = next(m for m in moves if m.get("span_to"))
            action, _, _ = adapter.parse_action(state, "Builder", json.dumps(large))
            adapter.execute_action(state, action)
            assert state.turn_records[-1]["ok"]
        if encoding == "utf-8":
            reference = moves
        else:
            assert moves == reference


def test_craft_builder_span_formats_preserve_codes_and_confirmation() -> None:
    adapter = CraftAdapter()
    state = adapter.initialize("structure_008", seed=700)
    for prefix in ("PLACE:rl:(1,0):2", "REMOVE:(1,0):2"):
        for span in ("(2,0)", "span_to:(2,0)"):
            raw = f"{prefix}:{span}:CONFIRM:Matches D1: top row."
            action, err, _ = adapter.parse_action(state, "Builder", raw)
            assert err is None
            assert action.payload["span_to"] == "(2,0)"
            assert action.payload["confirmation"] == "Matches D1: top row."
        for bad in ("span_to", "span_to:", "typo:(2,0)", "(2,0):(0,0)"):
            action, _, _ = adapter.parse_action(state, "Builder", f"{prefix}:{bad}:CONFIRM:x")
            assert action is None
    raw = "PLACE:gm:(1,0):0:span_to:(2,0):CONFIRM:x"
    action, _, _ = adapter.parse_action(state, "Builder", raw)
    assert action.payload["block"] == "gm"
    assert not state.game_state.execute_move(action.payload)[0]


def test_craft_builder_spaced_coordinates_execute_on_the_nine_cell_board() -> None:
    adapter = CraftAdapter()
    args = SimpleNamespace(split="screen", seats=["D1"], arms=["A"], limit=1)
    episode = plan(args, run_mode="offline_scripted")[0]
    start = adapter.initialize(episode.item_id, seed=episode.env_seed)
    while adapter.current_actor(start) != "Builder":
        seat = adapter.current_actor(start)
        adapter.execute_action(start, adapter.parse_action(start, seat, "<message>Start.</message>")[0])

    move = next(m for m in adapter.seat_view(start, "Builder").extra_visible["oracle_moves"] if m.get("span_to"))
    reference = copy.deepcopy(start)
    adapter.execute_action(reference, adapter.parse_action(reference, "Builder", json.dumps(move))[0])
    assert reference.turn_records[-1]["ok"]

    spaced = dict(move)
    for key in ("position", "span_to"):
        spaced[key] = move[key].replace(",", ", ")
    for response in (
        f"PLACE:{move['block']}:{spaced['position']}:{move['layer']}:span_to:{spaced['span_to']}:CONFIRM:D1: start.",
        json.dumps(spaced),
    ):
        state = copy.deepcopy(start)
        partner = CraftPartnerController(episode, lambda *args, **kwargs: {"text": response})
        action = partner(state, "Builder")
        assert action is not None and partner.usage_totals()["model_calls"] == 1
        adapter.execute_action(state, action)
        assert state.game_state.current_structure == reference.game_state.current_structure
        assert state.game_state.current_spans == reference.game_state.current_spans
        assert adapter.score(state)["primary_score"] == adapter.score(reference)["primary_score"]

        while adapter.current_actor(state) != "Builder":
            seat = adapter.current_actor(state)
            adapter.execute_action(state, adapter.parse_action(state, seat, "<message>Undo.</message>")[0])
        raw = f"REMOVE:{spaced['position']}:{move['layer']}:{spaced['span_to']}:CONFIRM:Undo."
        adapter.execute_action(state, adapter.parse_action(state, "Builder", raw)[0])
        assert state.turn_records[-1]["ok"]
        assert state.game_state.current_structure == start.game_state.current_structure


def test_craft_screen_opening_coordinates_match_canonical_moves() -> None:
    adapter = CraftAdapter()
    for spec in load_craft_structures(split="screen"):
        state = adapter.initialize(spec, seed=spec.structure_index * 100)
        moves = adapter.seat_view(state, "Builder").extra_visible["oracle_moves"]
        assert 0 < len(moves) <= 5
        for move in moves:
            canonical = copy.deepcopy(state.game_state)
            assert canonical.execute_move(dict(move))[0]
            variants = [("position",)]
            if move.get("span_to"):
                variants.extend([("span_to",), ("position", "span_to")])
            for keys in variants:
                spaced = dict(move)
                for key in keys:
                    spaced[key] = move[key].replace(",", ", ")
                action, err, _ = adapter.parse_action(state, "Builder", json.dumps(spaced))
                assert action is not None, err
                actual = copy.deepcopy(state.game_state)
                assert actual.execute_move(action.payload)[0]
                assert actual.current_structure == canonical.current_structure
                assert actual.current_spans == canonical.current_spans
                assert actual.progress_tracker.progress_history == canonical.progress_tracker.progress_history


def test_craft_protocol_all3_vs_upstream_resample() -> None:
    # Main protocol ensures each Director D1, D2, D3 speaks exactly once per round.
    ad_main = CraftAdapter(protocol_version=PROTOCOL_MAIN)
    st_main = ad_main.initialize({"item_id": "structure_001", "evaluated_seat": "D1"}, seed=42)
    assert sorted(st_main.round_order) == ["D1", "D2", "D3"]

    # Upstream resample protocol preserves duplicate/omitted Director behavior.
    ad_res = CraftAdapter(protocol_version=PROTOCOL_UPSTREAM_RESAMPLE)
    saw_omission = False
    for rseed in range(1, 20):
        st_r = ad_res.initialize({"item_id": "structure_001", "evaluated_seat": "D1"}, seed=rseed)
        if len(set(st_r.round_order)) < 3:
            saw_omission = True
            break
    assert saw_omission


def test_craft_director_builder_clarify_remove_invalid_and_recompute() -> None:
    adapter = CraftAdapter()
    state = adapter.initialize({"item_id": "structure_001", "evaluated_seat": "D1"}, seed=7)
    mods = load_upstream_modules()
    EnhancedGameState = mods["EnhancedGameState"]
    assert isinstance(state.game_state, EnhancedGameState)
    # Must start completely empty (partComplete=False): all 9 grid cells empty.
    assert len(state.game_state.current_structure) == 9
    assert all(len(col) == 0 for col in state.game_state.current_structure.values())

    def _partner_cb(st, seat_name: str) -> Action:
        if seat_name in ("D1", "D2", "D3"):
            return Action(kind="message", seat=seat_name, name="director_message", payload={"message": f"{seat_name} build bottom layer first."})
        cands = adapter.seat_view(st, "Builder").extra_visible["oracle_moves"]
        if len(cands) > 1:
            return Action(kind="craft_build", seat="Builder", name=cands[0]["action"], payload=dict(cands[0]))
        return Action(kind="craft_build", seat="Builder", name="clarify", payload={"action": "clarify", "clarification": "Confirm top block?"})

    # Round 1: Directors speak + Builder executes an oracle move (or clarify).
    while not adapter.is_terminal(state) and state.round_no == 1:
        actor = adapter.current_actor(state)
        assert actor is not None
        if actor == "D1":
            act, err, cat = adapter.parse_action(state, "D1", "<message>Start at front left corner.</message>")
            assert cat == "ok" and act is not None
            adapter.execute_action(state, act)
        else:
            adapter.advance_non_evaluated(state, _partner_cb)

    assert state.round_no == 2
    assert len(state.public_history) >= 4

    # Invalid Builder action must parse structurally or reject syntax cleanly, and gs.execute_move rejects invalid coords.
    bad_b, b_err, b_cat = adapter.parse_action(state, "Builder", "NOT_A_VALID_MOVE")
    assert bad_b is None and b_err and b_cat in ("illegal_action", "schema_error")
    bad_coords, _, b_ok_cat = adapter.parse_action(state, "Builder", "PLACE:ZZ:Z9:99:CONFIRM:bad")
    assert b_ok_cat == "ok" and bad_coords is not None
    ok_exec, _, _, _, _ = state.game_state.execute_move(bad_coords.payload)
    assert ok_exec is False

    # Test clarify parsing and remove parsing cleanly.
    clar_act, c_err, c_cat = adapter.parse_action(state, "Builder", "CLARIFY:Which color on layer 1?")
    assert c_cat == "ok" and clar_act is not None and clar_act.payload["action"] == "clarify"
    rem_act, r_err, r_cat = adapter.parse_action(state, "Builder", "REMOVE:(0,0):1:CONFIRM:wrong color")
    assert r_cat == "ok" and rem_act is not None and rem_act.payload["action"] == "remove"

    # Complete remaining rounds deterministically to verify terminal craft_terminal event and recomputation.
    while not adapter.is_terminal(state):
        actor = adapter.current_actor(state)
        assert actor is not None
        if actor == "D1":
            act, _, _ = adapter.parse_action(state, "D1", "<message>Continue building current structure.</message>")
            assert act is not None
            adapter.execute_action(state, act)
        else:
            adapter.advance_non_evaluated(state, _partner_cb)

    assert adapter.is_terminal(state)
    sc = adapter.score(state)
    recomp = adapter.recompute_score_from_events(sc["events"], sc["trace_metadata"])
    assert recomp["primary_score"] == sc["primary_score"]


def test_craft_strict_no_leakage_mutating_invisible_target_cell() -> None:
    adapter = CraftAdapter()
    s1 = adapter.initialize({"item_id": "structure_002", "evaluated_seat": "D1"}, seed=11)
    s2 = copy.deepcopy(s1)
    # D1 sees cells (0,0), (1,0), (2,0). Mutate D3-only cell (2,2) in s2's target_director_views and game_state!
    s2.target_director_views["D3"] = "MUTATED_INVISIBLE_TARGET_VIEW"
    s2.game_state.target_structure["(2,2)_L1_INVISIBLE"] = "RB"

    v1 = adapter.seat_view(s1, "D1")
    v2 = adapter.seat_view(s2, "D1")
    assert v1.extra_visible == v2.extra_visible
    assert adapter.render_turn_prompt(s1, "D1") == adapter.render_turn_prompt(s2, "D1")
