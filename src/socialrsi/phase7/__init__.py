"""SocialRSI Phase 7: Rule-faithful formalization, provenance tracking, and interval/incomparable branch solving."""

from socialrsi.phase7.ci_observations_v7 import (
    extract_ci_visible_observations_v7,
    format_visible_observations_block_v7,
)
from socialrsi.capabilities.domain_rules import (
    AllocationPayoffResult,
    PublicRuleContext,
    parse_public_rule_context,
    recompute_allocation_payoff,
)
from socialrsi.phase7.evidence_tools_v7 import (
    EvidenceWorkspaceV7,
    FormalizeArgsV7,
    P7_ARMS,
    P7_SOLVER_ARMS,
    addendum_v7,
    load_shared_skill_v7_text,
)

__all__ = [
    "AllocationPayoffResult",
    "EvidenceWorkspaceV7",
    "FormalizeArgsV7",
    "P7_ARMS",
    "P7_SOLVER_ARMS",
    "PublicRuleContext",
    "addendum_v7",
    "extract_ci_visible_observations_v7",
    "format_visible_observations_block_v7",
    "load_shared_skill_v7_text",
    "parse_public_rule_context",
    "recompute_allocation_payoff",
]
