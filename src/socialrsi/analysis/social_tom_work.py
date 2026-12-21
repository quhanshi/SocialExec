"""Read-only audit of focal decisions. Never execute commands or load guest modules."""
from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import posixpath
import re
import shlex
from statistics import fmean

from socialrsi.agents.social_tom.workspace_c import (
    _HEREDOC, _classify, _inline_heredoc, _script_path, summarize_bash_audit,
)
from socialrsi.analysis.loader import BatchValidationError
from socialrsi.analysis.program_submissions import VISIBLE as SUBMISSION_INPUTS, submission_evidence
from socialrsi.analysis.social_tom_summary import _summarize_snapshot


TASK_DOC = "/work/task.md"
LIBRARY_DOCS = {f"/work/lib/{name}.md" for name in ("README", "guide", "game", "pool")}
DOCS = LIBRARY_DOCS | {TASK_DOC}
INPUTS = {"context.json", "history.json", "events.jsonl", "transcript.txt", "task.md", "trials.json"}
VISIBLE = SUBMISSION_INPUTS | {"w.c", "w.moves", "w.new_moves", "w.trials"}
NOTE_FILES = {"note.txt", ".notes.json"}
READERS = {"cat", "head", "tail", "less", "more", "sed", "grep", "rg", "wc"}
POOL = {"w.pool.allocations", "w.pool.marginals"}
HELPERS = POOL | {"w.decision.evaluate", "w.decision.regret"} | {
    "w." + name for name in (
        "entered", "matching_entries", "expect_entry", "pending", "drop_entry", "overlap",
        "mark", "evidence", "unreviewed", "confirmed", "replay", "bounded_search", "sensitivity",
        "compare", "distinguish", "coverage",
    )
}


@dataclass
class _CommandEvidence:
    docs: set[str] = field(default_factory=set)
    mixed: bool = False
    signals: set[str] = field(default_factory=set)
    reads: set[str] = field(default_factory=set)
    fragments: set[str] = field(default_factory=set)
    scripts: set[str] = field(default_factory=set)
    extra_runs: set[str] = field(default_factory=set)


