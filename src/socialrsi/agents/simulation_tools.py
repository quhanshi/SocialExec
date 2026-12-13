"""Pluggable same-model self-review and perspective simulation tools (extension demo).

Demonstrates adding governed same-model subcall tools via declarative registration
(`ToolRegistry` + `RegisteredTool`) and experiment YAML config without modifying
the shared chat loop, CI adapter, runtime scheduler, or historical phase modules.

These tools are opt-in only and are NEVER attached to historical experiments by default.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from socialrsi.agents.registry import RegisteredTool, ToolContext, ToolRegistry
from socialrsi.core.models import BudgetPolicy

SELF_REVIEW_TOOL_NAME = "self_review"
PERSPECTIVE_SIMULATE_TOOL_NAME = "perspective_simulate"

SELF_REVIEW_DEFINITION: dict[str, Any] = {
    "name": SELF_REVIEW_TOOL_NAME,
    "description": (
        "Run one isolated same-model self-review on a draft public message using only "
        "public channel history and explicitly labeled assumptions. Returns speculative "
        "critique only; never sends messages or modifies environment state."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "candidate_message": {
                "type": "string",
                "description": "Draft public channel message to review before deciding what to post.",
            },
            "assumptions": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Explicitly labeled speculative assumptions to stress-test.",
            },
        },
        "required": ["candidate_message"],
    },
}

PERSPECTIVE_SIMULATE_TOOL_NAME_DESC = (
    "Run one isolated same-model perspective simulation predicting how another seat might "
    "react to a draft public message, based strictly on public channel history and explicitly "
    "labeled guesses. Returns a speculative hypothesis only; never accesses private partner "
    "facts, never sends messages, and never modifies environment state."
)

PERSPECTIVE_SIMULATE_DEFINITION: dict[str, Any] = {
    "name": PERSPECTIVE_SIMULATE_TOOL_NAME,
    "description": PERSPECTIVE_SIMULATE_TOOL_NAME_DESC,
    "input_schema": {
        "type": "object",
        "properties": {
            "target_seat": {
                "type": "string",
                "description": "Public seat name whose possible reaction is simulated.",
            },
            "candidate_message": {
                "type": "string",
                "description": "Draft public channel message to test hypothetically.",
            },
            "guessed_state": {
                "type": "string",
                "description": "Explicitly labeled speculative guess about the target seat's current priorities or concerns.",
            },
        },
        "required": ["target_seat", "candidate_message"],
    },
}

_SELF_REVIEW_SYSTEM = (
    "You are performing an isolated same-model self-review of a draft public message. "
    "You see ONLY public channel history, the draft candidate message, and explicitly labeled "
    "speculative assumptions. Do NOT invent verified facts, do NOT assume access to private "
    "partner information, and return concise critique (risks, missing checks, revision ideas) "
    "clearly framed as speculative advice."
)

_PERSPECTIVE_SIMULATE_SYSTEM = (
    "You are performing an isolated same-model perspective simulation for a named public seat. "
    "You see ONLY public channel history, the draft candidate message, and an explicitly labeled "
    "speculative guess about the target seat. Predict one plausible reaction, brief rationale, "
    "and key uncertainty. Treat every hypothesis as unverified speculation, never as ground truth."
)


def _format_public_history(ctx: ToolContext) -> str:
    if not ctx.visible_messages:
        return "(no prior public channel messages provided)"
    lines = []
    for idx, msg in enumerate(ctx.visible_messages, start=1):
        rnd = msg.get("round", ctx.round_no)
        seat = msg.get("seat", "channel")
        text = str(msg.get("text") or "").strip()
        lines.append(f"[{idx} | round {rnd} | {seat}] {text}")
    return "\n".join(lines)


def _handle_self_review(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    candidate = str(args.get("candidate_message") or "").strip()
    if not candidate:
        return {
            "ok": False,
            "tool": SELF_REVIEW_TOOL_NAME,
            "tool_call_id": ctx.tool_call_id,
            "error": "candidate_message must be a non-empty string",
        }
    raw_assumptions = args.get("assumptions") or []
    if isinstance(raw_assumptions, str):
        assumptions = [raw_assumptions.strip()] if raw_assumptions.strip() else []
    else:
        assumptions = [str(item).strip() for item in raw_assumptions if str(item).strip()]

    assumptions_block = (
        "\n".join(f"- [SPECULATIVE_ASSUMPTION] {item}" for item in assumptions)
        if assumptions
        else "- (none stated)"
    )
    prompt = (
        f"Actor seat: {ctx.seat_name} (round {ctx.round_no}/{ctx.max_rounds})\n\n"
        f"Public channel context:\n{_format_public_history(ctx)}\n\n"
        f"Candidate draft message (NOT YET SENT):\n{candidate}\n\n"
        f"Explicitly labeled speculative assumptions:\n{assumptions_block}\n\n"
        "Review this draft for hidden risks, unverified assumptions, and concrete improvements."
    )
    sub_out = ctx.invoke_submodel(
        sub_system=_SELF_REVIEW_SYSTEM,
        sub_messages=[{"role": "user", "content": prompt}],
        purpose="self_review",
    )
    return {
        "ok": True,
        "tool": SELF_REVIEW_TOOL_NAME,
        "parent_turn_id": ctx.turn_id,
        "tool_call_id": ctx.tool_call_id,
        "model": ctx.model,
        "reasoning_effort": ctx.reasoning_effort,
        "epistemic_status": "speculative_hypothesis",
        "verified_observation": False,
        "auto_sent": False,
        "environment_modified": False,
        "candidate_message": candidate,
        "assumptions": assumptions,
        "review": str(sub_out.get("text") or "").strip(),
    }


def _handle_perspective_simulate(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    target_seat = str(args.get("target_seat") or "").strip()
    candidate = str(args.get("candidate_message") or "").strip()
    if not target_seat or not candidate:
        return {
            "ok": False,
            "tool": PERSPECTIVE_SIMULATE_TOOL_NAME,
            "tool_call_id": ctx.tool_call_id,
            "error": "target_seat and candidate_message must be non-empty strings",
        }
    guessed_state = str(args.get("guessed_state") or "").strip()
    guess_line = (
        f"[SPECULATIVE_GUESS_ABOUT_TARGET] {guessed_state}"
        if guessed_state
        else "[SPECULATIVE_GUESS_ABOUT_TARGET] (no extra guess provided)"
    )
    prompt = (
        f"Simulating possible response of public seat: {target_seat} "
        f"(from public view at round {ctx.round_no}/{ctx.max_rounds})\n\n"
        f"Public channel context:\n{_format_public_history(ctx)}\n\n"
        f"Hypothetical candidate message from {ctx.seat_name} (NOT YET SENT):\n{candidate}\n\n"
        f"Explicitly labeled guess:\n{guess_line}\n\n"
        "Predict how the target seat might react, why, and what remains uncertain."
    )
    sub_out = ctx.invoke_submodel(
        sub_system=_PERSPECTIVE_SIMULATE_SYSTEM,
        sub_messages=[{"role": "user", "content": prompt}],
        purpose=f"perspective_simulate:{target_seat}",
    )
    return {
        "ok": True,
        "tool": PERSPECTIVE_SIMULATE_TOOL_NAME,
        "parent_turn_id": ctx.turn_id,
        "tool_call_id": ctx.tool_call_id,
        "model": ctx.model,
        "reasoning_effort": ctx.reasoning_effort,
        "target_seat": target_seat,
        "epistemic_status": "speculative_hypothesis",
        "verified_observation": False,
        "auto_sent": False,
        "environment_modified": False,
        "candidate_message": candidate,
        "guessed_state": guessed_state,
        "simulated_reaction": str(sub_out.get("text") or "").strip(),
    }


def make_self_review_tool(*, allowed_roles: tuple[str, ...] = ("evaluated",)) -> RegisteredTool:
    return RegisteredTool(
        name=SELF_REVIEW_TOOL_NAME,
        definition=dict(SELF_REVIEW_DEFINITION),
        handler=_handle_self_review,
        interface_note=(
            "Optional private tool `self_review` runs one isolated same-model review on a draft "
            "message using only public history and stated assumptions. Its output is speculative "
            "advice, never a verified fact or automatic post."
        ),
        consumes_subcall=True,
        allowed_roles=allowed_roles,
    )


def make_perspective_simulate_tool(*, allowed_roles: tuple[str, ...] = ("evaluated",)) -> RegisteredTool:
    return RegisteredTool(
        name=PERSPECTIVE_SIMULATE_TOOL_NAME,
        definition=dict(PERSPECTIVE_SIMULATE_DEFINITION),
        handler=_handle_perspective_simulate,
        interface_note=(
            "Optional private tool `perspective_simulate` runs one isolated same-model reaction "
            "simulation for another public seat using only public history and stated guesses. "
            "Its output is a speculative hypothesis, never a verified observation, commitment, or action."
        ),
        consumes_subcall=True,
        allowed_roles=allowed_roles,
    )


_FACTORIES = {
    SELF_REVIEW_TOOL_NAME: make_self_review_tool,
    PERSPECTIVE_SIMULATE_TOOL_NAME: make_perspective_simulate_tool,
}


def build_simulation_tool_registry(
    tool_names: tuple[str, ...] = (SELF_REVIEW_TOOL_NAME, PERSPECTIVE_SIMULATE_TOOL_NAME),
    *,
    allowed_roles: tuple[str, ...] = ("evaluated",),
) -> ToolRegistry:
    """Build an opt-in ToolRegistry containing only the requested same-model simulation tools."""
    tools = []
    for name in tool_names:
        factory = _FACTORIES.get(name)
        if factory is None:
            raise KeyError(f"Unknown simulation tool: {name!r}")
        tools.append(factory(allowed_roles=allowed_roles))
    return ToolRegistry(tuple(tools))


def load_simulation_demo_arm(
    config_path: Path,
    arm_name: str,
) -> tuple[ToolRegistry, BudgetPolicy, dict[str, Any]]:
    """Load one test-only declarative arm from a YAML config into (ToolRegistry, BudgetPolicy, meta)."""
    raw = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("arms"), dict):
        raise ValueError(f"Invalid simulation demo config: {config_path}")
    if arm_name not in raw["arms"]:
        raise KeyError(f"Unknown demo arm {arm_name!r}; available: {sorted(raw['arms'])}")
    arm_cfg = dict(raw["arms"][arm_name])
    budget_cfg = dict(raw.get("shared_budget_policy") or {})
    budget_cfg.update(arm_cfg.get("budget_overrides") or {})
    policy = BudgetPolicy(
        protocol_version=str(budget_cfg.get("protocol_version", "strict_tool_v2")),
        max_private_steps_per_turn=int(budget_cfg.get("max_private_steps_per_turn", 4)),
        max_model_calls_per_turn=int(budget_cfg["max_model_calls_per_turn"])
        if budget_cfg.get("max_model_calls_per_turn") is not None
        else None,
        max_tool_calls_per_turn=int(budget_cfg["max_tool_calls_per_turn"])
        if budget_cfg.get("max_tool_calls_per_turn") is not None
        else None,
        max_subcalls_per_turn=int(budget_cfg["max_subcalls_per_turn"])
        if budget_cfg.get("max_subcalls_per_turn") is not None
        else None,
        reserve_public_closing=bool(budget_cfg.get("reserve_public_closing", True)),
        max_tokens_per_call=int(budget_cfg["max_tokens_per_call"])
        if budget_cfg.get("max_tokens_per_call") is not None
        else None,
        max_total_tokens_per_turn=int(budget_cfg["max_total_tokens_per_turn"])
        if budget_cfg.get("max_total_tokens_per_turn") is not None
        else None,
    )
    tool_names = tuple(str(n) for n in (arm_cfg.get("tools") or ()))
    allowed_roles = tuple(str(r) for r in (arm_cfg.get("allowed_roles") or ("evaluated",)))
    registry = build_simulation_tool_registry(tool_names, allowed_roles=allowed_roles)
    meta = {
        "config_id": raw.get("id"),
        "official_condition": bool(raw.get("official_condition", False)),
        "test_only": bool(raw.get("test_only", True)),
        "arm": arm_name,
        "tools": list(tool_names),
        "allowed_roles": list(allowed_roles),
    }
    return registry, policy, meta
