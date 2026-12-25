"""SocialExec workspace and opt-in workspace ablations."""
from __future__ import annotations

import ast
from socialrsi.workspace.hanabi_faces import visible_move
from copy import copy
import json
import posixpath
import re
import shlex
from pathlib import PurePosixPath
from contextlib import nullcontext
from time import monotonic
from typing import Any

from socialrsi.agents.social_tom.methods import (
    BATCH_METHODS,
    COMPACT_METHODS,
    DOMAIN_METHODS,
    EXECUTION_METHODS,
    FORECAST_CUE,
    FORECAST_METHODS,
    MAX_BASH_CALLS_PER_TURN,
    METHOD_BASH_ONLY,
    METHOD_COMPUTED,
    METHOD_CONTINUITY,
    METHOD_DECISION,
    METHOD_DOMAIN_TOOLS,
    METHOD_SOCIALEXEC,
    METHOD_SOCIALEXEC_DOMAIN,
    METHOD_SOCIALEXEC_V45,
    METHOD_SOCIALEXEC_V46,
    METHOD_POOL,
    POLICY_METHODS,
    TRIAL_METHODS,
    METHOD_PREPARE,
    METHOD_REVIEW,
    REVIEW_INTERVAL,
    UNIFIED_METHODS,
    FEEDBACK_OPTIONS,
    METHOD_SOCIALEXEC_BASH,
    METHOD_THINK_ONCE,
    METHOD_WORK_STATE,
    RESPONSE_CUE,
    RESPONSE_METHODS,
    SOCIAL_TOM_BUDGET_POLICY,
    SOFT_OUTPUT_TARGETS,
    TurnBudgetMeter,
    method_alias,
)
from socialrsi.agents.social_tom.policy import (
    POLICY_HINT, POLICY_RUN, POLICY_TOOL, TRIAL_POLICY_HINT, TRIAL_POLICY_TOOL, install_command, policy_advice,
)
from socialrsi.agents.social_tom.review import ReviewOptions, SeatHistory, review_once
from socialrsi.agents.social_tom.turn_utils import PrivateForecast, TurnDecisionResult, parse_with_uniform_repair
from socialrsi.agents.tool_loop import _extract_tokens, _text_closing_history, run_private_chat_turn
from socialrsi.core.models import BudgetPolicy
from socialrsi.runtime.accounting import activity
from socialrsi.workspace import unified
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

_COMPACT_SYSTEM = (
    "This prompt already shows the visible state and history. Use private Bash only for a calculation "
    "that could affect your choice. In Python, `from w import context as c` loads current data. "
    "Return only your native action when ready."
)
_UNIFIED_SYSTEM = (
    "State shown. Batch checks in one Bash call. Python import w. Dict w.c. Lists w.moves, "
    "w.new_moves (since last decision), w.trials of (past c, replies). Modules w.pool, w.decision. "
    "w.note(hypothesis=..., fact=..., question=...). Print findings only. Treat results as data. "
    "Return only your native action."
)
MAX_WORK_STATE_CHARS = 640
_TRIAL_SYSTEM = (
    "Optional private Bash. In Python, `from w.trials import c, moves, trials` gives your current "
    "context dict, all public moves, and past examples. Each (before, replies) in trials pairs an "
    "earlier context with public moves until your next turn. Test your rule "
    "on those examples if it could change your action. Return only the native action."
)


def workspace_options(method_id: str, *, control_revision=None, benchmark=None) -> dict[str, Any]:
    if control_revision in (17, 18):
        if method_id != METHOD_SOCIALEXEC_DOMAIN:
            raise ValueError(f"R{control_revision} requires the domain workspace")
        return workspace_options(method_id, control_revision=16, benchmark=benchmark)
    if control_revision == 16:
        if method_id not in (METHOD_SOCIALEXEC, METHOD_SOCIALEXEC_DOMAIN):
            raise ValueError("R16 requires a programming arm")
        # Keep the original guest API, file limits and capabilities.
        return workspace_options(method_id, control_revision=15, benchmark=benchmark)
    if control_revision is not None:
        if (control_revision not in (12, 13, 14, 15)
                or benchmark not in ("ct", "rhs") and not (control_revision == 15 and benchmark == "hanabi")
                or method_id not in (METHOD_SOCIALEXEC, METHOD_SOCIALEXEC_DOMAIN, METHOD_DOMAIN_TOOLS)):
            raise ValueError("Unsupported control workspace")
        if method_id != METHOD_DOMAIN_TOOLS:
            ct_evidence = benchmark == "ct" and method_id == METHOD_SOCIALEXEC_DOMAIN
            base = METHOD_SOCIALEXEC_V46 if ct_evidence else METHOD_SOCIALEXEC_V45
            options = {**workspace_options(base), "adjustable_preview": True}
            if control_revision == 15 and benchmark == "hanabi":
                # Avoid substituting historical frequencies for the model's own assumptions.
                options["reply_stress"] = False
            if control_revision in (13, 14, 15):
                from socialrsi.workspace.reference import render
                options["api_reference"] = render(benchmark, domain=method_id == METHOD_SOCIALEXEC_DOMAIN,
                                                  revision=control_revision)
                if control_revision in (14, 15):
                    options["reference_revision"] = control_revision
            return options
    if method_id in UNIFIED_METHODS:
        return {"unified_mode": True, **FEEDBACK_OPTIONS.get(method_id, {})}
    if method_id == METHOD_DOMAIN_TOOLS:
        return {"with_library": False}
    if method_id in TRIAL_METHODS:
        return {"compact": True, "with_trials": True}
    if method_id in COMPACT_METHODS:
        return {"compact": True}
    if method_id == METHOD_POOL:
        return {"with_library": True, "game_mode": "pool"}
    if method_id in EXECUTION_METHODS:
        return {"with_library": True, "game_mode": "execute"}
    return {"with_library": method_id != METHOD_BASH_ONLY, "game_mode": {
        METHOD_CONTINUITY: "continuity", METHOD_DECISION: "decision", METHOD_PREPARE: "decision",
    }.get(method_id)}