def _shell_parts(command):
    lexer = shlex.shlex(_HEREDOC.sub(_inline_heredoc, command.strip()),
                        posix=True, punctuation_chars=";&|<>\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        return
    cwd, args = "/work", []
    for token in [*tokens, ";"]:
        if token.strip(";&|\n"):
            args.append(token)
            continue
        if len(args) == 2 and args[0] == "cd":
            cwd = posixpath.normpath(posixpath.join(cwd, args[1]))
        elif args:
            yield cwd, posixpath.basename(args[0]), args[1:]
        args = []


def _read_path(node, cwd):
    """Recognize literal paths, excluding write-only opens and mentions of filenames."""
    match node:
        case ast.Call(func=ast.Name(id="open"), args=[ast.Constant(value=str(path)), *extra]):
            mode = next((kw.value for kw in node.keywords if kw.arg == "mode"),
                        extra[0] if extra else ast.Constant(value="r"))
            if isinstance(mode, ast.Constant) and mode.value in ("r", "rt", "rb"):
                return posixpath.normpath(posixpath.join(cwd, path))
        case ast.Call(func=ast.Attribute(
            attr="read_text" | "read_bytes" | "open",
            value=ast.Call(func=ast.Name(id="Path"), args=[ast.Constant(value=str(path))]),
        )):
            if node.func.attr != "open" or not (node.args or node.keywords):
                return posixpath.normpath(posixpath.join(cwd, path))
    return None


def _visible_use(nodes, sources, helpers, signals):
    """Trace simple assignments to visible data. Classify only operations on those values."""
    if not sources:
        return
    signals.add("visible_input")
    names = set()
    display, printed, compared = True, False, False
    for node in sorted(nodes, key=lambda n: (getattr(n, "lineno", 0), getattr(n, "col_offset", 0))):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if _uses_visible(node.value, sources, names):
                names.add(name)
            else:
                names.discard(name)
        elif isinstance(node, ast.For):
            targets = {n.id for n in ast.walk(node.target) if isinstance(n, ast.Name)}
            if _uses_visible(node.iter, sources, names):
                names.update(targets)
            else:
                names.difference_update(targets)
        if isinstance(node, ast.Call):
            func = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if func == "print" and _uses_visible(node, sources, names):
                printed = True
            transform = node in helpers or func in {"sum", "min", "max", "all", "any", "sorted", "Counter"}
            if func not in {"print", "dumps", "load", "loads", "open", "read", "read_text", "read_bytes",
                            "Path", "get", "keys", "items", "values", "len", "list", "str", "repr", "enumerate"}:
                display = False
        elif isinstance(node, ast.Compare):
            display = False
            compared |= _uses_visible(node, sources, names)
            continue
        elif isinstance(node, (ast.BinOp, ast.AugAssign)):
            display = False
            transform = isinstance(node.op, (ast.Sub, ast.Div, ast.FloorDiv))
        else:
            continue
        if transform and _uses_visible(node, sources, names):
            signals.add("visible_transform")
            return
    if compared:
        signals.add("visible_comparison")
    elif display and printed:
        signals.add("visible_display")


def _uses_visible(node, sources, names):
    return any(n in sources or isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id in names
               for n in ast.walk(node))


def _trial_use(tree, nodes, sources, signals):
    """Follow imports of the paired sequence, not the current c or the flat moves log.

    Track only simple bindings and directly called functions. A comparison between
    the two fields needs dependencies on both sides of an actual comparison.
    """
    active = set(nodes)
    functions = {s.name: s for s in tree.body if isinstance(s, ast.FunctionDef)}
    fields = {"record", "before", "replies"}

    def bind(target, value, env):
        if isinstance(target, ast.Name):
            env[target.id] = value
        elif isinstance(target, (ast.Tuple, ast.List)):
            for i, name in enumerate(target.elts):
                part = value
                if value == {"record"} and len(target.elts) == 2:
                    part = {"before" if i == 0 else "replies"}
                elif value == {"trials"}:
                    signals.add("trials_read")
                    part = {"record"}
                bind(name, part, env)

    def iterate(target, expr, env):
        if (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id == "enumerate"
                and expr.args and isinstance(target, (ast.List, ast.Tuple)) and len(target.elts) == 2):
            target, expr = target.elts[1], expr.args[0]
        value = visit(expr, env)
        if "trials" in value:
            signals.add("trials_read")
            value = {"record"}
        bind(target, value, env)

    def visit(node, env):
        if node not in active:
            return set()
        if isinstance(node, ast.Name) and node.id in env:
            return env[node.id]
        if node in sources:
            signals.add("trials_reference")
            return {"trials"}
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            return set()
        if isinstance(node, ast.Assign):
            value = visit(node.value, env)
            for target in node.targets:
                bind(target, value, env)
            return set()
        if isinstance(node, ast.Subscript):
            value = visit(node.value, env)
            visit(node.slice, env)
            if "trials" in value:
                signals.add("trials_read")
                return {"trials"} if isinstance(node.slice, ast.Slice) else {"record"}
            if value == {"record"} and isinstance(node.slice, ast.Constant) and node.slice.value in (0, 1):
                return {"before" if node.slice.value == 0 else "replies"}
            return value
        if isinstance(node, ast.For):
            local = env.copy()
            iterate(node.target, node.iter, local)
            return set().union(*(visit(s, local) for s in node.body))
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            local = env.copy()
            deps = set()
            for generator in node.generators:
                iterate(generator.target, generator.iter, local)
                for test in generator.ifs:
                    condition = visit(test, local)
                    if condition & fields:
                        signals.add("trials_use")
                    deps.update(condition)
            values = (node.key, node.value) if isinstance(node, ast.DictComp) else (node.elt,)
            return deps.union(*(visit(x, local) for x in values))
        if isinstance(node, ast.Call):
            func = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            args = [visit(arg, env) for arg in node.args]
            deps = visit(node.func, env).union(*args, *(visit(kw.value, env) for kw in node.keywords))
            if isinstance(node.func, ast.Name) and func in functions:
                fn = functions.pop(func)
                local = env.copy()
                for i, param in enumerate(fn.args.args):
                    local[param.arg] = args[i] if i < len(args) else set()
                returns = set()
                for statement in fn.body:
                    value = visit(statement, local)
                    if isinstance(statement, ast.Return):
                        returns.update(value)
                        break
                return returns
            if func == "print" and deps:
                signals.add("trials_display")
            if func == "len" and deps == {"trials"}:
                return {"size"}
            if func in {"sum", "max", "min", "any", "all", "Counter", "sorted"}:
                if deps & fields or "trials" in deps:
                    signals.update(("trials_read", "trials_use"))
            elif func not in {"len", "get", "items", "values", "keys", "reversed", "list", "tuple",
                              "str", "repr", "dumps", "int", "float", "bool", "enumerate"}:
                return set()
            return deps
        if isinstance(node, ast.Compare):
            operands = [visit(operand, env) for operand in (node.left, *node.comparators)]
            deps = set().union(*operands)
            if deps & fields:
                signals.update(("trials_use", "trials_comparison"))
            if any(("before" in a and "replies" in b) or ("replies" in a and "before" in b)
                   for a, b in zip(operands, operands[1:])):
                signals.add("trials_pair_comparison")
            return deps
        if isinstance(node, (ast.If, ast.IfExp, ast.While)):
            test = visit(node.test, env)
            if test & fields:
                signals.add("trials_use")
            yes = node.body if isinstance(node.body, list) else [node.body]
            no = node.orelse if isinstance(node.orelse, list) else [node.orelse]
            for block in (yes, no):
                local = env.copy()
                for statement in block:
                    test = test.union(visit(statement, local))
            return test
        deps = set().union(*(visit(child, env) for child in ast.iter_child_nodes(node)))
        if (isinstance(node, (ast.BinOp, ast.AugAssign)) and deps & fields
                and (isinstance(node.op, (ast.Sub, ast.Div, ast.FloorDiv, ast.Mult))
                     or isinstance(node, ast.AugAssign) and isinstance(node.op, ast.Add))):
            signals.add("trials_use")
        return deps

    env = {}
    for stmt in tree.body:
        visit(stmt, env)


def _script_loads(tree, cwd, evidence):
    """Track literal Python subprocesses and exec of an explicitly sliced local source."""
    bindings = {}

    def read_source(expr):
        match expr:
            case ast.Name(id=name):
                return bindings.get(name)
            case ast.Call(func=ast.Attribute(attr="read", value=opened)):
                if path := _read_path(opened, cwd):
                    return _script_path(path, cwd), False
            case ast.Subscript(value=base):
                if isinstance(base, ast.Call) and isinstance(base.func, ast.Attribute) and base.func.attr == "split":
                    base = base.func.value
                if source := read_source(base):
                    return source[0], True
        return None

    for stmt in tree.body:
        if not isinstance(stmt, (ast.Expr, ast.Assign)):
            bindings.clear()
            continue
        match stmt.value:
            case ast.Call(func=ast.Name(id="exec"), args=[expr, *_]):
                if source := read_source(expr):
                    path, partial = source
                    (evidence.fragments if partial else evidence.extra_runs).add(path)
            case ast.Call(func=ast.Attribute(value=ast.Name(id="subprocess"), attr="check_output" | "check_call"),
                          args=[ast.List(elts=[ast.Constant(value="python" | "python3"),
                                               ast.Constant(value=str(path)), *_])], keywords=kwargs):
                work = next((kw.value for kw in kwargs if kw.arg == "cwd"), ast.Constant(value=cwd))
                if isinstance(work, ast.Constant) and isinstance(work.value, str):
                    evidence.extra_runs.add(_script_path(path, posixpath.join(cwd, work.value)))
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            bindings[stmt.targets[0].id] = read_source(stmt.value)


def _python_evidence(source, cwd, evidence):
    """Resolve literal imports and call sites. Branches and runtime bindings are unknown."""
    signals = evidence.signals
    try:
        tree = ast.parse(source)
        _script_loads(tree, cwd, evidence)
    except (SyntaxError, ValueError, RecursionError):
        signals.add("unparsed_python")
        return
    aliases, sources, helpers, trial_sources = {}, set(), set(), set()
    # A reassigned imported name is no longer direct evidence of a workspace reference.
    rebound = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                if isinstance(target, ast.Name):
                    rebound.setdefault(target.id, (stmt.end_lineno, stmt.end_col_offset))
    # Walk top-level code and directly called local functions, not dormant definitions.
    functions = {s.name: s for s in tree.body if isinstance(s, ast.FunctionDef)}
    nodes = list(tree.body)
    for node in nodes:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(node, (ast.If, ast.IfExp)) and isinstance(node.test, ast.Constant):
            active = node.body if node.test.value else node.orelse
            nodes.extend(active if isinstance(active, list) else [active])
        else:
            nodes.extend(ast.iter_child_nodes(node))
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            prefix = (node.module or "") + "." if isinstance(node, ast.ImportFrom) else ""
            for name in node.names:
                full = prefix + name.name
                if full == "w" or full.startswith("w."):
                    signals.add("w_import")
                    if full.startswith("w.pool.") or full == "w.pool":
                        signals.add("pool_import")
                    if full.startswith("w.trials.") or full == "w.trials":
                        signals.add("trials_import")
                    if name.name == "*":
                        for helper in HELPERS | VISIBLE:
                            if helper.rpartition(".")[0] + "." == prefix:
                                aliases[helper.split(".")[-1]] = helper
                        continue
                    local = name.asname or name.name.split(".")[0]
                    aliases[local] = full if prefix or name.asname else local
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in aliases:
            signals.add("w_reference")
            if (aliases[node.id] in VISIBLE and
                    (node.id not in rebound or (node.lineno, node.col_offset) < rebound[node.id])):
                sources.add(node)
                if aliases[node.id] in {"w.trials", "w.trials.trials"}:
                    trial_sources.add(node)
        elif isinstance(node, ast.Attribute):
            base, suffix = node.value, "." + node.attr
            if isinstance(base, ast.Attribute):
                base, suffix = base.value, "." + base.attr + suffix
            if isinstance(base, ast.Name) and aliases.get(base.id, "") + suffix in VISIBLE:
                sources.add(node)
                if aliases[base.id] + suffix in {"w.trials", "w.trials.trials"} and base.id not in rebound:
                    trial_sources.add(node)
        elif isinstance(node, ast.Call):
            func, parts = node.func, []
            while isinstance(func, ast.Attribute):
                parts.append(func.attr)
                func = func.value
            if path := _read_path(node, cwd):
                evidence.reads.add(_script_path(path, cwd))
                if path in DOCS:
                    evidence.docs.add(path)
                if _script_path(path, cwd) in INPUTS:
                    sources.add(node)
            if not isinstance(func, ast.Name):
                continue
            if not parts and func.id in functions:
                nodes.extend(functions.pop(func.id).body)
            if func.id in aliases:
                target = ".".join([aliases[func.id], *reversed(parts)])
                if target in HELPERS:
                    signals.add("w_helper")
                    helpers.add(node)
                if target in POOL:
                    signals.add("pool_helper")
    _visible_use(nodes, sources, helpers, signals)
    if trial_sources:
        try:
            _trial_use(tree, nodes, trial_sources, signals)
        except RecursionError:
            signals.add("unparsed_python")


def _update_scripts(entry, files, digests):
    """Recover a heredoc or later full-file print only if it matches the recorded digest."""
    for name in entry.get("deleted") or []:
        files.pop(name, None)
        digests.pop(name, None)
    for name, digest in (entry.get("changed") or {}).items():
        old = files.get(name)
        files[name] = None
        if name.endswith(".py"):
            digests[name] = digest
            for doc in _HEREDOC.finditer(entry["command"]):
                body = doc["source"]
                for source in (body, (old or "") + body):
                    if hashlib.sha256(source.encode()).hexdigest() == digest:
                        files[name] = source
    if entry.get("stdout") and not entry.get("truncated") and any(files[p] is None for p in digests):
        digest = hashlib.sha256(entry["stdout"].encode()).hexdigest()
        for path, wanted in digests.items():
            if digest == wanted:
                files[path] = entry["stdout"]


def _command_evidence(command, files):
    result = _CommandEvidence()
    signals, script_dirs = result.signals, {}
    display = True
    for cwd, exe, args in _shell_parts(command):
        if exe in {"echo", "printf", "pwd"}:
            continue
        if exe in READERS | {"nl"}:
            if exe == "sed" and any(arg.startswith(("-i", "--in-place")) for arg in args):
                result.mixed = True
                continue
            if exe not in {"cat", "head", "tail", "nl", "less", "more"}:
                display = False
            # Ignore redirection targets and the first pattern in sed/grep, even if it resembles a path.
            skip_pattern = exe in {"sed", "grep", "rg"}
            for i, arg in enumerate(args):
                if arg.startswith("-") or i and ">" in args[i - 1]:
                    continue
                if skip_pattern:
                    skip_pattern = False
                    continue
                path = posixpath.normpath(posixpath.join(cwd, arg))
                name = _script_path(path, cwd)
                result.reads.add(name)
                if name in INPUTS:
                    signals.add("visible_input")
                    signals.add("visible_display")
                if path in DOCS:
                    result.docs.add(path)
                elif arg != "/dev/null" and ("/" in arg or "." in arg):
                    result.mixed = True
            continue
        result.mixed = True
        if exe in {"python", "python3"} and len(args) >= 2 and args[0] == "-c":
            _python_evidence(args[1], cwd, result)
        else:
            if exe in {"python", "python3"} and args:
                script_dirs[_script_path(args[0], cwd)] = cwd
            display = False
    _, result.scripts = _classify(command)
    for path in result.scripts & files.keys():
        if files[path] is not None:
            _python_evidence(files[path], script_dirs.get(path, "/work"), result)
        else:
            signals.add("unresolved_script")
    if "visible_input" in signals:
        if "visible_transform" in signals:
            signals.discard("visible_comparison")
        if not display or signals.intersection({"visible_transform", "visible_comparison"}) or result.scripts & files.keys():
            signals.discard("visible_display")
        if not signals.intersection({"visible_transform", "visible_comparison", "visible_display"}):
            signals.add("visible_other")
    if "trials.json" in result.reads:
        signals.add("trials_file")
    if "trials_use" in signals:
        signals.discard("trials_display")
    return result


TRIALS = (
    "trials_import_calls", "trials_file_calls", "trials_reference_calls", "trials_read_calls",
    "trials_use_calls", "trials_comparison_calls", "trials_pair_comparison_calls",
    "trials_display_calls", "trials_empty_calls", "trials_failed_calls",
)
CHECKS = ("scheduled_checks", "check_evidence_delivered", "check_pauses", "repeated_reads_skipped")
BEHAVIOR = (
    "bash_calls", "error_calls", "task_computation_calls", "script_execution_calls",
    "script_available_turns", "script_reuse_turns", "computation_or_script_turns",
    "doc_only_calls", "doc_mixed_calls", "repeat_doc_only_calls", "repeat_doc_mixed_calls",
    "doc_turns", "repeat_doc_turns", "task_doc_turns", "library_doc_turns",
    "repeat_library_doc_turns", "same_task_doc_turns", "changed_task_doc_turns", "unknown_task_doc_turns",
    "w_import_calls", "w_reference_calls", "w_helper_calls", "pool_import_calls", "pool_helper_calls",
    "note_write_calls", "note_available_turns", "work_reminder_turns",
    "unresolved_script_calls", "unparsed_python_calls", "program_rejections", "program_submissions",
    "literal_submissions", "expression_submissions", "script_submissions", "unknown_submissions",
    "literal_after_computation", "pool_call_on_submission",
    "fixed_actions", "computed_actions", "unresolved_actions",
    "script_read_turns", "script_read_only_turns", "script_fragment_turns", "script_code_use_turns", "note_read_turns",
    "verified_script_reuse_turns", "verified_script_read_turns", "script_output_delivered_turns",
    "visible_input_calls", "visible_transform_calls", "visible_comparison_calls", "visible_display_calls",
    "visible_other_calls", *TRIALS, *CHECKS,
)
POLICY = (
    "policy_install_attempts", "policy_install_accepted", "policy_install_rejections",
    "policy_replay_attempts", "policy_auto_accepted", "policy_auto_failures",
    "policy_reviews", "policy_reviews_delivered",
    "policy_abstentions", "policy_install_abstentions", "policy_replay_abstentions",
    "policy_auto_fixed", "policy_auto_computed", "policy_auto_unresolved",
    "policy_advice", "policy_install_advice", "policy_replay_advice",
    "policy_advice_delivered", "policy_install_advice_delivered", "policy_replay_advice_delivered",
    "policy_rejections", "policy_single_call_rejections", "policy_invalid_source_rejections",
    "policy_workspace_rejections", "policy_other_rejections",
    "policy_replay_unresolved_script_calls", *("policy_replay_" + name for name in TRIALS),
)
TOKENS = ("input_tokens", "output_tokens", "reasoning_tokens")
USAGE = ("model_calls", *TOKENS, "after_first_model_calls", *("after_first_" + key for key in TOKENS))


def _trial_counts(entry, command, counts, *, prefix=""):
    signals = {s for s in command.signals if s.startswith("trials_")}
    if not signals:
        return
    if (entry.get("exit_code") != 0 or entry.get("timed_out") or entry.get("warning")
            or entry.get("submission") == "rejected"):
        counts[prefix + "trials_failed_calls"] += 1
        return
    if entry.get("round") == 1 and "trials_reference" in signals:
        # The guest module pairs only earlier decisions. A loop on turn 1 has no rows.
        signals.add("trials_empty")
        signals.difference_update(("trials_use", "trials_comparison", "trials_pair_comparison"))
    if entry.get("submission") == "accepted":
        signals.discard("trials_display")
    for signal in signals:
        counts[prefix + signal + "_calls"] += 1


def _policy_counts(entries, counts, files, digests):
    """Replay occurs before any model call. Keep it outside the voluntary Bash denominator."""
    auto_origin = None
    for entry in entries:
        event = entry.get("policy_event")
        if event not in ("install", "replay"):
            continue
        counts[f"policy_{event}_attempts"] += 1
        if event == "replay":
            _update_scripts(entry, files, digests)
            if files.get("policy.py") is None:
                counts["policy_replay_unresolved_script_calls"] += 1
            else:
                command = _command_evidence(entry["command"], files)
                _trial_counts(entry, command, counts, prefix="policy_replay_")
        outcome = entry.get("submission")
        if outcome == "abstain":
            counts["policy_abstentions"] += 1
            counts[f"policy_{event}_abstentions"] += 1
            if entry.get("policy_advice") is True:
                for key in ("policy_advice", f"policy_{event}_advice"):
                    counts[key] += 1
                    counts[key + "_delivered"] += int(entry.get("result_delivered") is True)
        elif event == "install":
            counts["policy_install_accepted" if outcome == "accepted" else "policy_install_rejections"] += 1
        elif outcome == "review":
            counts["policy_reviews"] += 1
            counts["policy_reviews_delivered"] += int(entry.get("result_delivered") is True)
        elif outcome == "accepted":
            counts["policy_auto_accepted"] += 1
            _, auto_origin = submission_evidence([entry], files)
            counts["policy_auto_" + auto_origin] += 1
        else:
            counts["policy_auto_failures"] += 1
    return auto_origin


def audit_turns(turns):
    """Doc and helper evidence is per successful Bash entry. Repeat requires a prior turn."""
    files, digests, seen = {}, {}, set()
    last_task_digest = None
    for i, turn in enumerate(turns, 1):
        audit = turn.get("audit") or {}
        all_entries = audit.get("bash_audit") or []
        counts = Counter()
        for reason in audit.get("policy_rejections") or ():
            label = {"requires_single_call": "single_call", "invalid_source": "invalid_source",
                     "workspace_rejected": "workspace"}.get(reason, "other")
            counts["policy_rejections"] += 1
            counts[f"policy_{label}_rejections"] += 1
        auto_origin = _policy_counts(all_entries, counts, files, digests)
        counts["repeated_reads_skipped"] = (audit.get("bash_summary") or {}).get("repeated_reads_skipped", 0)
        entries = []
        for entry in all_entries:
            if entry.get("scheduled_check"):
                _update_scripts(entry, files, digests)
                counts["scheduled_checks"] += 1
                counts["check_pauses"] += int(not entry.get("armed_sha256"))
                if entry.get("armed_sha256") and entry.get("result_delivered") and (entry.get("stdout") or "").strip():
                    counts["check_evidence_delivered"] += 1
            elif entry.get("policy_event") != "replay":
                entries.append(entry)
        prior = set(files) if not auto_origin else set()
        evidence = summarize_bash_audit(entries, prior_written_files=prior)
        counts.update({k: evidence[k] for k in BEHAVIOR if k in evidence})
        counts["script_available_turns"] = int(any(p.endswith((".py", ".sh")) for p in prior))
        counts["note_available_turns"] = int(bool(NOTE_FILES & prior))
        counts["work_reminder_turns"] = int("Your private work from earlier decisions" in
                                            (audit.get("workspace_hint") or ""))
        counts["script_reuse_turns"] = int(evidence["cross_turn_script_reuse"])
        classes = evidence["classifications"]
        compute = {"task_computation", "script_execution"}
        counts["computation_or_script_turns"] = int(bool(compute.intersection(classes)))
        docs, scripts_read, verified, fragments_read, extra_runs = set(), set(), set(), set(), set()
        for entry, category in zip(entries, classes, strict=True):
            prior.difference_update(entry.get("deleted") or [], entry.get("changed") or {})
            _update_scripts(entry, files, digests)
            counts["note_write_calls"] += int(bool(NOTE_FILES.intersection(entry.get("changed") or {})))
            if entry.get("submission") == "rejected":
                counts["program_rejections"] += 1
            command = _command_evidence(entry.get("command") or "", files)
            _trial_counts(entry, command, counts)
            if category == "error_only":
                continue
            paths, signals = command.docs, command.signals
            if not entry.get("warning"):
                read_now = {p for p in command.reads & prior if p.endswith((".py", ".sh"))}
                scripts_read.update(read_now)
                if any(files[p] and files[p] in (entry.get("stdout") or "") for p in read_now):
                    counts["verified_script_read_turns"] = 1
                fragments_read.update(command.fragments & read_now)
                extra_runs.update(p for p in command.extra_runs & prior if p.endswith(".py"))
                if NOTE_FILES & command.reads & prior:
                    counts["note_read_turns"] = 1
                verified.update(p for p in command.scripts & prior if files[p] is not None)
                if (command.scripts & prior and entry.get("result_delivered") and (entry.get("stdout") or "").strip()
                        and re.fullmatch(r"(?:cd /(?:tmp|work) && )?python3? [\w./-]+\.py", entry["command"].strip())):
                    counts["script_output_delivered_turns"] = 1
            if paths:
                key = "doc_mixed_calls" if command.mixed else "doc_only_calls"
                counts[key] += 1
                counts["repeat_" + key] += int(bool(paths & seen))
                docs.update(paths)
            for signal in signals:
                if not signal.startswith("trials_"):
                    counts[signal + "_calls"] += 1
            if entry.get("submission") == "accepted" and "pool_helper" in signals:
                counts["pool_call_on_submission"] += 1
        counts["script_read_turns"] = int(bool(scripts_read))
        counts["script_fragment_turns"] = int(bool(fragments_read))
        counts["script_code_use_turns"] = int(bool(fragments_read or extra_runs or evidence["cross_turn_script_reuse"]))
        counts["script_read_only_turns"] = int(bool(scripts_read) and not counts["script_code_use_turns"])
        counts["verified_script_reuse_turns"] = int(bool(verified))
        repeated = docs & seen
        counts.update(doc_turns=int(bool(docs)), repeat_doc_turns=int(bool(repeated)),
                      task_doc_turns=int(TASK_DOC in docs), library_doc_turns=int(bool(docs & LIBRARY_DOCS)),
                      repeat_library_doc_turns=int(bool(repeated & LIBRARY_DOCS)))
        if TASK_DOC in docs:
            # Task inputs are fixed within one decision and can change between decisions.
            digest = (entries[0].get("input_sha256") or {}).get("task.md")
            if TASK_DOC in repeated:
                if not digest or not last_task_digest:
                    counts["unknown_task_doc_turns"] = 1
                elif digest == last_task_digest:
                    counts["same_task_doc_turns"] = 1
                else:
                    counts["changed_task_doc_turns"] = 1
            last_task_digest = digest
        kind, origin = submission_evidence(entries, files)
        if not kind and audit.get("program_submitted") and not auto_origin:
            kind, origin = "unknown", "unresolved"
        if kind:
            counts["program_submissions"] += 1
            counts[kind + "_submissions"] += 1
            counts[origin + "_actions"] += 1
            counts["literal_after_computation"] = int(kind == "literal" and bool(compute.intersection(classes[:-1])))
        calls = turn.get("call_records") or []
        for prefix, records in (("", calls), ("after_first_", calls[1:])):
            counts[prefix + "model_calls"] = len(records)
            for key in TOKENS:
                counts[prefix + key] = sum(c.get(key) or 0 for c in records)
        yield {
            "turn_idx": turn.get("turn_idx", i), "smoke_probe": bool(audit.get("smoke_probe")),
            "docs": " ".join(sorted(docs)), "repeat_docs": " ".join(sorted(repeated)),
            "action_origin": origin, "policy_auto_action_origin": auto_origin,
            "submission_kind": kind, "prior_computation": bool(compute.intersection(classes[:-1])) if kind else None,
            "scripts_rerun": " ".join(evidence["scripts_rerun"]),
            "scripts_read": " ".join(sorted(scripts_read)), "scripts_verified": " ".join(sorted(verified)),
            "script_fragments": " ".join(sorted(fragments_read)),
            "extra_script_runs": " ".join(sorted(extra_runs.difference(evidence["scripts_rerun"]))),
            **{key: counts[key] for key in (*BEHAVIOR, *POLICY, *USAGE)},
        }
        seen.update(docs)


def audit_run(run: Path):
    """Validate scores first and require all manifest arms for a complete pair."""
    summary, completed = _summarize_snapshot(run, strict=True)
    base = {"run": run.as_posix(), "benchmark": summary["benchmark"], "run_mode": summary["run_mode"]}
    incomplete = {p["pair_key"] for p in summary["incomplete_pair_units"]}
    turns, scores, arms = [], [], []
    for ep in completed:
        header = {**base, **{k: ep[k] for k in ("arm", "arm_alias", "record_key", "pair_key", "cluster_key")},
                  "complete_pair": ep["pair_key"] not in incomplete, "parse_failed": ep["parse_failed"]}
        scores.append({**header, "score": None if ep["parse_failed"] else ep["primary_score"]})
        trace = json.loads((run / ep["trace"]).read_text(encoding="utf-8"))
        decisions = list(audit_turns(trace["turns"]))
        for key in ("model_calls", *TOKENS):
            total = sum(d[key] for d in decisions)
            if ep.get("focal_" + key, total) != total:
                raise BatchValidationError(f"Focal {key} mismatch in {ep['record_key']}")
        turns.extend({**header, **d} for d in decisions)
    for arm, data in summary["arms"].items():
        group = [row for row in turns if row["arm"] == arm]
        nonprobe = [row for row in group if not row["smoke_probe"]]
        voluntary = [row for row in nonprobe if not row["policy_auto_accepted"]]
        values = [row["score"] for row in scores if row["arm"] == arm and row["complete_pair"]]
        arms.append({
            **base, "arm": arm, "arm_alias": data["arm_alias"], "completed": data["completed"],
            "parse_failures": data["parse_failures"], "planned_pairs": summary["expected_paired_units"],
            "complete_pairs": len(values), "paired_score_mean": fmean(values) if values else None,
            "turns": len(group), "voluntary_turns": len(voluntary),
            **{key: sum(d[key] for d in voluntary) for key in BEHAVIOR},
            **{key: sum(d[key] for d in nonprobe) for key in POLICY},
            **{key: sum(d[key] for d in group) for key in USAGE},
        })
    return {"arms": arms, "turns": turns, "scores": scores}
