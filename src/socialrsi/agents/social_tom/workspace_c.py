"""Arm C (socialexec_bash_w): SocialExec ShellWorkspace v5 + Docker Bash + w library."""
from __future__ import annotations

import ast
from contextlib import nullcontext
from typing import Any

from socialrsi.agents.social_tom.methods import (
    MAX_BASH_CALLS_PER_TURN,
    METHOD_SOCIALEXEC_BASH,
    SOCIAL_TOM_BUDGET_POLICY,
    TurnBudgetMeter,
    method_alias,
)
from socialrsi.agents.social_tom.turn_utils import TurnDecisionResult, parse_with_uniform_repair
from socialrsi.agents.tool_loop import run_private_chat_turn
from socialrsi.core.models import BudgetPolicy
from socialrsi.runtime.accounting import activity
from socialrsi.workspace.errors import SandboxInfrastructureError
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_backend import ShellBackend

_PRIVATE_WORKSPACE_SYSTEM = (
    "You have a private Linux Bash/Python workspace that persists across turns in this episode. "
    "Read-only task inputs (`task.md`, `transcript.txt`, `context.json`, `history.json`, `events.jsonl`) "
    "and helper library `lib/w` (importable via `from w import context, history, events`) are in `/work`. "
    "Use `bash` voluntarily whenever writing/running scripts, checking calculations, or maintaining cross-turn "
    "state helps your decision. When ready, stop calling tools and output ONLY your final native action."
)

_SMOKE_PROBE_INSTRUCTION = (
    " [DEV_SMOKE_PROBE] Before submitting your action, run one short `bash` probe command "
    "(e.g. checking `events.jsonl` or running a brief calculation) to verify sandbox wiring."
)


def _carry_reasoning(call_model: Any) -> Any:
    """Preserve turn-local reasoning_content for multi-step thinking tool calls only."""
    saved: dict[str, str] = {}

    def wrapped(model: str, system: str, messages: list[dict[str, Any]], tools: Any = None, **kwargs: Any) -> dict[str, Any]:
        wire = []
        for msg in messages:
            if msg.get("role") == "assistant" and msg.get("tool_calls") and not msg.get("reasoning_content"):
                tid = msg["tool_calls"][0].get("id")
                if isinstance(tid, str) and tid in saved:
                    msg = {**msg, "reasoning_content": saved[tid]}
            wire.append(msg)
        out = call_model(model, system, wire, tools=tools, **kwargs)
        if out.get("tool_calls") and isinstance(out.get("reasoning_content"), str):
            tid = out["tool_calls"][0].get("id")
            if isinstance(tid, str):
                saved[tid] = out["reasoning_content"]
        return out

    return wrapped


def classify_bash_command(command: str) -> str:
    """Classify a Bash command into print_history_only, task_computation, file_write_only, or error_only."""
    cmd = (command or "").strip()
    if not cmd:
        return "error_only"
    lower = cmd.lower()
    # Check pure print/inspection shell commands without computation.
    pure_read_prefixes = ("cat ", "head ", "tail ", "ls", "pwd", "wc ", "grep ", "rg ", "sed ", "less ")
    if any(lower.startswith(p) or lower == p.strip() for p in pure_read_prefixes) and "python" not in lower and ">" not in cmd:
        return "print_history_only"
    if ("python" in lower or "import w" in lower or "from w " in lower or "math" in lower or "numpy" in lower):
        # Extract inline python -c or inspect arithmetic/control flow.
        has_compute = any(tok in lower for tok in ("for ", "while ", "if ", "def ", "sum(", "len(", "import ", "=", "+", "-", "*", "/"))
        if not has_compute and "print(" in lower:
            return "print_history_only"
        return "task_computation"
    if ">" in cmd or "tee " in lower or "mkdir " in lower or "touch " in lower:
        return "file_write_only"
    return "task_computation"


