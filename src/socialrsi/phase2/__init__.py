"""Phase 2 environments, exact game-tree solvers, programmatic opponents, and negotiation testbeds."""

from socialrsi.phase2.negotiation_env import (
    NegScenario,
    ScriptedNegPartner,
    build_default_neg_scenarios,
    parse_neg_action,
)
from socialrsi.phase2.poker_env import (
    CARD_NAMES,
    RANK_NAMES,
    PokerDeal,
    apply_poker_deal,
    format_poker_observation,
    friendly_to_action_id,
    get_legal_friendly_actions,
    parse_belief_json,
    parse_poker_action,
    sample_paired_deals,
)
from socialrsi.phase2.poker_opponents import (
    MidMatchSwitchOpponent,
    build_opponent_pool,
)
from socialrsi.phase2.poker_solver import (
    DecisionAnalysis,
    SolverOracle,
    TabularPolicyWrapper,
    exact_ev,
    solve_or_load_near_gto,
)

__all__ = [
    "CARD_NAMES",
    "RANK_NAMES",
    "PokerDeal",
    "apply_poker_deal",
    "format_poker_observation",
    "friendly_to_action_id",
    "get_legal_friendly_actions",
    "parse_belief_json",
    "parse_poker_action",
    "sample_paired_deals",
    "DecisionAnalysis",
    "SolverOracle",
    "TabularPolicyWrapper",
    "exact_ev",
    "solve_or_load_near_gto",
    "MidMatchSwitchOpponent",
    "build_opponent_pool",
    "NegScenario",
    "ScriptedNegPartner",
    "build_default_neg_scenarios",
    "parse_neg_action",
]
