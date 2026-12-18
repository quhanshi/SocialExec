"""Arm C (socialexec_bash_w): SocialExec ShellWorkspace v5 + Docker Bash + w library."""
from __future__ import annotations

import ast
import shlex
from pathlib import PurePosixPath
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


def _classify(command: str) -> tuple[str, str | None]:
    """Conservative syntactic evidence only. Do not infer computation from a filename."""
    try:
        argv = shlex.split(command)
    except ValueError:
        return "unknown", None
    if not argv:
        return "unknown", None
    exe = PurePosixPath(argv[0]).name
    if exe in {"python", "python3", "bash", "sh"} and len(argv) > 1:
        if argv[1] == "-c" and len(argv) == 3 and exe.startswith("python"):
            try:
                nodes = list(ast.walk(ast.parse(argv[2])))
            except (SyntaxError, ValueError, RecursionError):
                return "unknown", None
            if any(isinstance(n, (ast.BinOp, ast.Compare, ast.For, ast.While, ast.comprehension))
                   or (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                       and n.func.id in {"sum", "min", "max", "sorted", "all", "any", "len", "round"})
                   for n in nodes):
                return "task_computation", None
            if any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "print"
                   for n in nodes):
                return "print_history_only", None
            return "unknown", None
        if not argv[1].startswith(("-", "<", ">")):
            return "script_execution", str(PurePosixPath(argv[1])).removeprefix("/work/")
    if ">" in command or exe in {"tee", "mkdir", "touch"}:
        return "file_write_only", None
    if exe in {"echo", "printf", "cat", "head", "tail", "ls", "pwd", "wc", "grep", "rg", "sed", "less"}:
        return "print_history_only", None
    return "unknown", None


def classify_bash_command(command: str) -> str:
    return _classify(command)[0]


def summarize_bash_audit(audit_entries: list[dict[str, Any]], *, prior_written_files: set[str]) -> dict[str, Any]:
    """Separate observed deliveries and direct executions from unknown model use."""
    classes, writes, reruns = [], set(), set()
    available = set(prior_written_files)
    output = delivered = False
    for entry in audit_entries:
        changed = set(entry.get("changed") or {})
        available.difference_update(changed, entry.get("deleted") or [])
        writes.update(changed)
        if entry.get("timed_out") or entry.get("exit_code") != 0:
            classes.append("error_only")
            continue
        kind, script = _classify(entry.get("command") or "")
        classes.append(kind)
        if script in available:
            reruns.add(script)
        if (entry.get("stdout") or "").strip():
            output = True
            delivered |= bool(entry.get("result_delivered"))
    errors = classes.count("error_only")
    if not classes:
        status = "no_call"
    elif errors == len(classes):
        status = "failed"
    elif delivered:
        status = "output_delivered"
    else:
        status = "output_not_confirmed" if output else "no_stdout"
    return {
        "tool_status": status, "bash_calls": len(classes), "classifications": classes,
        "print_history_only_calls": classes.count("print_history_only"),
        "task_computation_calls": classes.count("task_computation"),
        "script_execution_calls": classes.count("script_execution"),
        "file_write_only_calls": classes.count("file_write_only"),
        "error_calls": errors, "any_nonzero": bool(errors),
        "files_written": sorted(writes), "scripts_rerun": sorted(reruns),
        "cross_turn_script_reuse": bool(reruns),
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

        previews = {}
        def _dispatch(name: str, args: dict[str, Any]) -> str:
            before = len(self.workspace.audit)
            with activity(f"{self.episode_key}:bash"), (self.semaphore if self.semaphore is not None else nullcontext()):
                out = self.workspace.dispatch(name, args)
            rem = self.workspace.max_calls - self.workspace.calls
            if rem <= 2:
                out += f"\n{rem} Bash calls left this turn."
            if len(self.workspace.audit) > before:
                previews[before] = out
            return out

        prior_files = set(self._written_files)
        proposed = None
        delivered = set()
        chat = _carry_reasoning(self.call_model)

        def observed_chat(model, system, messages, **kwargs):
            nonlocal proposed
            response = chat(model, system, messages, **kwargs)
            for message in messages:
                if message.get("role") == "tool_results":
                    delivered.update(r["content"] for r in message["results"] if isinstance(r["content"], str))
            # Only an explicit, parseable action preceding the first tool call is comparable.
            if response.get("tool_calls") and len(self.workspace.audit) == audit_start:
                text = response.get("text") or ""
                if text.strip():
                    candidate, _, _ = adapter.parse_action(state, seat_name, text)
                    if candidate is not None:
                        proposed = {"name": candidate.name, "payload": candidate.payload}
            return response

        outcome = run_private_chat_turn(
            call_model=observed_chat,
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
        for idx, entry in enumerate(turn_audit, audit_start):
            entry["result_delivered"] = previews.get(idx) in delivered
        summary = summarize_bash_audit(turn_audit, prior_written_files=prior_files)
        self._written_files = set(self.workspace.files)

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
        submitted = {"name": action.name, "payload": action.payload} if action else None
        comparable = (proposed is not None and submitted is not None and not repaired and not used_fb
                      and summary["tool_status"] == "output_delivered")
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
                "proposed_action": proposed,
                "submitted_action": submitted,
                "post_exec_action_changed": (proposed != submitted) if comparable else None,
                "error_category": cat,
            },
        )


__all__ = [
    "SandboxInfrastructureError",
    "SocialExecWorkspaceAgent",
    "classify_bash_command",
    "summarize_bash_audit",
]