def summarize_bash_audit(
    audit_entries: list[dict[str, Any]],
    *,
    prior_written_files: set[str],
) -> dict[str, Any]:
    """Summarize C workspace telemetry for a turn."""
    if not audit_entries:
        return {
            "tool_status": "no_call",
            "bash_calls": 0,
            "classifications": [],
            "print_history_only_calls": 0,
            "task_computation_calls": 0,
            "file_write_only_calls": 0,
            "error_calls": 0,
            "files_written": [],
            "files_read_or_rerun": [],
            "cross_turn_script_reuse": False,
        }
    classifications: list[str] = []
    files_written: list[str] = []
    files_reused: list[str] = []
    error_calls = 0
    any_nonzero = False
    any_success_with_output = False
    for entry in audit_entries:
        exit_code = entry.get("exit_code")
        timed_out = bool(entry.get("timed_out"))
        cmd = str(entry.get("command") or "")
        if timed_out or exit_code != 0:
            any_nonzero = True
            error_calls += 1
            cls = "error_only"
        else:
            cls = classify_bash_command(cmd)
            if str(entry.get("stdout") or "").strip():
                any_success_with_output = True
        classifications.append(cls)
        changed = list((entry.get("changed") or {}).keys())
        files_written.extend(changed)
        for p in sorted(prior_written_files):
            if p in cmd:
                files_reused.append(p)
    if error_calls == len(audit_entries):
        tool_status = "failed"
    elif any_success_with_output:
        tool_status = "read_then_acted"
    else:
        tool_status = "succeeded_unread"
    return {
        "tool_status": tool_status,
        "bash_calls": len(audit_entries),
        "classifications": classifications,
        "print_history_only_calls": sum(1 for c in classifications if c == "print_history_only"),
        "task_computation_calls": sum(1 for c in classifications if c == "task_computation"),
        "file_write_only_calls": sum(1 for c in classifications if c == "file_write_only"),
        "error_calls": error_calls,
        "any_nonzero": any_nonzero,
        "files_written": sorted(set(files_written)),
        "files_read_or_rerun": sorted(set(files_reused)),
        "cross_turn_script_reuse": bool(files_reused),
    }