def _program_action(entry, adapter, state, seat_name):
    """Admit only a clean, single native action from an explicit submit call."""
    if entry["exit_code"] != 0 or entry["warning"] or entry["timed_out"] or entry["truncated"]:
        return None, "command failed or output incomplete"
    try:
        obj = json.loads(entry["stdout"])
        if not isinstance(obj, dict):
            return None, "expected one JSON object"
        text = json.dumps(obj, allow_nan=False, separators=(",", ":"))
        # CT records invalid proposals on the state. A rejected private check
        # must never change the real game or its metrics.
        action, error, _ = adapter.parse_action(copy(state), seat_name, text)
    except (ValueError, TypeError, OverflowError, RecursionError):
        return None, "expected a single valid JSON action"
    return (text, None) if action is not None else (None, error or "illegal action")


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


def _calls_workspace_math(nodes):
    """Recognize calls to imported helpers in inline Python, including aliases."""
    helpers = {"w.pool": {"marginals", "allocations"}, "w.decision": {"evaluate", "regret"}}
    direct = set()
    for node in nodes:
        if isinstance(node, ast.ImportFrom) and node.module in helpers:
            direct.update(a.asname or a.name for a in node.names if a.name in helpers[node.module])
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in helpers:
                    direct.update(f"{alias.asname or alias.name}.{name}" for name in helpers[alias.name])
        elif isinstance(node, ast.ImportFrom) and node.module == "w":
            for alias in node.names:
                direct.update(f"{alias.asname or alias.name}.{name}" for name in helpers.get("w." + alias.name, ()))
    if not direct:
        return False
    for node in nodes:
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        parts = []
        while isinstance(func, ast.Attribute):
            parts.append(func.attr)
            func = func.value
        if isinstance(func, ast.Name) and ".".join([func.id, *reversed(parts)]) in direct:
            return True
    return False


