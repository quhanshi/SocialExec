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
    METHOD_SOCIALEXEC_BASH,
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
) -> Any:
    """Instantiate an episode-scoped evaluated-seat agent for the requested method."""
    resolved = resolve_method_id(method_id, benchmark=benchmark)
    if resolved == METHOD_TEXT_BASE:
        return TextBaseAgent(call_model=call_model, model=model, reasoning_effort=reasoning_effort)
    if resolved == METHOD_TOM_GUIDE:
        return ToMGuideAgent(call_model=call_model, model=model, reasoning_effort=reasoning_effort)
    if resolved == METHOD_HYPOTHETICAL_MINDS:
        return HypotheticalMindsAgent(call_model=call_model, model=model, reasoning_effort=reasoning_effort)
    if resolved == METHOD_SOCIALEXEC_BASH:
        return SocialExecWorkspaceAgent(
            episode_key=episode_key,
            seat_name=seat_name,
            call_model=call_model,
            model=model,
            reasoning_effort=reasoning_effort,
            docker_image=docker_image,
            semaphore=semaphore,
            smoke_probe_bash=smoke_probe_bash,
        )
    if resolved == METHOD_CAC_HANABI:
        return CACHanabiAgent(call_model=call_model, model=model, reasoning_effort=reasoning_effort)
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
    "METHOD_SOCIALEXEC_BASH",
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
