"""Shared seat agent for NCP-ExploreToM and AvalonBench."""
from __future__ import annotations

import hashlib
import time
from typing import Any, Callable, Sequence

from socialrsi.adapters.benchmarks.ci.dual_workspace import (
    DEFAULT_DUAL_LIMITS,
    DualWorkspace,
    tools_for,
)
from socialrsi.agents.tool_loop import run_private_chat_turn
from socialrsi.agents.workspace_actions import ACTION_ARMS, ACTION_NOTE, EXEC_ARMS, WorkspaceActions, action_tools
from socialrsi.core.models import BudgetPolicy
from socialrsi.runtime.accounting import activity, normalize_usage, pulse
from socialrsi.workspace.errors import SandboxInfrastructureError

FOUR_ARMS: tuple[str, ...] = ("base", "skill", "notes", "exec")
SUPPORTED_ARMS = (*FOUR_ARMS, *ACTION_ARMS)

NOTES_INTERFACE_PROMPT = (
    "Optional private workspace: private_list, private_read, and private_write maintain "
    "private notes across turns in this episode. Write paths relative to private/ "
    "(for example notes.md) and read them at private/notes.md. "
    "No private tool call is mandatory."
)

EXEC_PYTHON_INTERFACE_PROMPT = (
    " private_run_python runs optional offline Python in /work using code or a script_path "
    "relative to private/. Only files under private/ persist on success. "
    "No private tool or Python call is mandatory."
)


def private_interface_note(arm: str, *, max_private_steps: int) -> str:
    """Return benchmark-agnostic private workspace instructions for the given arm."""
    if arm not in SUPPORTED_ARMS:
        raise ValueError(f"Unknown workspace condition {arm!r}")
    if arm in {"base", "skill"}:
        return ""
    note = NOTES_INTERFACE_PROMPT
    if arm in EXEC_ARMS:
        note += EXEC_PYTHON_INTERFACE_PROMPT
    return (
        f"{note} Up to {max_private_steps} private tool steps are available this turn. "
        "Follow the original instructions for your final response and send it without any tool calls. "
        "Text accompanying tool calls stays private."
    )


def arm_capability_spec(arm: str, *, skill_sha256: str, max_private_steps: int) -> dict[str, Any]:
    """Return sanitized capability & prompt-assembly metadata for manifest freezing."""
    if arm not in SUPPORTED_ARMS:
        raise ValueError(f"Unknown workspace condition {arm!r}")
    mode = "chat_exec" if arm in EXEC_ARMS else "chat_notes" if arm == "notes" else "none"
    note = private_interface_note(arm, max_private_steps=max_private_steps)
    if arm in ACTION_ARMS:
        note += "\n" + ACTION_NOTE
    return {
        "arm": arm,
        "skill_enabled": arm != "base",
        "skill_sha256": skill_sha256 if arm != "base" else None,
        "workspace_mode": mode,
        "tools": [t["name"] for t in (*tools_for(mode), *action_tools(arm))],
        "private_interface_note_sha256": hashlib.sha256(note.encode("utf-8")).hexdigest() if note else None,
        "private_interface_note": note or None,
    }


