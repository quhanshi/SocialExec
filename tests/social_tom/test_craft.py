"""Tests for CRAFT dataset parity, protocols (all3 vs resample), edge cases, and no-leakage."""
from __future__ import annotations

from collections import Counter
import copy
import json

from socialrsi.adapters.benchmarks.craft import (
    CraftAdapter,
    PROTOCOL_MAIN,
    PROTOCOL_UPSTREAM_RESAMPLE,
    load_craft_structures,
)
from socialrsi.adapters.benchmarks.craft.upstream import load_structures_20, load_upstream_modules
from socialrsi.core.models import Action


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
