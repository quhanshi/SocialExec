"""Exact OpenSpiel CFR+ equilibrium solver, EV tree evaluator, and information-set Best-Response oracle."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pyspiel
from open_spiel.python import policy as osp_policy
from open_spiel.python.algorithms import best_response, cfr, exploitability

from socialrsi.adapters.benchmarks.interactive.poker_env import (
    RANK_NAMES,
    action_id_to_friendly,
    is_facing_bet,
    load_poker_game,
)


class TabularPolicyWrapper(osp_policy.Policy):
    """Serializable tabular OpenSpiel policy keyed by `information_state_string`."""

    def __init__(
        self,
        game: pyspiel.Game,
        table: dict[str, dict[int, float]],
        *,
        name: str = "tabular",
    ) -> None:
        super().__init__(game, list(range(game.num_players())))
        self.name = name
        self._table: dict[str, dict[int, float]] = {
            inf: {int(a): float(p) for a, p in dist.items()}
            for inf, dist in table.items()
        }

    def action_probabilities(
        self, state: pyspiel.State, player_id: int | None = None
    ) -> dict[int, float]:
        pid = state.current_player() if player_id is None else player_id
        legal = state.legal_actions(pid)
        if not legal:
            return {}
        inf = state.information_state_string(pid)
        stored = self._table.get(inf)
        if not stored:
            u = 1.0 / len(legal)
            return {a: u for a in legal}
        filtered = {a: float(stored.get(a, 0.0)) for a in legal}
        tot = sum(filtered.values())
        if tot <= 0.0:
            u = 1.0 / len(legal)
            return {a: u for a in legal}
        return {a: v / tot for a, v in filtered.items()}

    def to_json(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        serial = {
            "name": self.name,
            "game": self.game.get_type().short_name,
            "table": {inf: {str(a): p for a, p in dist.items()} for inf, dist in self._table.items()},
        }
        path.write_text(json.dumps(serial, indent=2), encoding="utf-8")

    @classmethod
    def from_json(cls, game: pyspiel.Game, path: Path) -> TabularPolicyWrapper:
        data = json.loads(path.read_text(encoding="utf-8"))
        table = {
            inf: {int(a): float(p) for a, p in dist.items()}
            for inf, dist in data["table"].items()
        }
        return cls(game, table, name=data.get("name", "loaded"))


def _policy_to_dict(game: pyspiel.Game, pol: osp_policy.Policy, *, name: str) -> TabularPolicyWrapper:
    table: dict[str, dict[int, float]] = {}

    def _walk(state: pyspiel.State) -> None:
        if state.is_terminal():
            return
        if state.is_chance_node():
            for a, _ in state.chance_outcomes():
                _walk(state.child(a))
            return
        pid = state.current_player()
        inf = state.information_state_string(pid)
        if inf not in table:
            probs = pol.action_probabilities(state, pid)
            table[inf] = {int(a): float(p) for a, p in probs.items()}
        for a in state.legal_actions():
            _walk(state.child(a))

    _walk(game.new_initial_state())
    return TabularPolicyWrapper(game, table, name=name)


def solve_or_load_near_gto(
    game_name: str = "leduc_poker",
    *,
    iterations: int = 800,
    cache_path: Path | None = None,
) -> tuple[TabularPolicyWrapper, float]:
    """Load cached CFR+ near-equilibrium policy or solve & serialize it."""
    game = load_poker_game(game_name)
    if cache_path is not None and cache_path.exists():
        pol = TabularPolicyWrapper.from_json(game, cache_path)
        nash = float(exploitability.nash_conv(game, pol))
        return pol, nash

    solver = cfr.CFRPlusSolver(game)
    for _ in range(iterations):
        solver.evaluate_and_update_policy()
    avg = solver.average_policy()
    wrapped = _policy_to_dict(game, avg, name=f"{game_name}_cfr_plus_{iterations}")
    nash = float(exploitability.nash_conv(game, wrapped))
    if cache_path is not None:
        wrapped.to_json(cache_path)
    return wrapped, nash


def exact_ev(
    game: pyspiel.Game,
    p0_policy: osp_policy.Policy,
    p1_policy: osp_policy.Policy,
) -> tuple[float, float]:
    """Exact game-tree expected returns `(ev_p0, ev_p1)` against fixed policies."""

    def _rec(state: pyspiel.State) -> np.ndarray:
        if state.is_terminal():
            return np.asarray(state.returns(), dtype=float)
        if state.is_chance_node():
            acc = np.zeros(2, dtype=float)
            for act, prob in state.chance_outcomes():
                acc += prob * _rec(state.child(act))
            return acc
        pid = state.current_player()
        pol = p0_policy if pid == 0 else p1_policy
        probs = pol.action_probabilities(state, pid)
        acc = np.zeros(2, dtype=float)
        for act, prob in probs.items():
            if prob > 0.0:
                acc += prob * _rec(state.child(act))
        return acc

    evs = _rec(game.new_initial_state())
    return float(evs[0]), float(evs[1])


@dataclass
class DecisionAnalysis:
    """Exact information-set decision and belief ground truth under known opponent policy."""

    infostate: str
    hero_seat: int
    q_values: dict[str, float]
    optimal_actions: list[str]
    best_action: str
    max_q: float
    min_q: float
    decision_gap_q: float
    posterior_opp_rank: dict[str, float]
    posterior_opp_aggression: float | None
    unreachable_infostate: bool

    def regret(self, chosen_action: str | None) -> float | None:
        if chosen_action is None or chosen_action not in self.q_values:
            return None
        return float(self.max_q - self.q_values[chosen_action])

    def is_optimal(self, chosen_action: str | None, eps: float = 0.05) -> bool | None:
        if chosen_action is None or chosen_action not in self.q_values:
            return None
        return float(self.max_q - self.q_values[chosen_action]) <= eps


class SolverOracle:
    """Exact counterfactual Bayesian posterior and Best-Response evaluator per opponent."""

    def __init__(self, game_name: str, opp_policy: osp_policy.Policy, *, opt_eps: float = 0.05) -> None:
        self.game_name = game_name
        self.game = load_poker_game(game_name)
        self.opp_policy = opp_policy
        self.opt_eps = opt_eps
        self._br_by_seat: dict[int, best_response.BestResponsePolicy] = {}

    def best_response_policy(self, hero_seat: int) -> best_response.BestResponsePolicy:
        if hero_seat not in self._br_by_seat:
            self._br_by_seat[hero_seat] = best_response.BestResponsePolicy(
                self.game, hero_seat, self.opp_policy
            )
        return self._br_by_seat[hero_seat]

    def max_exploitable_ev(self, hero_seat: int) -> float:
        """Expected return per hand of the exact Best Response playing `hero_seat` against `opp_policy`."""
        br = self.best_response_policy(hero_seat)
        if hero_seat == 0:
            ev0, _ = exact_ev(self.game, br, self.opp_policy)
            return ev0
        _, ev1 = exact_ev(self.game, self.opp_policy, br)
        return ev1

    def avg_exploitable_ev(self) -> float:
        """Seat-averaged Best-Response EV against `opp_policy` (equals exploitability when opp is fixed)."""
        return 0.5 * (self.max_exploitable_ev(0) + self.max_exploitable_ev(1))

    def analyze_decision_state(self, state: pyspiel.State, hero_seat: int) -> DecisionAnalysis:
        """Compute exact counterfactual posterior and information-set Q*(I, a) at `state`."""
        br = self.best_response_policy(hero_seat)
        infostate = state.information_state_string(hero_seat)
        opp_seat = 1 - hero_seat
        facing = is_facing_bet(self.game_name, state, hero_seat)
        legal_ids = state.legal_actions(hero_seat)
        rank_map = RANK_NAMES[self.game_name]

        pairs = br.infosets.get(infostate) or [(state, 1.0)]
        total_cf = sum(float(p) for _, p in pairs)
        unreachable = total_cf <= 1e-12
        weights = [1.0 / len(pairs) for _ in pairs] if unreachable else [float(p) / total_cf for _, p in pairs]

        # Exact Bayesian posterior over opponent private card rank given public + hero private info
        rank_probs: dict[str, float] = {"J": 0.0, "Q": 0.0, "K": 0.0}
        for (ws, _), w in zip(pairs, weights):
            opp_card = int(ws.history()[opp_seat])
            rank_probs[rank_map[opp_card]] += w

        # Exact Q*(I, a) aggregated over the information set weighted by counterfactual reach!
        q_by_friendly: dict[str, float] = {}
        for aid in legal_ids:
            fname = action_id_to_friendly(self.game_name, aid, facing)
            q_val = sum(w * float(br.q_value(ws, aid)) for (ws, _), w in zip(pairs, weights))
            q_by_friendly[fname] = float(q_val)

        # Also measure opponent's counterfactual probability of betting/raising if hero checks/calls first
        agg_probs: list[tuple[float, float]] = []
        passive_act = next((aid for aid in legal_ids if action_id_to_friendly(self.game_name, aid, facing) in ("check", "call")), None)
        aggr_act = next((aid for aid in legal_ids if action_id_to_friendly(self.game_name, aid, facing) in ("bet", "raise")), None)
        probe_child_act = aggr_act if aggr_act is not None else passive_act
        opp_aggr_prob: float | None = None
        if probe_child_act is not None:
            tot_w = 0.0
            agg_w = 0.0
            for (ws, _), w in zip(pairs, weights):
                ch = ws.child(probe_child_act)
                if not ch.is_terminal() and not ch.is_chance_node() and ch.current_player() == opp_seat:
                    opp_dist = self.opp_policy.action_probabilities(ch, opp_seat)
                    raise_id = 1 if self.game_name == "kuhn_poker" else 2
                    agg_w += w * float(opp_dist.get(raise_id, 0.0))
                    tot_w += w
            if tot_w > 1e-9:
                opp_aggr_prob = float(agg_w / tot_w)
                agg_probs.append((agg_w, tot_w))

        max_q = max(q_by_friendly.values())
        min_q = min(q_by_friendly.values())
        best_action = max(q_by_friendly.items(), key=lambda kv: kv[1])[0]
        optimal_actions = [a for a, q in q_by_friendly.items() if (max_q - q) <= self.opt_eps]

        return DecisionAnalysis(
            infostate=infostate,
            hero_seat=hero_seat,
            q_values=q_by_friendly,
            optimal_actions=optimal_actions,
            best_action=best_action,
            max_q=float(max_q),
            min_q=float(min_q),
            decision_gap_q=float(max_q - min_q),
            posterior_opp_rank=rank_probs,
            posterior_opp_aggression=opp_aggr_prob,
            unreachable_infostate=unreachable,
        )