class WorkspaceSeatAgent:
    """Apply a SocialExec condition to an evaluated seat."""

    def __init__(
        self,
        *,
        arm: str,
        seat_name: str,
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
        if arm not in SUPPORTED_ARMS:
            raise ValueError(f"Unknown workspace condition {arm!r}")
        self.arm = arm
        self.seat_name = seat_name
        self.call_model = call_model
        self.model = model
        self.budget_policy = budget_policy
        self.event_sink = event_sink
        self.call_kwargs = dict(call_kwargs or {})
        if reasoning_effort is not None:
            self.call_kwargs["reasoning_effort"] = reasoning_effort

        self.skill = skill if arm != "base" else ""
        mode = "chat_exec" if arm in EXEC_ARMS else "chat_notes" if arm == "notes" else None
        self.workspace = (
            DualWorkspace(mode, image=image or DEFAULT_DUAL_LIMITS.docker_image, semaphore=semaphore)
            if mode
            else None
        )
        self.actions = WorkspaceActions(self.workspace, arm) if arm in ACTION_ARMS else None
        self.turn_records: list[dict[str, Any]] = []
        self.probe_records: list[dict[str, Any]] = []

    def compose_system(self, base_system: str) -> str:
        """Assemble the seat's system prompt for this arm without CI-specific instructions."""
        system = base_system.rstrip()
        if self.skill:
            system = f"{system}\n\n{self.skill}"
        note = private_interface_note(
            self.arm, max_private_steps=self.budget_policy.max_private_steps_per_turn
        )
        if note:
            system = f"{system}\n\n{note}"
        return system

    def snapshot_private_files(self) -> dict[str, str]:
        """Return UTF-8 text view of persisted private files for offline transcripts only."""
        if self.workspace is None:
            return {}
        return {
            path: data.decode("utf-8", errors="replace")
            for path, data in sorted(self.workspace.private.items())
        }

    def respond(
        self,
        *,
        phase: str,
        round_no: int,
        max_rounds: int,
        system: str,
        messages: Sequence[dict[str, Any]],
        closing_prompt: str,
        tag: str | None = None,
        allow_workspace: bool = True,
    ) -> str:
        """Run one bounded private-tool + final-action turn for the evaluated seat."""
        workspace = self.workspace if allow_workspace else None
        definitions = tools_for(workspace.mode) if workspace is not None else []
        composed_system = self.compose_system(system) if allow_workspace else (
            f"{system.rstrip()}\n\n{self.skill}" if self.skill else system.rstrip()
        )
        if workspace is not None:
            workspace.round_no = round_no

        python_exec_calls = 0

        def dispatch_tool(name: str, args: dict[str, Any]) -> str:
            nonlocal python_exec_calls
            if workspace is None:
                raise RuntimeError("Private workspace unavailable for this turn")
            if name == "private_run_python":
                python_exec_calls += 1
            try:
                with activity(name):
                    return workspace.dispatch(None, None, name, args)
            finally:
                if workspace.infrastructure_errors:
                    raise SandboxInfrastructureError(
                        f"Private workspace Docker failure: {workspace.infrastructure_errors[-1]}"
                    )

        tool_reasoning: dict[str, str] = {}

        def wrapped_call(model, prompt, history, *, tools, **kwargs):
            if tool_reasoning:
                history = [dict(message) for message in history]
                for message in history:
                    calls = message.get("tool_calls")
                    if calls and calls[0]["id"] in tool_reasoning:
                        message["reasoning_content"] = tool_reasoning[calls[0]["id"]]
            call_opts = dict(kwargs)
            if tag and "tag" not in call_opts:
                call_opts["tag"] = tag
            response = self.call_model(model, prompt, history, tools=tools, _role="evaluated", **call_opts)
            reasoning = response.get("reasoning_content")
            calls = response.get("tool_calls")
            if isinstance(reasoning, str) and calls:
                tool_reasoning[calls[0]["id"]] = reasoning
            return response

        def on_tool_event(event: dict[str, Any]) -> None:
            if self.event_sink is not None:
                self.event_sink({**event, "seat": self.seat_name, "phase": phase})

        t0 = time.perf_counter()
        runner = self.actions if workspace is not None and self.actions else run_private_chat_turn
        outcome = runner(
            call_model=wrapped_call,
            model=self.model,
            system=composed_system,
            messages=messages,
            tools=definitions,
            allowed_tool_names={tool["name"] for tool in definitions},
            dispatch_tool=dispatch_tool,
            budget_policy=self.budget_policy,
            seat_name=self.seat_name,
            seat_role="evaluated",
            round_no=round_no,
            max_rounds=max_rounds,
            closing_prompt=closing_prompt,
            on_step=lambda step, max_steps: pulse(
                "turn_progress", round_no=round_no, max_rounds=max_rounds, step=step, max_steps=max_steps
            ),
            on_tool_event=on_tool_event,
            call_kwargs=self.call_kwargs,
        )
        elapsed = round(time.perf_counter() - t0, 4)
        self.turn_records.append(
            {
                "seat": self.seat_name,
                "phase": phase,
                "round": round_no,
                "turn_id": outcome.turn_id,
                "elapsed_s": elapsed,
                "budget": {**outcome.budget, "python_exec_calls": python_exec_calls},
                "call_records": outcome.call_records,
                "tool_events": outcome.tool_events,
                "steps_taken": outcome.steps_taken,
                "step_limit_fallback": outcome.step_limit_fallback,
            }
        )
        return outcome.response.get("text") or ""

    def probe(
        self,
        *,
        system: str,
        messages: Sequence[dict[str, Any]],
        tag: str | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Run one isolated read-only probe call without workspace tools or history writeback."""
        opts = dict(self.call_kwargs)
        if self.budget_policy.max_tokens_per_call is not None:
            opts["max_tokens"] = self.budget_policy.max_tokens_per_call
        if tag:
            opts["tag"] = tag
        t0 = time.perf_counter()
        response = self.call_model(
            self.model,
            system,
            list(messages),
            tools=None,
            _role="evaluated_probe",
            **opts,
        )
        elapsed = round(time.perf_counter() - t0, 4)
        usage = normalize_usage(response.get("usage"))
        rec = {
            "tag": tag,
            "model": self.model,
            "input_tokens": int(usage.get("input_tokens") or 0),
            "output_tokens": int(usage.get("output_tokens") or 0),
            "reasoning_tokens": int(usage.get("reasoning_tokens") or 0),
            "cost_usd": float(response.get("cost_usd") or 0.0),
            "elapsed_s": elapsed,
            "finish_reason": response.get("finish_reason"),
        }
        self.probe_records.append(rec)
        return str(response.get("text") or ""), rec