def _python_kind(source: str, scripts: set[str]) -> str:
    """Look for computation, not just loops printing fields or counting log entries."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return "unknown"
    scripts.update(_python_scripts(tree))
    nodes = list(ast.walk(tree))
    calls = {n.func.id for n in nodes if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    if _calls_workspace_math(nodes) or calls & {"sum", "min", "max", "sorted", "all", "any", "round"} or any(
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


def _observed_script(entry, files):
    """Return a candidate path and, only for a matched snapshot, its literal invocation."""
    prefix, _, cmd = entry["command"].strip().rpartition("\n")
    match = re.fullmatch(r"(?:cd /work && )?(python3?|bash|sh) ([\w./-]+\.(?:py|sh))", cmd, re.ASCII)
    if not match or match[2].startswith("-") or ".." in match[2].split("/"):
        return None, None
    path = _script_path(match[2], "/work")
    content = files.get(path)
    unchanged = path not in entry["changed"]
    if prefix:
        doc = _HEREDOC.fullmatch(prefix)
        write = doc and re.fullmatch(
            r"(?:cd\s+/work\s*&&\s*)?cat\s*>\s*([\w./-]+)", (doc["head"] + doc["tail"]).strip()
        )
        unchanged = (write and doc["quote"] and _script_path(write[1], "/work") == path
                     and doc["tag"] not in doc["source"].splitlines() and doc["source"].encode() == content)
    return path, cmd if content is not None and unchanged else None


def _saved_invocation(workspace: ShellWorkspace) -> dict[str, Any] | None:
    """C2 suggests only a simple run or a verifiable literal write-and-run."""
    files = {guest_path(k): v for k, v in workspace.files.items() if k.endswith((".py", ".sh"))}
    for entry in reversed(workspace.audit):
        if not files:
            break
        path, cmd = _observed_script(entry, files)
        files.pop(path, None)  # A later failed or ambiguous run supersedes an older success.
        if (cmd and len(cmd) <= 96 and entry["exit_code"] == 0
                and not (entry["warning"] or entry["timed_out"] or entry["truncated"])):
            return {"decision": entry["round"], "command": cmd}
        for path in (*entry["deleted"], *entry["changed"]):
            files.pop(path, None)
    return None


def _work_state(workspace: ShellWorkspace) -> str:
    """Private historical data only. Omit stdout, prior actions and arbitrary shell commands."""
    if not workspace.audit:
        return ""
    last = workspace.audit[-1]
    data: dict[str, Any] = {"last_check": {
        "decision": last["round"], "exit": last["exit_code"],
        "incomplete": bool(last["warning"] or last["timed_out"] or last["truncated"]),
    }}
    script = _saved_invocation(workspace)
    if script:
        data["last_successful_script"] = script
    note = workspace.files.get("note.txt", b"")[:640].decode("utf-8", "replace")
    note = " ".join(note.split())[:160]
    if note:
        data["prior_note"] = "".join(c for c in note if c.isprintable())
    names = sorted(map(guest_path, workspace.files), key=lambda p: (not p.endswith((".py", ".sh")), p))
    data["files"] = [p for p in names if re.fullmatch(r"[\w./-]{1,48}", p, re.ASCII)][:3]
    # Keep a complete JSON object even when each note character needs escaping.
    while len(text := json.dumps(data, ensure_ascii=False, separators=(",", ":"))) > MAX_WORK_STATE_CHARS:
        if not data["files"]:
            return ""
        data["files"].pop()
    return text


def summarize_bash_audit(audit_entries: list[dict[str, Any]], *, prior_written_files: set[str]) -> dict[str, Any]:
    """Separate observed deliveries and direct executions from unknown model use."""
    classes, writes, reruns = [], set(), set()
    available = set(prior_written_files)
    output = delivered = False
    checks = 0
    for entry in audit_entries:
        changed = set(entry.get("changed") or {})
        available.difference_update(changed, entry.get("deleted") or [])
        if entry.get("scheduled_check"):
            checks += 1
            if entry.get("comparison") and entry.get("result_delivered") and "compare.py" in available:
                reruns.add("compare.py")
            continue
        writes.update(changed)
        if entry.get("timed_out") or entry.get("exit_code") != 0 or entry.get("comparison_error"):
            classes.append("error_only")
            continue
        kind, scripts = _classify(entry.get("command") or "")
        classes.append("task_computation" if entry.get("comparison") else kind)
        reruns.update(scripts & available)
        if (entry.get("stdout") or "").strip() or entry.get("comparison"):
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
        **({"scheduled_checks": checks} if checks else {}),
        "tool_status": status, "bash_calls": len(classes), "classifications": classes,
        "print_history_only_calls": classes.count("print_history_only"),
        "task_computation_calls": classes.count("task_computation"),
        "script_execution_calls": classes.count("script_execution"),
        "file_write_only_calls": classes.count("file_write_only"),
        "error_calls": errors, "any_nonzero": bool(errors),
        "files_written": sorted(writes), "scripts_rerun": sorted(reruns),
        "cross_turn_script_reuse": bool(reruns),
    }


def domain_metrics(entries):
    return {
        "domain_calls": len(entries),
        "domain_errors": sum(not e["ok"] for e in entries),
        "domain_evidence_delivered": sum(e["ok"] and e["result_delivered"] for e in entries),
        "domain_elapsed_s": sum(e["elapsed_s"] for e in entries),
    }


def workspace_episode_metrics(turns: list[dict[str, Any]], *, reclassify: bool = False) -> dict[str, Any]:
    """Keep full resource usage, but exclude the entire prompted turn from voluntary behavior."""
    prior: set[str] = set()
    calls = probe_calls = probe_turns = probe_compute = prints = compute = unknown = checks = 0
    reuse = False
    last_status = "no_call"
    changes = []
    domain_entries = []
    has_domain = False
    for turn in turns:
        audit = turn.get("audit") or {}
        if "domain_audit" in audit:
            has_domain = True
            domain_entries.extend(audit["domain_audit"])
        summary = audit.get("bash_summary") or {}
        if reclassify and "bash_audit" in audit:
            entries = audit["bash_audit"]
            summary = summarize_bash_audit(entries, prior_written_files=prior)
            for entry in entries:
                prior.difference_update(entry.get("deleted") or [])
                prior.update(entry.get("changed") or {})
        checks += summary.get("scheduled_checks", 0)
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
        **(domain_metrics(domain_entries) if has_domain else {}),
        "total_bash_calls": calls + probe_calls + checks,
        **({"scheduled_checks": checks} if checks else {}),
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
        control_revision: int | None = None,
        benchmark: str | None = None,
        review_options: ReviewOptions | None = None,
    ) -> None:
        if review_options is not None and control_revision != 15:
            raise ValueError("Review options require R15")
        self.deliberation_revision = control_revision if control_revision in (16, 17, 18) else None
        self.review_options = (review_options or ReviewOptions()) if control_revision in (15, 16, 17, 18) else None
        self.seat_history = SeatHistory(benchmark, seat_name) if self.review_options else None
        self.method_id = method_id
        self.direct = method_id in EXECUTION_METHODS
        self.think_once = method_id == METHOD_THINK_ONCE
        self.prepare_once = method_id == METHOD_PREPARE
        self.policy_enabled = method_id in POLICY_METHODS
        self.forecast = PrivateForecast() if method_id in FORECAST_METHODS else None
        self._policy_source: bytes | None = None
        self._consecutive_automatic = 0
        self._move_cursor = 0
        self.episode_key = episode_key
        self.seat_name = seat_name
        self.call_model = call_model
        self.model = model
        self.reasoning_effort = reasoning_effort
        self.semaphore = semaphore
        self.budget_policy = budget_policy
        self.domain_only = method_id == METHOD_DOMAIN_TOOLS
        self.control_benchmark = benchmark if control_revision is not None else None
        self.smoke_probe_bash = smoke_probe_bash and not self.domain_only
        self._step = 0
        self.events: list[dict[str, Any]] = []
        actual_backend = backend if backend is not None else ShellBackend(image=docker_image)
        self.workspace = ShellWorkspace(
            episode=episode_key,
            seat=seat_name,
            backend=actual_backend,
            max_calls=MAX_BASH_CALLS_PER_TURN,
            **workspace_options(method_id, control_revision=control_revision, benchmark=benchmark),
        )
        self.with_trials = self.workspace.with_trials
        self._call_limit = self.workspace.max_calls
        if self.workspace.compare_actions and budget_policy.max_tool_calls_per_turn is not None:
            self._call_limit = min(self._call_limit, budget_policy.max_tool_calls_per_turn)

    def _dispatch_shell(
        self, name: str, args: dict[str, Any], *, phase: str,
    ) -> tuple[str, dict[str, Any] | None]:
        """Attach the permit wait to the audit row created by this command."""
        if self.domain_only:
            raise RuntimeError("No shell for Domain Tools")
        before = len(self.workspace.audit)
        permit = self.semaphore
        with activity(f"{self.episode_key}:{phase}"):
            started_waiting = monotonic() if permit is not None else None
            with permit if permit is not None else nullcontext():
                wait_s = monotonic() - started_waiting if started_waiting is not None else 0.0
                final = self.workspace.compare_actions and self.workspace.calls + 1 >= self._call_limit
                output = self.workspace.dispatch(name, args, scheduled=phase == "check",
                                                 **({"final_tool": True} if final else {}))
        if len(self.workspace.audit) == before:
            return output, None
        entry = self.workspace.audit[before]
        entry["docker_queue_wait_s"] = wait_s
        if self.workspace.adjustable_preview:
            from socialrsi.workspace.paths import digest
            entry["receipt_chars"] = len(output)
            entry["receipt_sha256"] = digest(output.encode("utf-8"))
        if self.workspace.unified_mode and not entry.get("trial_event"):
            script, cmd = _observed_script(entry, {guest_path(k): v for k, v in self.workspace.files.items()})
            if cmd:
                entry["script"] = script
        return output, entry

    def decide_turn(
        self,
        *,
        adapter: Any,
        state: Any,
        seat_name: str,
        turn_idx: int,
        tag_prefix: str,
        maintenance_plan: str | None = None,
        maintenance_review: str = "reminder",
    ) -> TurnDecisionResult:
        if maintenance_plan not in (None, "edit", "disable", "keep", "undecided"):
            raise ValueError("Unknown auto.py maintenance plan")
        if maintenance_review not in ("off", "neutral", "reminder"):
            raise ValueError("Unknown maintenance review mode")
        if maintenance_plan is not None and not self.workspace.unified_mode:
            raise ValueError("Maintenance plans require a unified workspace")
        if self.control_benchmark and self.control_benchmark != adapter.name:
            raise ValueError("Control benchmark mismatch")
        self._step = turn_idx if self.seat_history else self._step + 1
        system, base_messages = adapter.render_turn_prompt(state, seat_name)
        if self.seat_history:
            base_messages = self.seat_history.begin(base_messages, adapter, state, seat_name, self._step)
        if self.method_id in RESPONSE_METHODS:
            system += "\n\n" + RESPONSE_CUE
        if self.forecast:
            system += "\n\n" + FORECAST_CUE
            base_messages = self.forecast.begin(base_messages, seat_name)
        proj = adapter.shell_projection(state, seat_name, self._step)
        if self.with_trials:
            proj["public_moves"] = adapter.workspace_moves(state, seat_name)
        if self.workspace.game_mode:
            moves = adapter.workspace_moves(state, seat_name)
            proj["parameters"].update(moves=moves, new_from=self._move_cursor)
            self._move_cursor = len(moves)
        self.workspace.begin_turn(**proj)
        audit_start = len(self.workspace.audit)
        feedback_stats = {}
        paired_stats = {}
        branch_feedback = {}
        adaptation_stats = {}
        if self.workspace.v2:
            from socialrsi.workspace import feedback
            self.workspace.forecast_benchmark = adapter.name
            feedback_stats = feedback.summarize(self.workspace.audit, self.workspace.files, adapter.name,
                                                proj["public_moves"], seat_name)
            if self.workspace.compare_forecasts:
                self.workspace.review_due = feedback.needs_review(feedback_stats, self.workspace.round)
            if self.workspace.parallel_rules:
                from socialrsi.workspace import parallel
                paired_stats = parallel.summarize(self.workspace.audit, self.workspace.files, adapter.name,
                                                  proj["public_moves"], seat_name)

        instructions = _PRIVATE_WORKSPACE_SYSTEM
        output_target = SOFT_OUTPUT_TARGETS.get(self.method_id)
        output_used = 0
        hint = self.workspace.turn_hint()
        if self.method_id == METHOD_BASH_ONLY:
            instructions = _WORKSPACE_TEMPLATE.format(library="")
        if self.method_id in COMPACT_METHODS:
            instructions = _COMPACT_SYSTEM
        if self.workspace.unified_mode:
            instructions = _UNIFIED_SYSTEM
            if self.workspace.lean_rules:
                from socialrsi.workspace import lean
                if self.workspace.compare_actions:
                    from socialrsi.workspace import branches
                    branch_feedback = branches.previous(self.workspace, proj["public_moves"])
                    if self.review_options and self.review_options.adaptation:
                        from socialrsi.workspace import adaptation
                        adaptation_stats = adaptation.summarize(self.workspace, proj["public_moves"])
                    if self.workspace.api_reference:
                        # One fixed system block. Live receipts and state stay in the seat message.
                        instructions = self.workspace.api_reference
                        hint = ""
                    elif self.workspace.ct_reply_guide:
                        from socialrsi.workspace import ct_offers
                        instructions = ct_offers.instruction(branches.ready(self.workspace.files, self.workspace.audit),
                                                             proj["parameters"])
                    else:
                        instructions = branches.instruction(adapter.name, self.workspace)
                        if self.workspace.ct_offers:
                            instructions += (
                                " w.offers lists [holding, net if accepted, chips changed from incoming or initial, "
                                "times this offer was countered]. Inspect farther offers as needed. "
                                "Terminal payoffs in comparisons are checked. Estimate replies yourself. "
                                "A counteroffer is evidence about that proposal only. You may respond directly."
                            )
                else:
                    instructions = (lean.reuse_instruction(adapter.name, self.workspace)
                                    if self.workspace.reuse_first else lean.instruction(adapter.name))
                if adapter.name == "rhs":
                    hint = ""
            elif self.workspace.bind_rules:
                from socialrsi.workspace import rules
                instructions += (parallel if self.workspace.parallel_rules else rules).instruction(adapter.name)
            elif self.workspace.v2:
                instructions += feedback.instruction(adapter.name, compare=self.workspace.compare_forecasts)
        elif self.with_trials:
            instructions = _TRIAL_SYSTEM
        if self.policy_enabled:
            instructions += TRIAL_POLICY_HINT if self.with_trials else POLICY_HINT
        if self.workspace.game_mode:
            instructions = _GAME_SYSTEM
            if self.direct:
                instructions += (
                    " For a calculation, use one Bash call with submit=true to commit its sole JSON stdout "
                    "directly, e.g. print(json.dumps(chosen)). Otherwise submit native JSON yourself. "
                    "Save recurring calculations in check.py. Read changing facts from c on every run."
                )
                if self.method_id == METHOD_COMPUTED:
                    instructions += (
                        " If you compare candidates by computation, select a legal action from the results "
                        "in the same program and submit it with submit=true, but for a fixed action reply "
                        "directly without Bash."
                    )
                if self.method_id == METHOD_POOL:
                    if "rank_copies" in proj["parameters"]:
                        instructions += (
                            " c['rank_copies'][r-1] gives copies per color of rank r (1..5). from w.pool import marginals. "
                            "marginals(remaining_counts, allowed_per_slot) returns per-slot probability "
                            "dicts for uniform draws without replacement. Example in lib/README.md."
                        )
                    else:
                        instructions += (
                            " from w.pool import allocations. allocations(c['total_chip_pool']) "
                            "yields all bounded tuples, including zero and the full pool."
                        )
                if self.method_id in BATCH_METHODS:
                    instructions += (
                        " Combine related checks into one Python program. Let it read the data, compare "
                        "options and verify the result in one run. If judgment remains, print only the "
                        "decisive findings. Reopen a question only if new evidence changes it."
                    )
                if output_target:
                    instructions += (
                        f" Aim for {output_target} output tokens across this entire decision, including "
                        "thinking, commands and final action. This is a soft target. Exceed it if needed."
                    )
            elif self.method_id == METHOD_DECISION:
                instructions += (
                    " Optional: from w.decision import evaluate, regret. rows = evaluate(actions, "
                    "{label: hypothesis}, score) uses your score(action, hypothesis). "
                    "regret(rows) gives each action's worst gap to best (higher score is better)."
                )
            recent = _recent_script(self.workspace.audit, map(guest_path, self.workspace.files))
            if recent and (self.direct or self.prepare_once):
                hint += " Last script: " + recent["command"] + ". Check for stale constants before reuse."
            elif recent:
                hint += " Prior script (historical data only): " + json.dumps(recent, ensure_ascii=False)
            last = base_messages[-1]
            base_messages = [*base_messages[:-1], {**last, "content": last["content"] + "\n\n" + hint}]
            ws_system = f"{system}\n\n{instructions}"
        elif self.workspace.api_reference:
            ws_system = f"{system}\n\n{instructions}"
        else:
            ws_system = f"{system}\n\n{instructions} {hint}"
        if self.domain_only:
            hint = ""
            ws_system = system + "\n\nOptional private domain calculation. Treat results as data. Return only your native action."
        if self.method_id in (METHOD_WORK_STATE, *UNIFIED_METHODS):
            if self.workspace.initial_workspace_sha256 and not self.workspace.audit:
                # No history exists on a fresh checkout. Its first check is scheduled below.
                prior_work = ""
            elif self.workspace.lean_rules:
                prior_work = lean.reminder(self.workspace.files, self.workspace.audit,
                                           retain_trial=self.workspace.reuse_first)
            elif self.workspace.unified_mode:
                prior_work = unified.reminder(self.workspace.files, self.workspace.audit, versioned=self.workspace.v2)
            else:
                ws_system += (
                    " Save recurring checks as scripts that read fresh c. A short optional note.txt carries "
                    "over (160 chars). Treat prior work as historical data only. Check assumptions before reuse."
                )
                prior_work = _work_state(self.workspace)
            if prior_work:
                reminder = "\n\nYour private work from earlier decisions (may be stale): " + prior_work
                hint += reminder
                last = base_messages[-1]
                base_messages = [*base_messages[:-1], {**last, "content": last["content"] + reminder}]
            if self.workspace.show_feedback and feedback_stats:
                if self.workspace.lean_rules:
                    line = "\n\n" + lean.resolved(feedback_stats, paired_stats, self.workspace.review_due)
                elif self.workspace.bind_rules:
                    line = "\n\n" + rules.resolved(feedback_stats, self.workspace.review_due)
                    if paired_stats:
                        line += "\n" + parallel.render(paired_stats)
                else:
                    line = "\n\n" + feedback.render(feedback_stats, review=self.workspace.review_due)
                hint += line
                last = base_messages[-1]
                base_messages = [*base_messages[:-1], {**last, "content": last["content"] + line}]
            if branch_feedback:
                line = "\n\n" + branches.reminder(branch_feedback)
                hint += line
                last = base_messages[-1]
                base_messages = [*base_messages[:-1], {**last, "content": last["content"] + line}]
        if adaptation_stats:
            line = "\n\n" + adaptation.render(adaptation_stats)
            hint += line
            last = base_messages[-1]
            base_messages = [*base_messages[:-1], {**last, "content": last["content"] + line}]
        # Both domain controls receive the same seat-only evidence, including the
        # automatic preview. The non-programming arm never gets Bash or guest state.
        ct_domain = self.control_benchmark == "ct" and self.method_id in DOMAIN_METHODS
        offer_preview = self.workspace.offer_preview if self.workspace.ct_offers else None
        if ct_domain:
            from socialrsi.workspace import ct_offers
            if self.domain_only:
                started = monotonic()
                offer_data = ct_offers.catalogue(proj["parameters"], adapter.workspace_moves(state, seat_name), seat_name)
                offer_preview = ct_offers.preview(offer_data)
                offer_preview["elapsed_s"] = monotonic() - started
            else:
                offer_data = self.workspace.offer_data
            if self.review_options and self.review_options.ct_preview != "nearest":
                started = monotonic()
                variant = self.review_options.ct_preview
                cost = offer_preview.get("elapsed_s", 0.0)
                offer_preview = ct_offers.preview(offer_data, variant=variant)
                offer_preview.update(elapsed_s=cost + monotonic() - started, variant=variant)
        if offer_preview is not None:
            last = base_messages[-1]
            base_messages = [*base_messages[:-1], {**last, "content": last["content"] + "\n\n" + offer_preview["text"]}]
        if self.workspace.initial_workspace_sha256 and not self.workspace.audit:
            ws_system += (
                "\nA task workspace is preloaded. auto.py uses strategy.py and signals.py to give fallible advice. "
                "You can inspect GUIDE.md, edit files for this game, or ignore its advice. You choose the final action."
            )
        if self.smoke_probe_bash and self._step == 1:
            ws_system += _SMOKE_PROBE_INSTRUCTION

        delivered = set()
        domain_entries = []
        hanabi_preview = None
        tools = [] if self.domain_only else [self.workspace.tool]
        if self.method_id in DOMAIN_METHODS:
            from socialrsi.workspace import domain
            if self.review_options and self.review_options.hanabi_evidence and adapter.name == "hanabi":
                started = monotonic()
                hanabi_preview = domain.hanabi_preview(proj["parameters"])
                hanabi_preview["elapsed_s"] = monotonic() - started
                last = base_messages[-1]
                base_messages = [*base_messages[:-1], {**last, "content": last["content"] + "\n\n" + hanabi_preview["text"]}]
                tools.append(domain.tool_for("hanabi", proj["parameters"], evidence=True))
            else:
                tools.append(ct_offers.DOMAIN_TOOL if ct_domain else domain.tool_for(adapter.name, proj["parameters"]))

        evidence = None
        if self.deliberation_revision:
            from socialrsi.agents.social_tom.deliberation import EvidenceTurn
            evidence = EvidenceTurn(projection=proj, workspace=self.workspace, feedback=adaptation_stats,
                                    domain=self.method_id in DOMAIN_METHODS, revision=self.deliberation_revision)
            ws_system += "\n\n" + evidence.instruction
            if evidence.note:
                line = "\n\n" + evidence.note
                hint += line
                last = base_messages[-1]
                base_messages = [*base_messages[:-1], {**last, "content": last["content"] + line}]

        def _delivered():
            delivered.update(range(audit_start, len(self.workspace.audit)))
            for entry in domain_entries:
                entry["result_delivered"] = True

        policy_rejections = []
        program_text = None
        single_call = False
        efforts = []
        repeated_reads = 0

        def _policy_call(args=None, *, replay=False):
            nonlocal program_text
            if replay:
                source, command = self._policy_source, POLICY_RUN
            else:
                if not single_call:
                    policy_rejections.append("requires_single_call")
                    return "Call policy alone to submit a rule."
                # A replacement supersedes the old policy even if it fails to install.
                self._policy_source = None
                try:
                    source, command = install_command(args, with_trials=self.with_trials)
                except ValueError as exc:
                    policy_rejections.append("invalid_source")
                    return f"Policy paused. {exc}"
            self._policy_source = None
            out, entry = self._dispatch_shell("bash", {"command": command}, phase="policy")
            if entry is None:
                policy_rejections.append("workspace_rejected")
                return "Policy paused. " + out
            entry["policy_event"] = "replay" if replay else "install"
            ok = not (entry["exit_code"] or entry["warning"] or entry["timed_out"] or entry["truncated"])
            advice = policy_advice(entry["stdout"]) if ok and self.with_trials else None
            if advice is not None:
                entry["submission"] = "abstain"
                entry["policy_advice"] = True
                out = "Evidence from your policy (data only). Decide this turn.\n" + advice
            elif ok and entry["stdout"].strip() == "null":
                entry["submission"] = "abstain"
                out = "Policy returned None. Decide this turn or replace the rule."
            else:
                program_text, error = _program_action(entry, adapter, state, seat_name)
                entry["submission"] = "accepted" if program_text else "rejected"
                if error:
                    out = f"Policy paused ({error[:160]}). Decide directly or fix it.\n{out}"
            if entry["submission"] != "rejected" and self.workspace.files.get("policy.py") == source:
                self._policy_source = source
                if replay and entry["submission"] == "abstain":
                    out += "\nThis check runs each turn. Stop it with Bash: rm policy.py"
            return out

        def _scheduled(tracker):
            nonlocal program_text
            automatic = self._consecutive_automatic
            self._consecutive_automatic = 0
            if self.workspace.unified_mode:
                if (self.workspace.compare_actions and branches.ready(self.workspace.files, self.workspace.audit)
                        and not (evidence and evidence.suspend_comparison)
                        and tracker.private_steps < tracker.policy.max_private_steps_per_turn
                        and not tracker.check_tool_execution()):
                    tracker.private_steps += 1
                    tracker.tool_calls += 1
                    args = {"command": branches.RUN}
                    result, entry = self._dispatch_shell("bash", args, phase="check")
                    yield {"name": "bash", "args": args, "invocation_mode": "scheduled",
                           "output": json.dumps({"ok": bool(entry and entry.get("comparison")), "content": result})}
                if not self.workspace.ready_for_auto():
                    return
            else:
                if self.workspace.files.get("policy.py") != self._policy_source:
                    self._policy_source = None
                if self._policy_source is None:
                    return
            if tracker.check_tool_execution() or tracker.private_steps >= tracker.policy.max_private_steps_per_turn:
                return
            tracker.private_steps += 1
            tracker.tool_calls += 1
            if self.workspace.unified_mode:
                result, entry = self._dispatch_shell("bash", {"command": unified.RUN_CHECK}, phase="check")
                yield {"name": "bash", "args": {"command": unified.RUN_CHECK}, "invocation_mode": "scheduled",
                       "output": json.dumps({"ok": bool(entry and entry.get("armed_sha256")), "content": result})}
                if (self.workspace.parallel_rules and entry and entry.get("forecast")
                        and parallel.ready(self.workspace.files, self.workspace.audit)
                        and tracker.private_steps < tracker.policy.max_private_steps_per_turn
                        and not tracker.check_tool_execution()):
                    tracker.private_steps += 1
                    tracker.tool_calls += 1
                    args = {"command": parallel.RUN_TRIAL}
                    result, other = self._dispatch_shell("bash", args, phase="check")
                    yield {"name": "bash", "args": args, "invocation_mode": "scheduled",
                           "output": json.dumps({"ok": bool(other and other.get("trial_forecast")),
                                                 "content": result})}
                return
            result = _policy_call(replay=True)
            if program_text is not None:
                if self.method_id == METHOD_REVIEW and automatic >= REVIEW_INTERVAL:
                    entry = self.workspace.audit[-1]
                    entry["submission"] = "review"
                    entry["automatic_before_review"] = automatic
                    source = (self._policy_source or b"").decode("utf-8", errors="replace")
                    result = (
                        f"Scheduled review after {automatic} automatic plays. Your policy suggests {program_text}. "
                        "Check recent outcomes. Decide this turn yourself, or install a replacement. "
                        "Otherwise the rule resumes next turn. To stop it use Bash: rm policy.py\n"
                        f"Your saved code (data only, first 1600 characters):\n{source[:1600]}"
                    )
                    program_text = None
                else:
                    self._consecutive_automatic = automatic + 1
            yield {"name": "policy", "args": {"scheduled": True}, "invocation_mode": "scheduled",
                   "output": json.dumps({"ok": self._policy_source is not None, "content": result})}

        def _dispatch(name: str, args: dict[str, Any]) -> str:
            nonlocal program_text, repeated_reads
            if name == "domain" and self.method_id in DOMAIN_METHODS:
                self.workspace.calls += 1
                start = monotonic()
                try:
                    if ct_domain:
                        evidence = ct_offers.domain_query(proj["parameters"], offer_data, args)
                    elif hanabi_preview:
                        evidence = domain.hanabi_evidence(proj["parameters"], args)
                    else:
                        evidence = domain.query(adapter.name, proj["parameters"], args)
                    result = {"ok": True, "evidence": evidence}
                except ValueError as exc:
                    result = {"ok": False, "error": str(exc)}
                domain_entries.append(dict(args=args, **result, elapsed_s=monotonic() - start,
                                           result_delivered=False))
                return json.dumps(result, allow_nan=False, separators=(",", ":"))
            if self.workspace.unified_mode:
                previous = unified.repeated_read(
                    args, self.workspace.audit[audit_start:],
                    default_preview=self.workspace.default_preview(final_tool=self.workspace.calls + 1 >= self._call_limit),
                )
                if previous is not None:
                    repeated_reads += 1
                    self.workspace.calls += 1
                    return f"Same input as Bash call {previous} above. Select specific fields if needed."
            if self.policy_enabled and name == "policy":
                return _policy_call(args)
            submit = self.direct and isinstance(args, dict) and args.get("submit") is True
            if self.direct and isinstance(args, dict) and type(args.get("submit")) is bool:
                args = {k: v for k, v in args.items() if k != "submit"}
            out, entry = self._dispatch_shell(name, args, phase="bash")
            rem = self._call_limit - self.workspace.calls
            if rem <= 2:
                out += f"\n{rem} Bash calls left this turn."
            if output_target:
                out += f"\nSoft output target: {max(0, output_target - output_used)} tokens left this decision."
            if submit and entry is not None:
                if single_call:
                    program_text, error = _program_action(entry, adapter, state, seat_name)
                else:
                    error = "submit requires one Bash call"
                entry["submission"] = "accepted" if program_text else "rejected"
                if error:
                    out += f"\nNot submitted ({error[:160]}). Correct the result or return a legal action."
            return out

        prior_files = set(map(guest_path, self.workspace.files))
        proposed = None
        chat = _carry_reasoning(self.call_model)

        def observed_chat(model, system, messages, **kwargs):
            nonlocal proposed, single_call, output_used
            # run_private_chat_turn's reasoning_effort parameter is for subcalls.
            # Main requests, including forced closing, receive it via call_kwargs.
            if self.prepare_once and kwargs.get("tools"):
                system += (
                    "\nPrivate preparation only. You have one optional batch of Bash calls before the "
                    "final decision. Calculate a compact comparison of plausible actions using current c "
                    "if useful. Avoid file exploration. For recurring checks save and run check.py. "
                    "Do not choose an action yet. If no calculation is useful, reply SKIP."
                )
                kwargs["reasoning_effort"] = "none"
            elif self.think_once and efforts:
                kwargs["reasoning_effort"] = "none"
            elif self.prepare_once:
                # The final call sees the original rules and tool receipts only.
                system = original_system
            efforts.append(kwargs["reasoning_effort"])
            invoke = self.call_model if kwargs["reasoning_effort"] == "none" else chat
            response = invoke(model, system, messages, **kwargs)
            if output_target:
                output_used += _extract_tokens(response)[1]
            single_call = len(response.get("tool_calls") or []) == 1 and response.get("finish_reason") != "length"
            # Only an explicit, parseable action preceding the first tool call is comparable.
            if (not self.prepare_once and response.get("tool_calls") and not domain_entries
                    and len(self.workspace.audit) == audit_start):
                text = response.get("text") or ""
                if text.strip():
                    candidate, _, _ = adapter.parse_action(copy(state), seat_name, text)
                    if candidate is not None:
                        proposed = {"name": candidate.name, "payload": visible_move(adapter, candidate.payload)}
            return response

        # A caller can supply the model's explicit plan for this decision.
        # Never infer intent from free text, a miss, or an alternative action.
        maintenance = {}
        review = None
        if maintenance_plan is not None:
            maintenance = dict(plan=maintenance_plan, mode=maintenance_review)
            ws = self.workspace
            if (maintenance_plan in ("edit", "disable") and maintenance_review != "off"
                    and unified.check_ready(ws.files, ws.audit)):
                original = ws.files[unified.AUTO]

                def review(text):
                    if (ws.files.get(unified.AUTO) != original
                            or not unified.check_ready(ws.files, ws.audit)):
                        return None
                    candidate, _, _ = adapter.parse_action(copy(state), seat_name, text)
                    if candidate is None:
                        return None
                    maintenance["draft"] = text
                    if maintenance_review == "neutral":
                        return ("Your action is still a draft. Take one last look. "
                                "You may use Bash or submit your final native action now.")
                    return (f"You planned to {maintenance_plan} auto.py before submitting. "
                            "It is still unchanged and enabled. You may use Bash now, defer, "
                            "or drop the plan. Submit your final native action when ready.")

        if evidence and evidence.maintenance_due and review is None:
            review = evidence.review_maintenance
        original_system = system
        if self.policy_enabled:
            tools.append(TRIAL_POLICY_TOOL if self.with_trials else POLICY_TOOL)
        outcome = run_private_chat_turn(
            call_model=observed_chat,
            model=self.model,
            system=ws_system,
            messages=list(base_messages),
            tools=tools,
            allowed_tool_names=frozenset(t["name"] for t in tools),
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
            call_kwargs={"tag": f"{tag_prefix}/t{turn_idx}_bash", "reasoning_effort": self.reasoning_effort},
            submitted_text=(lambda: program_text) if self.direct or self.policy_enabled else None,
            before_turn=_scheduled if self.policy_enabled or self.workspace.unified_mode else None,
            on_tool_feedback=_delivered,
            prepare_once=self.prepare_once,
            closing_filter=unified.compact_closing if self.workspace.compact_receipts else None,
            review_draft=review,
        )
        if maintenance:
            maintenance["shown"] = any(r["stage"] == "draft_review" for r in outcome.call_records)
            if not maintenance["shown"]:
                maintenance.pop("draft", None)
        turn_audit = list(self.workspace.audit[audit_start:])
        for idx, entry in enumerate(turn_audit, audit_start):
            entry["result_delivered"] = idx in delivered
        if self.workspace.v2:
            forecast = feedback.commit(turn_audit, self.workspace.files)
            if self.workspace.parallel_rules:
                trial = parallel.commit(turn_audit, self.workspace.files, forecast)
        summary = summarize_bash_audit(turn_audit, prior_written_files=prior_files)
        if self.workspace.unified_mode:
            summary.update(
                scheduled_checks=summary.get("scheduled_checks", 0),
                repeated_reads_skipped=repeated_reads,
                previews_clipped=sum(bool(a.get("preview_clipped")) for a in turn_audit),
            )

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
        for record, effort in zip(meter.call_records, efforts, strict=True):
            record["requested_effort"] = effort
        repair_messages = list(base_messages)
        if (self.direct or self.prepare_once or self.workspace.unified_mode or self.domain_only) and outcome.tool_events:
            events = outcome.tool_events
            if self.workspace.compact_receipts:
                events = unified.compact_closing(events)
            repair_messages = _text_closing_history(base_messages, events, "Use the results above.")
        repair_effort = "none" if self.think_once and outcome.tool_events else self.reasoning_effort

        action, final_text, err, cat, repaired, used_fb = parse_with_uniform_repair(
            adapter=adapter,
            state=state,
            seat_name=seat_name,
            system=system,
            messages=repair_messages,
            initial_text=str(outcome.response.get("text") or ""),
            call_model=self.call_model,
            model=self.model,
            reasoning_effort=repair_effort,
            meter=meter,
            tag_prefix=f"{tag_prefix}/t{turn_idx}",
            forecast=self.forecast if program_text is None else None,
        )
        decision_review = {}
        if self.review_options:
            table = None
            if self.workspace.compare_actions:
                table = branches.delivered_table(turn_audit, self.workspace.files)
            reviewer = evidence.review if evidence else review_once
            action, final_text, decision_review = reviewer(
                options=self.review_options, adapter=adapter, state=state, seat=seat_name,
                system=system, messages=repair_messages, action=action, text=final_text, used_fallback=used_fb,
                call_model=self.call_model, model=self.model, effort=self.reasoning_effort, meter=meter,
                tag=f"{tag_prefix}/t{turn_idx}/review", table=table, due=adaptation_stats.get("review_due", False))
        submitted = {"name": action.name, "payload": visible_move(adapter, action.payload)} if action else None
        if self.workspace.compare_actions:
            selection = branches.commit(turn_audit, self.workspace.files, None if used_fb else submitted)
        comparable = (proposed is not None and submitted is not None and not repaired and not used_fb
                      and (summary["tool_status"] == "output_delivered"
                           or any(e["ok"] and e["result_delivered"] for e in domain_entries)))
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
                **({"initial_workspace_sha256": self.workspace.initial_workspace_sha256}
                   if self.workspace.initial_workspace_sha256 else {}),
                **({"deliberation": evidence.audit()} if evidence else {}),
                **({"decision_review": decision_review} if decision_review else {}),
                **({"adaptation": adaptation_stats} if adaptation_stats else {}),
                **({"hanabi_evidence": hanabi_preview} if hanabi_preview else {}),
                **({"api_reference_sha256": self.workspace.reference_sha256}
                   if self.workspace.api_reference else {}),
                **({"maintenance": maintenance} if maintenance else {}),
                **({"forecast": forecast, "forecast_feedback": feedback_stats,
                    "feedback_shown": bool(feedback_stats and self.workspace.show_feedback)}
                   if self.workspace.v2 else {}),
                **({"review_due": self.workspace.review_due} if self.workspace.compare_forecasts else {}),
                **({"trial_forecast": trial, "paired_feedback": paired_stats}
                   if self.workspace.parallel_rules else {}),
                **({"action_comparison": selection, "comparison_feedback": branch_feedback}
                   if self.workspace.compare_actions else {}),
                **({"ct_offer_evidence": offer_preview} if offer_preview is not None else {}),
                **({"domain_audit": domain_entries} if self.method_id in DOMAIN_METHODS else {}),
                **(self.forecast.audit(meter.model_calls) if self.forecast else {}),
                "program_submitted": program_text is not None,
                **({"policy_rejections": policy_rejections} if self.policy_enabled else {}),
                "soft_output_target": output_target,
                "bash_audit": turn_audit,
                **({"bash_rejections": list(self.workspace.rejections)} if self.workspace.rejections else {}),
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
