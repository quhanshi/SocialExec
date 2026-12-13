"""Benchmark-agnostic private-tool + single-public-post agent turn loop."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Sequence

DEFAULT_CLOSING_PROMPT = (
    "No tool steps remain. Post your one channel message now in plain text, "
    "following the original turn instructions."
)


@dataclass
class ChatTurnOutcome:
    """Result of a single public chat turn with optional private tool steps."""

    response: dict[str, Any]
    total_cost_usd: float
    steps_taken: int
    step_limit_fallback: bool
    tool_events: list[dict[str, Any]]


def run_private_chat_turn(
    *,
    call_model: Callable[..., dict[str, Any]],
    model: str,
    system: str,
    messages: Sequence[dict[str, Any]],
    tools: Sequence[dict[str, Any]],
    allowed_tool_names: set[str],
    dispatch_tool: Callable[[str, dict[str, Any]], str],
    max_private_steps: int = 4,
    closing_prompt: str = DEFAULT_CLOSING_PROMPT,
    on_step: Callable[[int, int], None] | None = None,
    on_tool_event: Callable[[dict[str, Any]], None] | None = None,
    call_kwargs: dict[str, Any] | None = None,
) -> ChatTurnOutcome:
    """Execute up to ``max_private_steps`` private tool steps before emitting one public reply.

    Private tool history stays strictly inside the local conversation list and is
    never returned as part of the public message.
    """
    convo = list(messages)
    cost = 0.0
    fallback = False
    events: list[dict[str, Any]] = []
    extra = dict(call_kwargs or {})

    for step in range(max_private_steps + 1):
        if on_step is not None:
            on_step(step, max_private_steps + 1)
        closing = step == max_private_steps
        if closing:
            fallback = True
            convo.append({"role": "user", "content": closing_prompt})
        out = call_model(model, system, convo, tools=None if closing else list(tools), **extra)
        cost += float(out.get("cost_usd") or 0.0)
        calls = out.get("tool_calls")
        if not calls:
            return ChatTurnOutcome(
                response={**out, "cost_usd": cost},
                total_cost_usd=cost,
                steps_taken=step,
                step_limit_fallback=fallback,
                tool_events=events,
            )
        if closing:
            raise RuntimeError("Unexpected tool call on a text-only chat response")
        convo.append({"role": "assistant", "content": out.get("text", ""), "tool_calls": calls})
        results = []
        for tc in calls:
            name, args = tc["name"], tc["input"]
            if name not in allowed_tool_names:
                result = "ERROR: unavailable private tool"
            else:
                result = dispatch_tool(name, args)
            event = {"kind": "private_chat_tool", "step": step, "name": name, "args": args, "output": result}
            events.append(event)
            if on_tool_event is not None:
                on_tool_event(event)
            results.append({"id": tc["id"], "content": result})
        convo.append({"role": "tool_results", "results": results})

    raise RuntimeError("Chat turn loop terminated without returning a public response")
