"""Shared Social-ToM agent methods (A, T, H, C, CAC) and unified budget helpers."""
from __future__ import annotations

from typing import Any

from socialrsi.agents.social_tom.cac_hanabi import CACHanabiAgent
from socialrsi.agents.social_tom.hypothetical_minds import HypotheticalMindsAgent
from socialrsi.agents.social_tom.methods import (
    ALIAS_TO_METHOD,
    ALL_METHODS,
    FOUR_METHODS,
    HANABI_FIVE_METHODS,
    METHOD_ADAPTATION_NOTES,
    METHOD_CAC_HANABI,
    METHOD_HYPOTHETICAL_MINDS,
    METHOD_RESPONSE_TEXT,
    TEXT_VARIANTS,
    METHOD_SOCIALEXEC,
    METHOD_DOMAIN_TOOLS,
    METHOD_SOCIALEXEC_DOMAIN,
    SOCIALEXEC_CONTROLS,
    METHOD_SOCIALEXEC_BASH,
    WORKSPACE_METHODS,
    METHOD_TEXT_BASE,
    METHOD_TOM_GUIDE,
    METHOD_TO_ALIAS,
    SOCIAL_TOM_BUDGET_POLICY,
    TurnBudgetMeter,
    allowed_methods_for_benchmark,
    method_alias,
    resolve_method_id,
)
from socialrsi.agents.social_tom.text_base import TextBaseAgent
from socialrsi.agents.social_tom.tom_guide import ToMGuideAgent
from socialrsi.agents.social_tom.turn_utils import TurnDecisionResult
from socialrsi.agents.social_tom.workspace_c import SocialExecWorkspaceAgent
from socialrsi.core.models import BudgetPolicy


def build_social_tom_agent(
    *,
    method_id: str,
    benchmark: str,
    episode_key: str,
    seat_name: str,
    call_model: Any,
    model: str,
    reasoning_effort: str = "low",
    docker_image: str = "socialexec-ci:py312",
    semaphore: Any = None,
    smoke_probe_bash: bool = False,
    budget_policy: BudgetPolicy = SOCIAL_TOM_BUDGET_POLICY,
) -> Any:
    """Instantiate an episode-scoped evaluated-seat agent for the requested method."""
    resolved = resolve_method_id(method_id, benchmark=benchmark)
    common = dict(call_model=call_model, model=model, reasoning_effort=reasoning_effort, budget_policy=budget_policy)
    if resolved in (METHOD_TEXT_BASE, *TEXT_VARIANTS):
        return TextBaseAgent(method_id=resolved, **common)
    if resolved == METHOD_TOM_GUIDE:
        return ToMGuideAgent(**common)
    if resolved == METHOD_HYPOTHETICAL_MINDS:
        return HypotheticalMindsAgent(**common)
    if resolved in WORKSPACE_METHODS or resolved == METHOD_DOMAIN_TOOLS:
        return SocialExecWorkspaceAgent(
            method_id=resolved,
            episode_key=episode_key,
            seat_name=seat_name,
            **common,
            docker_image=docker_image,
            semaphore=semaphore,
            smoke_probe_bash=smoke_probe_bash,
        )
    if resolved == METHOD_CAC_HANABI:
        return CACHanabiAgent(**common)
    raise ValueError(f"Unsupported method_id {resolved!r}")


__all__ = [
    "ALIAS_TO_METHOD",
    "ALL_METHODS",
    "CACHanabiAgent",
    "FOUR_METHODS",
    "HANABI_FIVE_METHODS",
    "HypotheticalMindsAgent",
    "METHOD_ADAPTATION_NOTES",
    "METHOD_CAC_HANABI",
    "METHOD_HYPOTHETICAL_MINDS",
    "METHOD_SOCIALEXEC",
    "METHOD_DOMAIN_TOOLS",
    "METHOD_SOCIALEXEC_DOMAIN",
    "SOCIALEXEC_CONTROLS",
    "METHOD_SOCIALEXEC_BASH",
    "WORKSPACE_METHODS",
    "METHOD_TEXT_BASE",
    "METHOD_TOM_GUIDE",
    "METHOD_TO_ALIAS",
    "SOCIAL_TOM_BUDGET_POLICY",
    "SocialExecWorkspaceAgent",
    "TextBaseAgent",
    "ToMGuideAgent",
    "TurnBudgetMeter",
    "TurnDecisionResult",
    "allowed_methods_for_benchmark",
    "build_social_tom_agent",
    "method_alias",
    "resolve_method_id",
]