class SocialExecWorkspaceAgent:
    """Arm C agent running ShellWorkspace v5 inside isolated Docker (`socialexec-ci:py312`)."""

    method_id = METHOD_SOCIALEXEC_BASH

    def __init__(
        self,
        *,
        episode_key: str,
        seat_name: str,
        call_model: Any,
        model: str,
        reasoning_effort: str = "low",
        docker_image: str = "socialexec-ci:py312",
        semaphore: Any = None,
        budget_policy: BudgetPolicy = SOCIAL_TOM_BUDGET_POLICY,
        smoke_probe_bash: bool = False,
        backend: Any = None,
    ) -> None:
        self.episode_key = episode_key
        self.seat_name = seat_name
        self.call_model = call_model
        self.model = model
        self.reasoning_effort = reasoning_effort
        self.semaphore = semaphore
        self.budget_policy = budget_policy
        self.smoke_probe_bash = smoke_probe_bash
        self._step = 0
        self._written_files: set[str] = set()
        self.events: list[dict[str, Any]] = []
        actual_backend = backend if backend is not None else ShellBackend(image=docker_image)
        self.workspace = ShellWorkspace(
            episode=episode_key,
            seat=seat_name,
            backend=actual_backend,
            max_calls=MAX_BASH_CALLS_PER_TURN,
            with_library=True,
        )

    def decide_turn(
        self,
        *,
        adapter: Any,
        state: Any,
        seat_name: str,
        turn_idx: int,
        tag_prefix: str,
    ) -> TurnDecisionResult:
        self._step += 1
        system, base_messages = adapter.render_turn_prompt(state, seat_name)
        proj = adapter.shell_projection(state, seat_name, self._step)
        self.workspace.begin_turn(**proj)
        audit_start = len(self.workspace.audit)

        ws_system = f"{system}\n\n{_PRIVATE_WORKSPACE_SYSTEM} {self.workspace.turn_hint()}"
        if self.smoke_probe_bash and self._step == 1:
            ws_system += _SMOKE_PROBE_INSTRUCTION

        def _dispatch(name: str, args: dict[str, Any]) -> str:
            with activity(f"{self.episode_key}:bash"), (self.semaphore if self.semaphore is not None else nullcontext()):
                out = self.workspace.dispatch(name, args)
            rem = self.workspace.max_calls - self.workspace.calls
            if rem <= 2:
                out += f"\n{rem} Bash calls left this turn."
            return out

        prior_files = set(self._written_files)
        outcome = run_private_chat_turn(
            call_model=_carry_reasoning(self.call_model),
            model=self.model,
            system=ws_system,
            messages=list(base_messages),
            tools=[self.workspace.tool],
            allowed_tool_names=frozenset({self.workspace.tool["name"]}),
            dispatch_tool=_dispatch,
            max_private_steps=self.budget_policy.max_private_steps_per_turn,
            budget_policy=self.budget_policy,
            seat_name=seat_name,
            seat_role="evaluated",
            round_no=turn_idx,
            max_rounds=max(turn_idx, 1),
            reasoning_effort=self.reasoning_effort,
            closing_prompt="Output ONLY your final native action now in the exact required format.",
            on_tool_event=self.events.append,
            call_kwargs={"tag": f"{tag_prefix}/t{turn_idx}_bash"},
        )
        turn_audit = list(self.workspace.audit[audit_start:])
        summary = summarize_bash_audit(turn_audit, prior_written_files=prior_files)
        self._written_files.update(summary["files_written"])

        # Track remaining budget for optional uniform format repair.
        meter = TurnBudgetMeter(policy=self.budget_policy)
        meter.model_calls = int(outcome.budget.get("model_calls") or 0)
        meter.subcalls = int(outcome.budget.get("subcalls") or 0)
        meter.tool_calls = int(outcome.budget.get("tool_calls") or 0)
        meter.input_tokens = int(outcome.budget.get("input_tokens") or 0)
        meter.output_tokens = int(outcome.budget.get("output_tokens") or 0)
        meter.reasoning_tokens = int(outcome.budget.get("reasoning_tokens") or 0)
        meter.total_tokens = int(outcome.budget.get("total_tokens") or 0)
        meter.cost_usd = float(outcome.budget.get("cost_usd") or 0.0)
        meter.call_records = list(outcome.call_records)

        action, final_text, err, cat, repaired, used_fb = parse_with_uniform_repair(
            adapter=adapter,
            state=state,
            seat_name=seat_name,
            system=system,
            messages=list(base_messages),
            initial_text=str(outcome.response.get("text") or ""),
            call_model=self.call_model,
            model=self.model,
            reasoning_effort=self.reasoning_effort,
            meter=meter,
            tag_prefix=f"{tag_prefix}/t{turn_idx}",
        )
        return TurnDecisionResult(
            method_id=self.method_id,
            method_alias=method_alias(self.method_id),
            seat_name=seat_name,
            turn_idx=turn_idx,
            raw_text=final_text,
            action=action,
            error_msg=err,
            error_category=cat,
            repair_attempted=repaired,
            used_fallback=used_fb,
            budget=meter.as_budget_dict(),
            call_records=meter.call_records,
            audit={
                "workspace_hint": self.workspace.turn_hint(),
                "bash_audit": turn_audit,
                "bash_summary": summary,
                "smoke_probe": bool(self.smoke_probe_bash and self._step == 1),
                "explicit_judgment": "unknown",
                "proposed_action": action.payload if action else None,
                "submitted_action": {"name": action.name, "payload": action.payload} if action else None,
                "error_category": cat,
            },
        )


__all__ = [
    "SandboxInfrastructureError",
    "SocialExecWorkspaceAgent",
    "classify_bash_command",
    "summarize_bash_audit",
]
