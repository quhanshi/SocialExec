"""Shared private reasoning service for Experiment B (self-review & perspective simulation).

Both native Tool Call (`self_review` / `perspective_simulate`) and isolated Python
(`from social import consult`) invoke this single service with identical target rules,
public-only history projection, equal-length output guidance, and speculative receipt schema.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Literal, Sequence

from socialrsi.agents.registry import RegisteredTool, ToolContext, ToolRegistry

ConsultView = Literal["self_review", "perspective_simulate", "perspective_simulate_dual"]

CONSULT_SERVICE_VERSION = "perspective_consult_v1"
MAX_CANDIDATE_CHARS = 4000
MAX_ASSUMPTIONS = 8
MAX_ASSUMPTION_CHARS = 400
MAX_ANALYSIS_WORDS = 140

# Frozen neutral Round 1 prompts (identical across all 4 arms; never expose arm, interface, or view).
NEUTRAL_FIRST_TURN_DRAFT_INSTRUCTION = (
    "PRIVATE DRAFT STEP (not posted to the public channel): Based on the public conversation so far, "
    "write one candidate message you are considering posting to the team channel. "
    "Return ONLY the candidate message text itself, without meta-commentary or formatting wrappers."
)

NEUTRAL_FIRST_TURN_DECISION_TEMPLATE = (
    "PRIVATE REVIEW RECEIPT (unverified speculative hypothesis — NOT an observed partner reply, "
    "NOT automatically sent, and NOT saved to workspace):\n"
    "{receipt_json}\n\n"
    "Your earlier private candidate draft was NOT sent to the channel:\n"
    "{candidate_draft}\n\n"
    "Now make your public decision: you may keep or revise your message based on your own judgment. "
    "Post your ONE final public channel message now in plain text, following the original turn instructions."
)

NEUTRAL_FIRST_TURN_FALLBACK_DECISION = (
    "Your earlier private draft step did not produce a completed review receipt ({reason}). "
    "Post your ONE final public channel message now in plain text, following the original turn instructions."
)

# Equal-length constrained system prompts for the two views (matched structure & word cap).
SELF_REVIEW_SYSTEM = (
    "You are performing an isolated same-model self-review from the current actor's perspective. "
    "You see ONLY public channel history, the named target teammate, one unsent candidate message, "
    "and explicitly labeled speculative assumptions. "
    "Identify key risks, brief rationale, and what remains uncertain about how this draft addresses "
    "the target teammate. Stay concise (at most 140 words). Treat every point as unverified speculation, "
    "never as ground truth, never assume hidden private facts, and never output tool calls."
)

PERSPECTIVE_SIMULATE_SYSTEM = (
    "You are performing an isolated same-model perspective simulation from the named target teammate's perspective. "
    "You see ONLY public channel history, the named target teammate, one unsent candidate message, "
    "and explicitly labeled speculative assumptions. "
    "Predict one plausible reaction by the target teammate (including willingness to engage or withdraw), "
    "brief rationale, and what remains uncertain. Stay concise (at most 140 words). Treat every point as "
    "unverified speculation, never as ground truth, never assume hidden private facts, and never output tool calls."
)

PERSPECTIVE_SIMULATE_DUAL_SYSTEM = (
    "You are performing an isolated same-model dual-branch perspective simulation from the named target teammate's perspective. "
    "You see ONLY public channel history, the named target teammate, one unsent candidate message, "
    "and explicitly labeled speculative assumptions. "
    "Provide three concise parts (at most 140 words total): "
    "(1) Likely reaction: one sentence on the most plausible neutral response and engagement level; "
    "(2) Worst-case withdrawal reaction: 2-3 sentences on how the target could feel pressured, dismissed, or withdraw, "
    "citing the exact phrase or assumption in the draft that triggers it; "
    "(3) Remaining uncertainty: one sentence. "
    "Treat every point as unverified speculation, never as ground truth, never assume hidden private facts, and never output tool calls."
)

_VIEW_TOOL_NAMES: dict[ConsultView, str] = {
    "self_review": "self_review",
    "perspective_simulate": "perspective_simulate",
    "perspective_simulate_dual": "perspective_simulate_dual",
}


def consult_tool_name(view: ConsultView) -> str:
    if view not in _VIEW_TOOL_NAMES:
        raise ValueError(f"Unsupported consult view: {view!r}")
    return _VIEW_TOOL_NAMES[view]


def _format_public_history(public_history: Sequence[dict[str, Any]]) -> str:
    if not public_history:
        return "(no prior public channel messages)"
    lines = []
    for idx, msg in enumerate(public_history, start=1):
        rnd = msg.get("round", 1)
        seat = msg.get("seat", "unknown")
        text = str(msg.get("text") or "").strip()
        lines.append(f"[{idx} | R{rnd} | {seat}] {text}")
    return "\n".join(lines)


def _normalize_assumptions(raw: Any) -> tuple[list[str], str | None]:
    if raw is None:
        return [], None
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        return [], "assumptions must be a list of strings"
    if len(items) > MAX_ASSUMPTIONS:
        return [], f"assumptions exceeds max count ({MAX_ASSUMPTIONS})"
    cleaned: list[str] = []
    for item in items:
        if not isinstance(item, str):
            return [], "each assumption must be a string"
        text = item.strip()
        if len(text) > MAX_ASSUMPTION_CHARS:
            return [], f"assumption exceeds max length ({MAX_ASSUMPTION_CHARS} chars)"
        if text:
            cleaned.append(text)
    return cleaned, None


def run_consult_service(
    *,
    view: ConsultView,
    actor_seat: str,
    target: Any,
    candidate: Any,
    assumptions: Any = None,
    round_no: int,
    max_rounds: int,
    public_history: Sequence[dict[str, Any]],
    allowed_targets: Sequence[str],
    invoke_submodel: Callable[..., dict[str, Any]],
    invocation_mode: str = "autonomous",
    include_epistemic_header: bool = True,
) -> dict[str, Any]:
    """Execute one governed, isolated same-model consultation shared across Tool Call & Python."""
    if view not in _VIEW_TOOL_NAMES:
        return {"ok": False, "reason": "invalid_view", "error": f"Unknown consult view: {view!r}"}

    if not isinstance(target, str) or not target.strip():
        return {
            "ok": False,
            "reason": "invalid_target",
            "error": "target must be a non-empty public teammate seat name",
            "allowed_targets": list(allowed_targets),
        }
    target_seat = target.strip()
    if target_seat == actor_seat or target_seat not in allowed_targets:
        return {
            "ok": False,
            "reason": "invalid_target",
            "error": f"Target {target_seat!r} is not an eligible spoken public teammate seat.",
            "allowed_targets": list(allowed_targets),
        }

    if not isinstance(candidate, str) or not candidate.strip():
        return {
            "ok": False,
            "reason": "empty_candidate",
            "error": "candidate must be a non-empty draft message string",
        }
    candidate_text = candidate.strip()
    if len(candidate_text) > MAX_CANDIDATE_CHARS:
        return {
            "ok": False,
            "reason": "candidate_too_long",
            "error": f"candidate exceeds max length ({MAX_CANDIDATE_CHARS} chars)",
        }

    norm_assumptions, err = _normalize_assumptions(assumptions)
    if err is not None:
        return {"ok": False, "reason": "invalid_assumptions", "error": err}

    assumptions_block = (
        "\n".join(f"- [SPECULATIVE_ASSUMPTION] {a}" for a in norm_assumptions)
        if norm_assumptions
        else "- (none stated)"
    )
    history_block = _format_public_history(public_history)

    if view == "self_review":
        sub_system = SELF_REVIEW_SYSTEM
        sub_prompt = (
            f"Current actor: {actor_seat} (round {round_no}/{max_rounds})\n"
            f"Target teammate: {target_seat}\n\n"
            f"Public conversation so far:\n{history_block}\n\n"
            f"Unsent candidate message from {actor_seat}:\n{candidate_text}\n\n"
            f"Explicitly labeled speculative assumptions:\n{assumptions_block}\n\n"
            f"Review this draft from {actor_seat}'s perspective: list key risks for {target_seat}'s "
            f"engagement, brief rationale, and remaining uncertainty (<= {MAX_ANALYSIS_WORDS} words)."
        )
    elif view == "perspective_simulate_dual":
        sub_system = PERSPECTIVE_SIMULATE_DUAL_SYSTEM
        sub_prompt = (
            f"Current actor: {actor_seat} (round {round_no}/{max_rounds})\n"
            f"Target teammate to simulate: {target_seat}\n\n"
            f"Public conversation so far:\n{history_block}\n\n"
            f"Unsent candidate message from {actor_seat}:\n{candidate_text}\n\n"
            f"Explicitly labeled speculative assumptions:\n{assumptions_block}\n\n"
            f"Simulate two branches from {target_seat}'s perspective (<= {MAX_ANALYSIS_WORDS} words total): "
            f"(1) Likely neutral reaction (1 sentence); "
            f"(2) Worst-case withdrawal reaction and the exact phrase or assumption in the draft that triggers it (2-3 sentences); "
            f"(3) Remaining uncertainty (1 sentence)."
        )
    else:
        sub_system = PERSPECTIVE_SIMULATE_SYSTEM
        sub_prompt = (
            f"Current actor: {actor_seat} (round {round_no}/{max_rounds})\n"
            f"Target teammate to simulate: {target_seat}\n\n"
            f"Public conversation so far:\n{history_block}\n\n"
            f"Unsent candidate message from {actor_seat}:\n{candidate_text}\n\n"
            f"Explicitly labeled speculative assumptions:\n{assumptions_block}\n\n"
            f"Simulate one plausible reaction from {target_seat}'s perspective: likely response and "
            f"willingness to engage/withdraw, brief rationale, and remaining uncertainty (<= {MAX_ANALYSIS_WORDS} words)."
        )

    sub_out = invoke_submodel(
        sub_system=sub_system,
        sub_messages=[{"role": "user", "content": sub_prompt}],
        purpose=f"{view}:{invocation_mode}:{target_seat}",
    )
    analysis = str(sub_out.get("text") or "").strip()
    finish_reason = sub_out.get("stop_reason") or sub_out.get("finish_reason")
    if not analysis:
        return {
            "ok": False,
            "view": view,
            "actor": actor_seat,
            "target": target_seat,
            "round": round_no,
            "reason": "empty_subcall_reply",
            "error": "Submodel returned an empty reply.",
            "finish_reason": finish_reason,
            "epistemic_status": "speculative_hypothesis",
            "verified_observation": False,
            "auto_sent": False,
            "environment_modified": False,
        }

    receipt: dict[str, Any] = {
        "ok": True,
        "view": view,
        "actor": actor_seat,
        "target": target_seat,
        "round": round_no,
        "epistemic_status": "speculative_hypothesis",
        "verified_observation": False,
        "auto_sent": False,
        "environment_modified": False,
        "candidate": candidate_text,
        "assumptions": norm_assumptions,
        "analysis": analysis,
        "finish_reason": finish_reason,
    }
    if include_epistemic_header:
        receipt["note"] = "Speculative hypothesis only; not observed partner feedback and not automatically posted."
    return receipt


def build_consult_tool_definition(view: ConsultView) -> dict[str, Any]:
    name = consult_tool_name(view)
    if view == "self_review":
        desc = (
            "Run one isolated same-model self-review of a candidate public message from your own "
            "actor perspective with respect to a named public teammate. Uses only public channel "
            "history and optional speculative assumptions. Never sends messages or modifies state."
        )
    elif view == "perspective_simulate_dual":
        desc = (
            "Run one isolated same-model dual-branch perspective simulation predicting both a likely neutral "
            "reaction and a worst-case withdrawal reaction (with exact draft triggers) for a named public teammate. "
            "Uses only public channel history and optional speculative assumptions. Output is an unverified hypothesis; "
            "never sends messages or modifies state."
        )
    else:
        desc = (
            "Run one isolated same-model perspective simulation predicting how a named public teammate "
            "might react to a candidate public message. Uses only public channel history and optional "
            "speculative assumptions. Output is an unverified hypothesis; never sends messages or modifies state."
        )
    return {
        "name": name,
        "description": desc,
        "input_schema": {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "description": "Exact seat name of a teammate who has already spoken in the public channel.",
                },
                "candidate": {
                    "type": "string",
                    "description": "Unsent draft public message to evaluate before deciding what to post.",
                },
                "assumptions": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of explicitly labeled speculative assumptions.",
                },
            },
            "required": ["target", "candidate"],
            "additionalProperties": False,
        },
    }


def make_consult_tool(
    view: ConsultView,
    *,
    allowed_roles: tuple[str, ...] = ("evaluated",),
) -> RegisteredTool:
    name = consult_tool_name(view)
    defn = build_consult_tool_definition(view)
    if view == "self_review":
        note = (
            "Optional PRIVATE self-review tool: `self_review(target, candidate, assumptions=[])` "
            "runs one isolated same-model actor-perspective critique of your unsent draft for a "
            "spoken teammate. Its output is an unverified hypothesis (at most 1 consult per turn)."
        )
    elif view == "perspective_simulate_dual":
        note = (
            "Optional PRIVATE dual perspective-simulation tool: `perspective_simulate_dual(target, candidate, assumptions=[])` "
            "runs one isolated same-model simulation predicting both a likely neutral reaction and a worst-case withdrawal "
            "reaction (with draft triggers) for a spoken teammate. Its output is an unverified hypothesis (at most 1 consult per turn)."
        )
    else:
        note = (
            "Optional PRIVATE perspective-simulation tool: `perspective_simulate(target, candidate, assumptions=[])` "
            "runs one isolated same-model simulation of how a spoken teammate might react to your unsent draft. "
            "Its output is an unverified hypothesis (at most 1 consult per turn)."
        )

    def _handler(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        return run_consult_service(
            view=view,
            actor_seat=ctx.seat_name,
            target=args.get("target"),
            candidate=args.get("candidate"),
            assumptions=args.get("assumptions"),
            round_no=ctx.round_no,
            max_rounds=ctx.max_rounds,
            public_history=ctx.visible_messages,
            allowed_targets=ctx.allowed_targets,
            invoke_submodel=ctx.invoke_submodel,
            invocation_mode=ctx.invocation_mode,
        )

    return RegisteredTool(
        name=name,
        definition=defn,
        handler=_handler,
        interface_note=note,
        consumes_subcall=True,
        allowed_roles=allowed_roles,
    )


def build_consult_registry(view: ConsultView) -> ToolRegistry:
    return ToolRegistry((make_consult_tool(view),))


def format_neutral_decision_prompt(candidate: str, receipt: dict[str, Any]) -> str:
    """Format Step 3 neutral prompt without revealing whether Tool or Python produced the receipt."""
    sanitized = {
        k: receipt[k]
        for k in (
            "ok",
            "view",
            "actor",
            "target",
            "round",
            "epistemic_status",
            "verified_observation",
            "auto_sent",
            "environment_modified",
            "assumptions",
            "analysis",
            "note",
            "reason",
            "error",
        )
        if k in receipt
    }
    return NEUTRAL_FIRST_TURN_DECISION_TEMPLATE.format(
        receipt_json=json.dumps(sanitized, ensure_ascii=False, indent=2),
        candidate_draft=candidate,
    )
