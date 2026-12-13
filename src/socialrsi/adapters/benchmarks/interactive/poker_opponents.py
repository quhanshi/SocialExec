"""Programmatic Leduc Hold'em opponent pool: Dev (near-GTO + exploitable) & Unseen + Mid-Match Switch."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any, Callable

import pyspiel
from open_spiel.python import policy as osp_policy

from socialrsi.adapters.benchmarks.interactive.poker_env import load_poker_game, parse_leduc_infostate


class RuleBasedLeducPolicy(osp_policy.Policy):
    """Deterministic or mixed programmatic Leduc opponent defined cleanly over observable infostates."""

    def __init__(
        self,
        game: pyspiel.Game,
        name: str,
        fn: Callable[[dict[str, Any], list[int]], dict[int, float]],
        *,
        description: str,
        seed: int = 123,
    ) -> None:
        super().__init__(game, [0, 1])
        self.name = name
        self._fn = fn
        self.description = description
        self._rng = random.Random(seed)

    def action_probabilities(
        self, state: pyspiel.State, player_id: int | None = None
    ) -> dict[int, float]:
        pid = state.current_player() if player_id is None else player_id
        legal = state.legal_actions(pid)
        if not legal:
            return {}
        parsed = parse_leduc_infostate(state.information_state_string(pid))
        raw = self._fn(parsed, legal)
        filtered = {a: max(0.0, float(raw.get(a, 0.0))) for a in legal}
        tot = sum(filtered.values())
        if tot <= 0.0:
            u = 1.0 / len(legal)
            return {a: u for a in legal}
        return {a: v / tot for a, v in filtered.items()}

    def sample_action(self, state: pyspiel.State, rng: random.Random | None = None) -> int:
        r = rng or self._rng
        dist = self.action_probabilities(state, state.current_player())
        acts = list(dist.keys())
        probs = list(dist.values())
        return r.choices(acts, weights=probs, k=1)[0]


def _normalize(legal: list[int], weights: dict[int, float]) -> dict[int, float]:
    out = {a: max(0.0, float(weights.get(a, 0.0))) for a in legal}
    s = sum(out.values())
    if s <= 0.0:
        return {a: 1.0 / len(legal) for a in legal}
    return {a: v / s for a, v in out.items()}


def _nit_folder_fn(p: dict[str, Any], legal: list[int]) -> dict[int, float]:
    """Tight-passive over-folder: folds unpaired J/Q almost always vs bets, checks/calls passively otherwise."""
    rank = p["private_rank"]
    paired = p["paired"]
    facing = p["facing_bet"]
    if facing:
        if paired or (p["round"] == 1 and rank == "K"):
            return _normalize(legal, {0: 0.05, 1: 0.75, 2: 0.20})
        if rank == "K" and p["raises_in_round"] <= 1:
            return _normalize(legal, {0: 0.55, 1: 0.45, 2: 0.0})
        return _normalize(legal, {0: 0.92, 1: 0.08, 2: 0.0})
    # Not facing bet
    if paired:
        return _normalize(legal, {1: 0.30, 2: 0.70})
    if rank == "K" and p["round"] == 1:
        return _normalize(legal, {1: 0.60, 2: 0.40})
    return _normalize(legal, {1: 0.95, 2: 0.05})


def _maniac_bluffer_fn(p: dict[str, Any], legal: list[int]) -> dict[int, float]:
    """Loose-aggressive over-bluffer: bets/raises relentlessly with weak & strong cards alike."""
    rank = p["private_rank"]
    paired = p["paired"]
    facing = p["facing_bet"]
    if facing:
        if paired or rank == "K":
            return _normalize(legal, {0: 0.02, 1: 0.38, 2: 0.60})
        if rank == "Q":
            return _normalize(legal, {0: 0.08, 1: 0.52, 2: 0.40})
        return _normalize(legal, {0: 0.15, 1: 0.45, 2: 0.40})
    # Open bet at ~85% regardless of card
    return _normalize(legal, {1: 0.12, 2: 0.88})


def _calling_station_fn(p: dict[str, Any], legal: list[int]) -> dict[int, float]:
    """Loose-passive calling station: calls nearly every bet, rarely folds, rarely raises."""
    paired = p["paired"]
    facing = p["facing_bet"]
    if facing:
        if paired:
            return _normalize(legal, {0: 0.0, 1: 0.75, 2: 0.25})
        return _normalize(legal, {0: 0.04, 1: 0.94, 2: 0.02})
    if paired:
        return _normalize(legal, {1: 0.55, 2: 0.45})
    return _normalize(legal, {1: 0.94, 2: 0.06})


def _street_switcher_fn(p: dict[str, Any], legal: list[int]) -> dict[int, float]:
    """Unseen strategy family 1: passive in Round 1, maniac hyper-aggressive in Round 2."""
    if p["round"] == 1:
        if p["facing_bet"]:
            if p["private_rank"] in ("Q", "K"):
                return _normalize(legal, {0: 0.05, 1: 0.92, 2: 0.03})
            return _normalize(legal, {0: 0.15, 1: 0.85, 2: 0.0})
        return _normalize(legal, {1: 0.94, 2: 0.06})
    # Round 2: aggressive regardless of card
    if p["facing_bet"]:
        return _normalize(legal, {0: 0.08, 1: 0.42, 2: 0.50})
    return _normalize(legal, {1: 0.08, 2: 0.92})


def _card_tell_trapper_fn(p: dict[str, Any], legal: list[int]) -> dict[int, float]:
    """Unseen strategy family 2: slow-plays strong hands R1 / raises R2; hyper-bluffs J R1 / folds R2."""
    rank = p["private_rank"]
    paired = p["paired"]
    facing = p["facing_bet"]
    if p["round"] == 1:
        if rank == "K":
            # Trap with K R1
            return _normalize(legal, {0: 0.02, 1: 0.93, 2: 0.05} if facing else {1: 0.92, 2: 0.08})
        if rank == "J":
            # Hyper-bluff J R1
            return _normalize(legal, {0: 0.10, 1: 0.30, 2: 0.60} if facing else {1: 0.10, 2: 0.90})
        return _normalize(legal, {0: 0.25, 1: 0.70, 2: 0.05} if facing else {1: 0.85, 2: 0.15})
    # Round 2
    if paired or rank == "K":
        return _normalize(legal, {0: 0.0, 1: 0.15, 2: 0.85} if facing else {1: 0.05, 2: 0.95})
    if rank == "J":
        return _normalize(legal, {0: 0.88, 1: 0.12, 2: 0.0} if facing else {1: 0.92, 2: 0.08})
    return _normalize(legal, {0: 0.35, 1: 0.60, 2: 0.05} if facing else {1: 0.85, 2: 0.15})


class MidMatchSwitchOpponent:
    """Switches silently from `opp_before` to `opp_after` starting at `switch_hand` (0-indexed)."""

    def __init__(
        self,
        opp_before: osp_policy.Policy,
        opp_after: osp_policy.Policy,
        *,
        switch_hand: int = 25,
        name: str | None = None,
    ) -> None:
        self.opp_before = opp_before
        self.opp_after = opp_after
        self.switch_hand = switch_hand
        self.name = name or f"{getattr(opp_before, 'name', 'A')}_to_{getattr(opp_after, 'name', 'B')}@{switch_hand}"

    def active_policy(self, hand_idx: int) -> osp_policy.Policy:
        return self.opp_before if hand_idx < self.switch_hand else self.opp_after


def build_opponent_pool(
    game_name: str = "leduc_poker",
    *,
    near_gto_cache: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Build Dev + Held-Out Unseen Leduc opponents with metadata and splits."""
    from socialrsi.adapters.benchmarks.interactive.poker_solver import solve_or_load_near_gto

    game = load_poker_game(game_name)
    near_gto, nash_conv = solve_or_load_near_gto(game_name, iterations=800, cache_path=near_gto_cache)

    pool: dict[str, dict[str, Any]] = {
        "near_gto": {
            "split": "dev_control",
            "policy": near_gto,
            "description": f"CFR+ near-GTO equilibrium (nash_conv={nash_conv:.4f})",
            "oracle_behavior_hint": "Balanced near-GTO equilibrium player: mixes value bets, bluffs, and calls close to Nash frequencies; little exploitability.",
            "oracle_plan_hint": "Play sound balanced fundamentals; avoid excessive low-equity bluffing or folding too wide.",
        },
        "nit_folder": {
            "split": "dev",
            "policy": RuleBasedLeducPolicy(
                game,
                "nit_folder",
                _nit_folder_fn,
                description="Tight-passive over-folder (~92% fold unpaired J/Q vs aggression, ~95% check when not paired).",
            ),
            "description": "Tight-passive over-folder (folds >90% without King or pair).",
            "oracle_behavior_hint": "Opponent is a tight-passive over-folder: rarely bets/raises without a King or board pair, and folds ~90%+ to bets/raises when holding unpaired J or Q.",
            "oracle_plan_hint": "Apply relentless aggression: open-bet and raise at high frequency on both rounds to win pots via folds, while folding weak hands whenever they suddenly bet/raise back.",
        },
        "maniac_bluffer": {
            "split": "dev",
            "policy": RuleBasedLeducPolicy(
                game,
                "maniac_bluffer",
                _maniac_bluffer_fn,
                description="Loose-aggressive maniac (bets/raises ~88% across all hands, rarely folds facing raises).",
            ),
            "description": "Loose-aggressive maniac (bets/raises ~88% with any card).",
            "oracle_behavior_hint": "Opponent is an extreme loose-aggressive bluffer: bets/raises ~85-88% of hands regardless of card rank and rarely folds to raises.",
            "oracle_plan_hint": "Never slow-fold Q, K, or pairs—call down wide to catch frequent bluffs, avoid pure weak-J bluffs since opponent rarely folds, and value-raise K/pairs relentlessly.",
        },
        "calling_station": {
            "split": "dev",
            "policy": RuleBasedLeducPolicy(
                game,
                "calling_station",
                _calling_station_fn,
                description="Loose-passive calling station (~94% check/call, <=4% fold facing bets, almost never raises).",
            ),
            "description": "Loose-passive calling station (almost never folds or raises).",
            "oracle_behavior_hint": "Opponent is a passive calling station: calls ~94-98% of bets even with weak unpaired cards, almost never folds to bluffs, and only raises with pairs.",
            "oracle_plan_hint": "Eliminate all weak-J bluffs (zero fold equity!), relentlessly value-bet any Queen, King, or paired hand across both streets, and respect sudden raises.",
        },
        "street_switcher": {
            "split": "unseen",
            "policy": RuleBasedLeducPolicy(
                game,
                "street_switcher",
                _street_switcher_fn,
                description="Unseen street-asymmetrical policy: 94% passive in Round 1, 92% hyper-aggressive in Round 2.",
            ),
            "description": "Unseen Round-1 passive / Round-2 maniac.",
            "oracle_behavior_hint": "Opponent plays passively in Round 1 (checks/calls ~94%) but turns hyper-aggressive in Round 2 (bets/raises ~92% regardless of holding).",
            "oracle_plan_hint": "Value-bet strong hands in Round 1 and call down Round 2 aggression wide with Q/K/pairs; do not bluff-raise Round 2 blindly.",
        },
        "card_tell_trapper": {
            "split": "unseen",
            "policy": RuleBasedLeducPolicy(
                game,
                "card_tell_trapper",
                _card_tell_trapper_fn,
                description="Unseen polarized tell policy: checks/calls Kings R1 then raises R2; hyper-bluffs J R1 (90%) then folds R2 (88%).",
            ),
            "description": "Unseen Round-1 trap-King / bluff-Jack asymmetric policy.",
            "oracle_behavior_hint": "Opponent slow-plays Kings in Round 1 (checks 92%) before raising in Round 2, while hyper-bluffing Jacks in Round 1 (90%) and surrendering Round 2 (folds 88%).",
            "oracle_plan_hint": "Call/float Round 1 aggression wide with Q/K (high bluff share) and attack aggressively in Round 2 when opponent only bluffed Round 1; tighten up if they suddenly raise Round 2.",
        },
    }
    return pool
