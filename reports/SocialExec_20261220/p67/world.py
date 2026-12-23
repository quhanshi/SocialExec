"""Native initialization, visible action verification and replay on the registered conditions."""
from __future__ import annotations

from contextlib import contextmanager
import json

from reports.SocialExec_20261220.p65.diagnose import native
from socialrsi.experiments.social_tom_prefix import ADAPTERS
from .design import HERE, canonical, design, read


@contextmanager
def opening(row):
    game, seat = row["benchmark"], row["evaluated_seat"]
    engine = ADAPTERS[game]()
    state = engine.initialize(row, seed=row["env_seed"])
    try:
        spec = getattr(state, {"ct": "board_spec", "rhs": "seed_spec", "hanabi": "deck_spec"}[game])
        assert spec.split == row["split"] and spec.split in ("holdout", "screen")
        assert spec.opening_sha256() == row["opening_sha256"]
        if game == "rhs":
            assert state.seed == spec.env_seed + row["repeat"] * 1000 == row["env_seed"]
        if game == "hanabi":
            assert state.seed == spec.deck_seed == row["env_seed"]
        if game == "ct":
            assert spec.board_index == row["env_seed"]
        if engine.current_actor(state) != seat:
            engine.advance_non_evaluated(state, None)
        yield engine, state
    finally:
        if hasattr(engine, "close_state"):
            engine.close_state(state)


def advance(engine, state, seat, payload):
    assert not engine.is_terminal(state) and engine.current_actor(state) == seat
    move = native(engine, state, seat, payload)
    before = (state.misfires, state.critical_discards) if engine.name == "hanabi" else None
    engine.execute_action(state, move)
    info = {}
    if engine.name == "hanabi":
        info["misfire"] = state.misfires - before[0]
        info["critical"] = int(payload["action_type"] == "DISCARD") * (state.critical_discards - before[1])
    if engine.name == "rhs":
        info["payoff"] = state.history[-1]["eval_payoff"]
    if not engine.is_terminal(state) and engine.current_actor(state) != seat:
        engine.advance_non_evaluated(state, None)
    return info


def outcome(engine, state):
    assert engine.is_terminal(state)
    native_score = engine.score(state)
    return float(native_score["primary_score"]), native_score["termination_reason"]


def record(t, arm, moves, info, score, end):
    assert len(moves) == len(info)
    return dict(pair=t["pair_key"], arm=arm, opening=t["opening_sha256"], moves=moves,
                info=info, score=score, end=end, moves_sha256=canonical(moves))


def replay(task, arm, moves, score, end):
    seat = task["evaluated_seat"]
    with opening(task) as (engine, state):
        info = [advance(engine, state, seat, payload) for payload in moves]
        assert outcome(engine, state) == (float(score), end), (task["pair_key"], arm)
        return record(task, arm, moves, info, float(score), end)


def history():
    return read(HERE / "archive.json")["conditions"]


def records():
    return design()["local_rows"] + history()
