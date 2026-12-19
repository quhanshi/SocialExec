"""SocialExec workspace C and opt-in CT/Hanabi ablations B, D and E."""
from __future__ import annotations

import ast
import json
import posixpath
import re
import shlex
from pathlib import PurePosixPath
from contextlib import nullcontext
from typing import Any

from socialrsi.agents.social_tom.methods import (
    MAX_BASH_CALLS_PER_TURN,
    METHOD_BASH_ONLY,
    METHOD_CONTINUITY,
    METHOD_DECISION,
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
from socialrsi.workspace.shell_backend import ShellBackend, guest_path

_WORKSPACE_TEMPLATE = (
    "You have a private Linux Bash/Python workspace that persists across turns in this episode. "
    "Read-only task inputs (`task.md`, `transcript.txt`, `context.json`, `history.json`, `events.jsonl`) "
    "{library}are in `/work`. "
    "Use `bash` voluntarily whenever writing/running scripts, checking calculations, or maintaining cross-turn "
    "state helps your decision. When ready, stop calling tools and output ONLY your final native action."
)
_PRIVATE_WORKSPACE_SYSTEM = _WORKSPACE_TEMPLATE.format(
    library="and helper library `lib/w` (importable via `from w import context, history, events`) "
)

_SMOKE_PROBE_INSTRUCTION = (
    " [DEV_SMOKE_PROBE] Before submitting your action, run one short `bash` probe command "
    "(e.g. checking `events.jsonl` or running a brief calculation) to verify sandbox wiring."
)

_GAME_SYSTEM = (
    "Optional private Bash. The prompt already shows the visible state. Use a check only when it "
    "can affect your choice. Python: from w.game import c, moves, new_moves. c is context.json, "
    "moves is public history, new_moves is the suffix since your prior decision (including your move). "
    "Reuse saved scripts with fresh c. Submit only the native action when ready."
)


def workspace_options(method_id: str) -> dict[str, Any]:
    return {"with_library": method_id != METHOD_BASH_ONLY, "game_mode": {
        METHOD_CONTINUITY: "continuity", METHOD_DECISION: "decision",
    }.get(method_id)}


def _recent_script(entries, saved_files):
    """Only suggest a simple invocation of an unchanged script. Never replay shell history."""
    paths = set(saved_files)
    if not paths:
        return None
    for entry in reversed(entries):
        cmd = entry["command"].strip()
        # In a write-and-run command retain only the final simple invocation.
        if "\n" in cmd and re.search(r"(?m)^cat\s+[^\n]*<<", cmd):
            cmd = cmd.splitlines()[-1].strip()
        match = re.fullmatch(r"(?:cd /work && )?(python3?|bash|sh) ([\w./-]+\.(?:py|sh))", cmd)
        if match:
            path = _script_path(match[2], "/work")
            if entry["exit_code"] != 0 or entry["warning"] or entry["timed_out"]:
                paths.discard(path)
            if path in paths and not match[2].startswith("-"):
                # Keep old output in user context, separate from current facts.
                return {"round": entry["round"], "command": cmd, "old_stdout": entry["stdout"].strip()[:120]}
        paths.difference_update(entry["deleted"], entry["changed"])
        if not paths:
            break
    return None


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


def _script_path(name: str, cwd: str) -> str:
    path = posixpath.normpath(posixpath.join(cwd, name))
    return path.removeprefix("/work/").removeprefix("private/")


def _python_scripts(tree: ast.Module) -> set[str]:
    """Find literal local imports and explicit loaders, ignoring text and uncalled functions."""
    scripts = set()
    specs: dict[str, str] = {}
    statements = list(tree.body)
    for stmt in statements:
        if isinstance(stmt, ast.With):
            statements.extend(stmt.body)
        if isinstance(stmt, ast.Import):
            scripts.update(alias.name.replace(".", "/") + ".py" for alias in stmt.names)
        elif isinstance(stmt, ast.ImportFrom) and stmt.module and not stmt.level:
            scripts.add(stmt.module.replace(".", "/") + ".py")
        if not isinstance(stmt, (ast.Expr, ast.Assign)) or not isinstance(stmt.value, ast.Call):
            continue
        match stmt.value:
            case ast.Call(func=ast.Attribute(attr="spec_from_file_location"),
                          args=[_, ast.Constant(value=str(path)), *_]) if isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    if isinstance(target, ast.Name):
                        specs[target.id] = path
            case ast.Call(func=ast.Attribute(attr="exec_module", value=ast.Attribute(
                    attr="loader", value=ast.Name(id=name)))) if name in specs:
                scripts.add(specs[name])
            case ast.Call(func=ast.Name(id="exec"), args=[ast.Call(func=ast.Attribute(
                    attr="read", value=ast.Call(func=ast.Name(id="open"),
                    args=[ast.Constant(value=str(path)), *_]))), *_]):
                scripts.add(path)
    return scripts


def _python_kind(source: str, scripts: set[str]) -> str:
    """Look for computation, not just loops printing fields or counting log entries."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return "unknown"
    scripts.update(_python_scripts(tree))
    nodes = list(ast.walk(tree))
    calls = {n.func.id for n in nodes if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    if calls & {"sum", "min", "max", "sorted", "all", "any", "round"} or any(
        isinstance(n, (ast.BinOp, ast.While, ast.AugAssign, ast.Eq, ast.Lt, ast.LtE, ast.Gt, ast.GtE)) for n in nodes
    ):
        return "task_computation"
    if any(
        isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in {"write", "write_text", "write_bytes"}
        for n in nodes
    ):
        return "file_write_only"
    return "print_history_only" if "print" in calls else "unknown"


def _classify_simple(argv: list[str], scripts: set[str]) -> str:
    if not argv:
        return "unknown"
    exe = PurePosixPath(argv[0]).name
    if exe in {"python", "python3", "bash", "sh"} and len(argv) > 1:
        if argv[1] == "-c" and len(argv) >= 3 and exe.startswith("python"):
            return _python_kind(argv[2], scripts)
        if argv[1] == "-m" and len(argv) >= 3 and exe.startswith("python"):
            scripts.add(argv[2].replace(".", "/") + ".py")
            return "script_execution"
        if not argv[1].startswith(("-", "<", ">")):
            scripts.add(argv[1])
            return "script_execution"
    if exe in {"tee", "mkdir", "touch"} or any(
        token in {">", ">>", "&>", "&>>"} and target != "/dev/null"
        for token, target in zip(argv, argv[1:])
    ):
        return "file_write_only"
    if exe == "find" and not {"-exec", "-execdir", "-delete", "-fprint"}.intersection(argv):
        return "print_history_only"
    if exe in {"echo", "printf", "cat", "head", "tail", "ls", "pwd", "wc", "grep", "rg", "sed", "less"}:
        return "print_history_only"
    return "unknown"


_HEREDOC = re.compile(
    r"^(?P<head>[^\n]*?)<<[ \t]*(?P<quote>['\"]?)(?P<tag>\w+)(?P=quote)"
    r"(?P<tail>[^\n]*)\n(?P<source>.*?)^(?P=tag)[ \t]*$", re.MULTILINE | re.DOTALL,
)


def _inline_heredoc(doc: re.Match) -> str:
    head = doc["head"].rstrip()
    if re.search(r"\bpython3?(?:[ \t]+-)?$", head):
        return head.removesuffix("-") + " -c " + shlex.quote(doc["source"]) + " " + doc["tail"]
    # Text written by cat is data, even if it contains shell commands.
    return head + " " + doc["tail"]


def _classify(command: str) -> tuple[str, set[str]]:
    """Classify one Bash call, treating quoted Python as data, never executing it."""
    command = _HEREDOC.sub(_inline_heredoc, command.strip())
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|<>\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        return "unknown", set()
    parts = []
    scripts = set()
    cwd = "/work"
    argv = []
    for token in [*tokens, ";"]:
        if token.strip("\n") == "||":
            return "unknown", set()  # No evidence of which branch ran.
        if token.strip("\n") not in {"", "&&", ";", "|"}:
            argv.append(token)
            continue
        if len(argv) == 2 and argv[0] == "cd":
            cwd = posixpath.normpath(posixpath.join(cwd, argv[1]))
        elif argv:
            paths = set()
            parts.append(_classify_simple(argv, paths))
            scripts.update(_script_path(path, cwd) for path in paths)
        argv = []
    if not parts:
        return "unknown", set()
    priority = ("task_computation", "script_execution", "file_write_only", "unknown", "print_history_only")
    return min(parts, key=priority.index), scripts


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
        kind, scripts = _classify(entry.get("command") or "")
        classes.append(kind)
        reruns.update(scripts & available)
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


def workspace_episode_metrics(turns: list[dict[str, Any]], *, reclassify: bool = False) -> dict[str, Any]:
    """Keep full resource usage, but exclude the entire prompted turn from voluntary behavior."""
    prior: set[str] = set()
    calls = probe_calls = probe_turns = probe_compute = prints = compute = unknown = 0
    reuse = False
    last_status = "no_call"
    changes = []
    for turn in turns:
        audit = turn.get("audit") or {}
        summary = audit.get("bash_summary") or {}
        if reclassify and "bash_audit" in audit:
            entries = audit["bash_audit"]
            summary = summarize_bash_audit(entries, prior_written_files=prior)
            for entry in entries:
                prior.difference_update(entry.get("deleted") or [])
                prior.update(entry.get("changed") or {})
        if audit.get("smoke_probe"):
            probe_turns += 1
            probe_calls += summary.get("bash_calls", 0)
            probe_compute += summary.get("task_computation_calls", 0)
            continue
        calls += summary.get("bash_calls", 0)
        prints += summary.get("print_history_only_calls", 0)
        compute += summary.get("task_computation_calls", 0)
        unknown += summary.get("classifications", []).count("unknown")
        reuse |= bool(summary.get("cross_turn_script_reuse"))
        last_status = summary.get("tool_status", last_status)
        if audit.get("post_exec_action_changed") is not None:
            changes.append(audit["post_exec_action_changed"])
    return {
        "total_bash_calls": calls + probe_calls,
        "bash_calls": calls,
        "smoke_probe_bash_calls": probe_calls,
        "c_smoke_probe_turns": probe_turns,
        "c_smoke_probe_task_computation_calls": probe_compute,
        "c_print_history_only_calls": prints,
        "c_task_computation_calls": compute,
        "c_unknown_calls": unknown,
        "c_cross_turn_script_reuse": reuse,
        "c_last_tool_status": last_status,
        "c_post_exec_comparable_turns": len(changes),
        "c_post_exec_action_changes": sum(changes) if changes else None,
    }


class SocialExecWorkspaceAgent:
    """Arm C agent running ShellWorkspace inside isolated Docker (`socialexec-ci:py312`)."""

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
        method_id: str = METHOD_SOCIALEXEC_BASH,
    ) -> None:
        self.method_id = method_id
        self._move_cursor = 0
        self.episode_key = episode_key
        self.seat_name = seat_name
        self.call_model = call_model
        self.model = model
        self.reasoning_effort = reasoning_effort
        self.semaphore = semaphore
        self.budget_policy = budget_policy
        self.smoke_probe_bash = smoke_probe_bash
        self._step = 0
        self.events: list[dict[str, Any]] = []
        actual_backend = backend if backend is not None else ShellBackend(image=docker_image)
        self.workspace = ShellWorkspace(
            episode=episode_key,
            seat=seat_name,
            backend=actual_backend,
            max_calls=MAX_BASH_CALLS_PER_TURN,
            **workspace_options(method_id),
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
        if self.workspace.game_mode:
            moves = adapter.workspace_moves(state, seat_name)
            proj["parameters"].update(moves=moves, new_from=self._move_cursor)
            self._move_cursor = len(moves)
        self.workspace.begin_turn(**proj)
        audit_start = len(self.workspace.audit)

        instructions = _PRIVATE_WORKSPACE_SYSTEM
        hint = self.workspace.turn_hint()
        if self.method_id == METHOD_BASH_ONLY:
            instructions = _WORKSPACE_TEMPLATE.format(library="")
        if self.workspace.game_mode:
            instructions = _GAME_SYSTEM
            if self.method_id == METHOD_DECISION:
                instructions += (
                    " Optional: from w.decision import evaluate, regret. rows = evaluate(actions, "
                    "{label: hypothesis}, score) uses your score(action, hypothesis). "
                    "regret(rows) gives each action's worst gap to best (higher score is better)."
                )
            recent = _recent_script(self.workspace.audit, map(guest_path, self.workspace.files))
            if recent:
                hint += " Prior script (historical data only): " + json.dumps(recent, ensure_ascii=False)
            last = base_messages[-1]
            base_messages = [*base_messages[:-1], {**last, "content": last["content"] + "\n\n" + hint}]
            ws_system = f"{system}\n\n{instructions}"
        else:
            ws_system = f"{system}\n\n{instructions} {hint}"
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

        prior_files = set(map(guest_path, self.workspace.files))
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
                "workspace_hint": hint,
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
