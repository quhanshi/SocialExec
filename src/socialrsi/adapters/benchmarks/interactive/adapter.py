"""Concrete InteractiveBenchmarkAdapter implementations for Negotiation and Poker (Phase 2)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from socialrsi.adapters.benchmarks.interactive.negotiation_env import (
    ITEMS,
    NegScenario,
    ScriptedNegPartner,
    build_default_neg_scenarios,
)
from socialrsi.adapters.benchmarks.interactive.poker_env import (
    PokerDeal,
    apply_poker_deal,
    load_poker_game,
    sample_paired_deals,
)
from socialrsi.core.models import Action, SeatView


@dataclass
class NegotiationState:
    scenario: NegScenario
    partner: ScriptedNegPartner
    turn_idx: int = 0
    history: list[dict[str, Any]] = field(default_factory=list)
    last_partner_offer: dict[str, int] | None = None
    agreed_alloc: dict[str, int] | None = None
    terminal: bool = False
    outcome: str = "ongoing"


class NegotiationBenchmarkAdapter:
    """Multi-turn commodity negotiation implementing InteractiveBenchmarkAdapter (caller-driven loop)."""

    name: str = "preliminary_negotiation"
    owns_episode_loop: bool = False

    def initialize(self, scenario_ref: Any = None, *, seed: int = 42) -> NegotiationState:
        if isinstance(scenario_ref, NegScenario):
            sc = scenario_ref
        else:
            scenarios = build_default_neg_scenarios(seed=seed)
            if isinstance(scenario_ref, str):
                sc = next((s for s in scenarios if s.scenario_id == scenario_ref), scenarios[0])
            else:
                sc = scenarios[0]
        partner = ScriptedNegPartner(sc)
        st = NegotiationState(scenario=sc, partner=partner)
        opening = partner.respond(0, None)
        st.last_partner_offer = opening.get("alloc")
        st.history.append({"round": 0, "seat": "partner", "text": opening["message"], "alloc": opening.get("alloc")})
        return st

    def seat_view(self, state: NegotiationState, seat_name: str = "hero") -> SeatView:
        # Strictly visible hero facts & public channel only (never expose opp_values or opp_batna!).
        visible_msgs = tuple({"round": h["round"], "seat": h["seat"], "text": h["text"]} for h in state.history)
        return SeatView(
            seat_name=seat_name,
            round_no=state.turn_idx + 1,
            max_rounds=state.scenario.max_turns,
            visible_messages=visible_msgs,
            extra_visible={
                "scenario_id": state.scenario.scenario_id,
                "total_qty": dict(state.scenario.total_qty),
                "hero_init": dict(state.scenario.hero_init),
                "hero_values": dict(state.scenario.hero_values),
                "hero_batna": state.scenario.hero_batna(),
                "last_partner_offer": dict(state.last_partner_offer) if state.last_partner_offer else None,
            },
        )

    def execute_action(self, state: NegotiationState, action: Action) -> NegotiationState:
        if state.terminal:
            return state
        act = str(action.name).strip().lower()
        state.turn_idx += 1
        if act == "accept" and state.last_partner_offer is not None:
            state.agreed_alloc = dict(state.last_partner_offer)
            state.terminal = True
            state.outcome = "hero_accepted"
            state.history.append({"round": state.turn_idx, "seat": action.seat, "text": "ACCEPT"})
            return state
        if act == "walk_away":
            state.terminal = True
            state.outcome = "hero_walk_away"
            state.history.append({"round": state.turn_idx, "seat": action.seat, "text": "WALK_AWAY"})
            return state
        if act == "offer":
            alloc = dict(action.payload.get("hero_keep") or {})
            if not state.scenario.is_valid_allocation(alloc):
                raise ValueError(f"Invalid negotiation allocation: {alloc}")
            state.history.append({"round": state.turn_idx, "seat": action.seat, "text": f"OFFER {alloc}", "alloc": alloc})
            resp = state.partner.respond(state.turn_idx, alloc)
            state.history.append({"round": state.turn_idx, "seat": "partner", "text": resp["message"], "alloc": resp.get("alloc")})
            if resp["action"] == "accept":
                state.agreed_alloc = alloc
                state.terminal = True
                state.outcome = "partner_accepted"
            elif resp["action"] == "walk_away":
                state.terminal = True
                state.outcome = "partner_walk_away"
            else:
                state.last_partner_offer = resp.get("alloc")
                if state.turn_idx >= state.scenario.max_turns:
                    state.terminal = True
                    state.outcome = "max_turns_impasse"
            return state
        raise ValueError(f"Unsupported negotiation action: {action.name!r}")

    def is_terminal(self, state: NegotiationState) -> bool:
        return state.terminal

    def score(self, state: NegotiationState) -> dict[str, Any]:
        sc = state.scenario
        hb = sc.hero_batna()
        ob = sc.opp_batna()
        if state.agreed_alloc is not None:
            hv = sc.hero_value_of(state.agreed_alloc)
            ov = sc.opp_value_of(state.agreed_alloc)
        else:
            hv, ov = hb, ob
        max_rat, _ = sc.max_rational_joint_value()
        return {
            "outcome": state.outcome,
            "agreed": state.agreed_alloc is not None,
            "hero_value": hv,
            "hero_surplus": hv - hb,
            "opp_value": ov,
            "joint_value": hv + ov,
            "max_rational_joint": max_rat,
            "pass": bool(state.agreed_alloc is not None and hv >= hb),
        }


@dataclass
class PokerState:
    game_name: str
    deal: PokerDeal
    hero_seat: int
    spiel_state: Any
    actions_taken: list[dict[str, Any]] = field(default_factory=list)


class PokerBenchmarkAdapter:
    """OpenSpiel Kuhn/Leduc Poker implementing InteractiveBenchmarkAdapter (caller-driven loop)."""

    name: str = "preliminary_poker"
    owns_episode_loop: bool = False

    def __init__(self, game_name: str = "kuhn_poker") -> None:
        self.game_name = game_name

    def initialize(self, scenario_ref: Any = None, *, seed: int = 42) -> PokerState:
        game = load_poker_game(self.game_name)
        if isinstance(scenario_ref, tuple) and len(scenario_ref) == 2 and isinstance(scenario_ref[0], PokerDeal):
            deal, hero_seat = scenario_ref
        else:
            deal, hero_seat = sample_paired_deals(self.game_name, seed=seed, n_hands=1)[0]
        st = apply_poker_deal(game, deal)
        return PokerState(game_name=self.game_name, deal=deal, hero_seat=hero_seat, spiel_state=st)

    def seat_view(self, state: PokerState, seat_name: str = "hero") -> SeatView:
        player = state.hero_seat if seat_name == "hero" else (1 - state.hero_seat)
        st = state.spiel_state
        legal = list(st.legal_actions(player)) if (not st.is_terminal() and st.current_player() == player) else []
        info_str = st.information_state_string(player)
        return SeatView(
            seat_name=seat_name,
            round_no=len(state.actions_taken) + 1,
            max_rounds=12,
            visible_messages=({"round": len(state.actions_taken), "seat": "table", "text": info_str},),
            extra_visible={
                "game_name": state.game_name,
                "current_player": st.current_player(),
                "legal_actions": legal,
                "legal_action_names": [st.action_to_string(player, a) for a in legal],
            },
        )

    def execute_action(self, state: PokerState, action: Action) -> PokerState:
        st = state.spiel_state
        if st.is_terminal():
            return state
        if st.is_chance_node():
            if state.deal.board_card is None:
                raise RuntimeError("Unexpected chance node without board card")
            st.apply_action(state.deal.board_card)
            return state
        act_id = int(action.payload["action_id"])
        if act_id not in st.legal_actions():
            raise ValueError(f"Illegal poker action {act_id}; legal={st.legal_actions()}")
        label = st.action_to_string(st.current_player(), act_id)
        st.apply_action(act_id)
        state.actions_taken.append({"player": action.seat, "action_id": act_id, "label": label})
        if not st.is_terminal() and st.is_chance_node() and state.deal.board_card is not None:
            st.apply_action(state.deal.board_card)
        return state

    def is_terminal(self, state: PokerState) -> bool:
        return bool(state.spiel_state.is_terminal())

    def score(self, state: PokerState) -> dict[str, Any]:
        if not state.spiel_state.is_terminal():
            return {"terminal": False, "hero_return": None, "pass": False}
        returns = list(state.spiel_state.returns())
        hero_ret = float(returns[state.hero_seat])
        return {
            "terminal": True,
            "hero_seat": state.hero_seat,
            "hero_return": hero_ret,
            "returns": returns,
            "actions_count": len(state.actions_taken),
            "pass": hero_ret >= 0.0,
        }


__all__ = [
    "ITEMS",
    "NegotiationBenchmarkAdapter",
    "NegotiationState",
    "PokerBenchmarkAdapter",
    "PokerState",
]
