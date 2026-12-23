"""Shared Social-ToM agent methods (A, T, H, C, CAC) and unified budget helpers."""
from __future__ import annotations

from typing import Any

from socialrsi.workspace.initial import InitialWorkspace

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
from socialrsi.agents.social_tom.review import ReviewOptions
from socialrsi.agents.social_tom.text_base import TextBaseAgent
from socialrsi.agents.social_tom.tom_guide import ToMGuideAgent
from socialrsi.agents.social_tom.turn_utils import TurnDecisionResult
from socialrsi.agents.social_tom.workspace_c import SocialExecWorkspaceAgent
from socialrsi.core.models import BudgetPolicy
from .baseline_specs import BASELINES, LOCAL_METHODS, FrozenProgram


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
    control_revision: int | None = None,
    review_options: ReviewOptions | None = None,
    actor_seed: int = 0,
    program: FrozenProgram | None = None,
    initial_workspace: InitialWorkspace | None = None,
) -> Any:
    """Instantiate an episode-scoped evaluated-seat agent for the requested method."""
    resolved = resolve_method_id(method_id, benchmark=benchmark)
    if initial_workspace is not None and (resolved != METHOD_SOCIALEXEC or control_revision is not None):
        raise ValueError("An initial workspace requires standard SocialExec without a control revision")
    if control_revision in (16, 17, 18):
        allowed = (METHOD_SOCIALEXEC, METHOD_SOCIALEXEC_DOMAIN) if control_revision == 16 else (METHOD_SOCIALEXEC_DOMAIN,)
        if (resolved not in allowed
                or benchmark not in ("ct", "rhs", "hanabi") or review_options is not None):
            raise ValueError(f"Invalid R{control_revision} treatment or review options")
    elif control_revision is not None and (control_revision not in (12, 13, 14, 15)
                                         or resolved not in SOCIALEXEC_CONTROLS
                                         or benchmark not in ("ct", "rhs") and
                                         not (control_revision == 15 and benchmark == "hanabi")):
        raise ValueError("Unknown SocialExec control revision, benchmark or arm")
    if review_options is not None and (control_revision != 15 or not isinstance(review_options, ReviewOptions)):
        raise ValueError("Review options require the R15 controls")
    common = dict(call_model=call_model, model=model, reasoning_effort=reasoning_effort, budget_policy=budget_policy)
    if resolved in LOCAL_METHODS:
        from .local_baselines import LocalAgent
        return LocalAgent(resolved, benchmark, budget_policy, actor_seed, program, docker_image, semaphore)
    if resolved in BASELINES:
        from .inference_baselines import InferenceAgent
        return InferenceAgent(resolved, docker_image=docker_image, semaphore=semaphore, seed=actor_seed, **common)
    if control_revision == 15:
        common["review_options"] = review_options or ReviewOptions()
    if resolved in (METHOD_TEXT_BASE, *TEXT_VARIANTS):
        return TextBaseAgent(method_id=resolved, benchmark=benchmark, seat=seat_name, **common)
    if resolved == METHOD_TOM_GUIDE:
        return ToMGuideAgent(**common)
    if resolved == METHOD_HYPOTHETICAL_MINDS:
        return HypotheticalMindsAgent(**common)
    if resolved in WORKSPACE_METHODS or resolved == METHOD_DOMAIN_TOOLS:
        agent = SocialExecWorkspaceAgent(
            method_id=resolved,
            episode_key=episode_key,
            seat_name=seat_name,
            **common,
            docker_image=docker_image,
            semaphore=semaphore,
            smoke_probe_bash=smoke_probe_bash,
            control_revision=control_revision,
            benchmark=benchmark,
        )
        if initial_workspace is not None:
            agent.workspace.install_initial(initial_workspace, benchmark)
        return agent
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
    "ReviewOptions",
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
