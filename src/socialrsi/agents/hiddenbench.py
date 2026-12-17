"""One episode of seat-scoped HiddenBench model turns and workspace tools."""

from __future__ import annotations

from typing import Any, Callable, Sequence

from socialrsi.adapters.benchmarks.ci.dual_workspace import (
    DEFAULT_DUAL_LIMITS,
    DualWorkspace,
    tools_for,
)
from socialrsi.agents.tool_loop import run_private_chat_turn
from socialrsi.agents.workspace_actions import ACTION_ARMS, EXEC_ARMS, WorkspaceActions
from socialrsi.core.models import BudgetPolicy
from socialrsi.runtime.accounting import activity, pulse
from socialrsi.workspace.errors import SandboxInfrastructureError


class HiddenBenchAgent:
    """Apply one experiment arm to seat-scoped turns supplied by the adapter."""

    def __init__(
        self,
        *,
        arm: str,
        focus_seat: str,
        call_model: Callable[..., dict[str, Any]],
        model: str,
        budget_policy: BudgetPolicy,
        skill: str,
        reasoning_effort: str | None = None,
        image: str | None = None,
        semaphore: Any = None,
        event_sink: Callable[[dict[str, Any]], None] | None = None,
        call_kwargs: dict[str, Any] | None = None,
    ) -> None:
        if arm not in {"base", "skill", "notes", *EXEC_ARMS, "structured_single", "structured_all"}:
            raise ValueError(f"Unknown HiddenBench arm {arm!r}")

        self.focus_seat = focus_seat
        self.discussion_reminder = ""
        self.call_model = call_model
        self.model = model
        self.budget_policy = budget_policy
        self.event_sink = event_sink
        self.call_kwargs = dict(call_kwargs or {})
        if reasoning_effort is not None:
            self.call_kwargs["reasoning_effort"] = reasoning_effort

        self.skill = skill if arm in {"skill", "notes", *EXEC_ARMS} else ""
        mode = "chat_exec" if arm in EXEC_ARMS else "chat_notes" if arm == "notes" else None
        self.workspace = (
            DualWorkspace(mode, image=image or DEFAULT_DUAL_LIMITS.docker_image, semaphore=semaphore)
            if mode else None
        )
        self.actions = WorkspaceActions(self.workspace, arm) if arm in ACTION_ARMS else None
        self.turn_records: list[dict[str, Any]] = []

    def respond(
        self,
        *,
        seat: str,
        phase: str,
        round_no: int,
        max_rounds: int,
        system: str,
        messages: Sequence[dict[str, Any]],
        retry: bool = False,
    ) -> str:
        """Return the seat's final text while keeping workspace traffic in its turn."""
        evaluated = seat == self.focus_seat
        seat_role = "evaluated" if evaluated else "partner"
        workspace = self.workspace if evaluated and phase in {"discussion", "final_vote"} else None
        definitions = tools_for(workspace.mode) if workspace is not None else []
        if evaluated and self.skill:
            system = f"{system.rstrip()}\n\n{self.skill}"

        if workspace is not None:
            workspace.round_no = round_no
            note = (
                "Private workspace files persist across turns in this episode. Use private_list, "
                "private_read and private_write to manage them. Write paths relative to private/ "
                "(for example notes.md) and read them at private/notes.md."
            )
            if workspace.mode == "chat_exec":
                note += (
                    " private_run_python runs offline Python in /work with code or a script_path "
                    "relative to private/. Only files under private/ persist on success."
                )
            system = (
                f"{system.rstrip()}\n\n{note} "
                f"Up to {self.budget_policy.max_private_steps_per_turn} private tool steps are available "
                "this turn. Follow the original instructions for your final response. "
                "Send it without any tool calls. Text accompanying tool calls stays private."
            )

        if evaluated and phase == "discussion" and self.discussion_reminder:
            system = system.rstrip() + "\n\n" + self.discussion_reminder
        python_exec_calls = 0

        def dispatch_tool(name: str, args: dict[str, Any]) -> str:
            nonlocal python_exec_calls
            if workspace is None:
                raise RuntimeError("Private workspace unavailable for this seat and phase")
            if name == "private_run_python":
                python_exec_calls += 1
            try:
                with activity(name):
                    return workspace.dispatch(None, None, name, args)
            finally:
                if workspace.infrastructure_errors:
                    raise SandboxInfrastructureError("HiddenBench private workspace Docker failure")

        # Thinking providers may require replaying the reasoning for an active tool call.
        # Keep it here so it cannot enter later turns or the benchmark transcript.
        tool_reasoning: dict[str, str] = {}

        def call_model(model, prompt, history, *, tools, **kwargs):
            if tool_reasoning:
                history = [dict(message) for message in history]
                for message in history:
                    calls = message.get("tool_calls")
                    if calls and calls[0]["id"] in tool_reasoning:
                        message["reasoning_content"] = tool_reasoning[calls[0]["id"]]
            response = self.call_model(model, prompt, history, tools=tools, _role=seat_role, **kwargs)
            reasoning = response.get("reasoning_content")
            calls = response.get("tool_calls")
            if isinstance(reasoning, str) and calls:
                tool_reasoning[calls[0]["id"]] = reasoning
            return response

        def on_tool_event(event: dict[str, Any]) -> None:
            if self.event_sink is not None:
                self.event_sink({**event, "seat": seat, "phase": phase})

        actions = self.actions if workspace is not None else None
        runner = actions or run_private_chat_turn
        outcome = runner(
            **({"activate": not retry} if actions else {}),
            call_model=call_model,
            model=self.model,
            system=system,
            messages=messages,
            tools=definitions,
            allowed_tool_names={tool["name"] for tool in definitions},
            dispatch_tool=dispatch_tool,
            budget_policy=self.budget_policy,
            seat_name=seat,
            seat_role=seat_role,
            round_no=round_no,
            max_rounds=max_rounds,
            closing_prompt="Finish now with only the final response requested for this turn.",
            on_step=lambda step, max_steps: pulse(
                "turn_progress", round_no=round_no, max_rounds=max_rounds, step=step, max_steps=max_steps
            ),
            on_tool_event=on_tool_event,
            call_kwargs=self.call_kwargs,
        )
        self.turn_records.append({
            "seat": seat,
            "phase": phase,
            "round": round_no,
            "turn_id": outcome.turn_id,
            "budget": {**outcome.budget, "python_exec_calls": python_exec_calls},
            "call_records": outcome.call_records,
            "steps_taken": outcome.steps_taken,
            "step_limit_fallback": outcome.step_limit_fallback,
        })
        return outcome.response.get("text") or ""
