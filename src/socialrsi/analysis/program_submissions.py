"""Static evidence about an accepted command. Never execute model-generated code."""
from __future__ import annotations

import ast
from collections import Counter
import json
import re
import shlex

from socialrsi.agents.social_tom.workspace_c import _HEREDOC, _inline_heredoc, _script_path


_UNKNOWN = object()
_COMPUTED = object()
_INPUT = object()
VISIBLE = {"w.context", "w.history", "w.events", "w.actions", "w.messages",
           "w.game.c", "w.game.moves", "w.game.new_moves",
           "w.trials.c", "w.trials.moves", "w.trials.trials"}


def _value(node, bindings):
    """Keep references to small literals or evidence markers. Never evaluate operators or call guest functions."""
    match node:
        case ast.Name(id=name):
            return bindings.get(name, _UNKNOWN)
        case ast.Call(func=ast.Attribute(value=ast.Name(id="json"), attr="dumps"), args=[arg]):
            return _value(arg, bindings)
        case ast.Constant(value=value):
            return value
        case ast.Dict(keys=keys, values=values) if all(
            isinstance(k, ast.Constant) and isinstance(k.value, str) for k in keys
        ):
            if len({k.value for k in keys}) == len(keys):
                return {k.value: _value(v, bindings) for k, v in zip(keys, values)}
        case ast.List(elts=elts) | ast.Tuple(elts=elts):
            return [_value(x, bindings) for x in elts]
        case ast.Call(func=ast.Name(id="max" | "min" | "sum" | "sorted")):
            return _COMPUTED
        case ast.Call(func=ast.Name(id="list" | "tuple" | "int"), args=[arg]):
            if _value(arg, bindings) is _COMPUTED:
                return _COMPUTED
        case ast.Call(func=ast.Attribute(value=obj, attr="get")):
            if _value(obj, bindings) is _INPUT:
                return _INPUT
        case ast.Subscript(value=seq, slice=index):
            source = _value(seq, bindings)
            if source is _COMPUTED or _value(index, bindings) is _COMPUTED:
                return _COMPUTED
            if source is _INPUT:
                return _INPUT
        case ast.BinOp(left=left, op=op, right=right):
            operands = [_value(left, bindings), _value(right, bindings)]
            if _COMPUTED in operands or (_INPUT in operands and isinstance(op, (ast.Sub, ast.Mod, ast.BitXor))):
                return _COMPUTED
        case ast.IfExp(test=ast.Compare() as test, body=yes, orelse=no):
            inputs = (bindings.get(n.id) for n in ast.walk(test) if isinstance(n, ast.Name))
            if any(value in (_INPUT, _COMPUTED) for value in inputs) and ast.dump(yes) != ast.dump(no):
                return _COMPUTED
    return _UNKNOWN


def _ranked_candidates(loop):
    """Recognize a candidate saved inside a ranking comparison in a for loop."""
    targets = {n.id: _COMPUTED for n in ast.walk(loop.target) if isinstance(n, ast.Name)}
    writes = Counter(n.id for n in ast.walk(loop) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
    for stmt in loop.body:
        if not isinstance(stmt, ast.If) or not any(isinstance(n, ast.Name) for n in ast.walk(stmt.test)):
            continue
        if not any(isinstance(n, (ast.Gt, ast.GtE, ast.Lt, ast.LtE)) for n in ast.walk(stmt.test)):
            continue
        for save in stmt.body:
            if not isinstance(save, ast.Assign) or not any(
                isinstance(n, ast.Name) and n.id in targets for n in ast.walk(save.value)
            ):
                continue
            for name in save.targets:
                if isinstance(name, ast.Name) and writes[name.id] == 1:
                    yield name.id, _value(save.value, targets)


def _bindings(statements, bindings=None):
    bindings = dict(bindings or {})
    for stmt in statements:
        match stmt:
            case ast.Assert(test=test) if not any(isinstance(n, (ast.Call, ast.NamedExpr)) for n in ast.walk(test)):
                continue
            case ast.Import() | ast.ImportFrom():
                for alias in stmt.names:
                    local = alias.asname or alias.name.split(".")[0]
                    bindings.pop(local, None)
                    if isinstance(stmt, ast.ImportFrom) and f"{stmt.module}.{alias.name}" in VISIBLE:
                        bindings[local] = _INPUT
            case ast.Assign(targets=[ast.Name(id=name)], value=value):
                bindings[name] = _value(value, bindings)
            case ast.Assign(targets=[ast.Tuple(elts=elts)], value=value):
                result = _value(value, bindings)
                bindings.clear()
                if isinstance(result, list) and len(result) == len(elts):
                    bindings.update((t.id, v) for t, v in zip(elts, result) if isinstance(t, ast.Name))
            case ast.For():
                bindings.clear()
                bindings.update(_ranked_candidates(stmt))
            case _:
                # A mutation or conditional can invalidate earlier bindings.
                bindings.clear()
    return bindings


def _match(value, output):
    """Match against the recorded JSON structure, bounding traversal by its size."""
    if value is _INPUT:
        return _UNKNOWN
    if value is _UNKNOWN or value is _COMPUTED:
        return value
    if type(value) is not type(output):
        return False
    if isinstance(value, dict) and value.keys() == output.keys():
        results = [_match(v, output[k]) for k, v in value.items()]
    elif isinstance(value, list) and len(value) == len(output):
        results = [_match(v, o) for v, o in zip(value, output)]
    elif isinstance(value, (list, dict)):
        return False
    else:
        return value == output
    return next((r for r in (False, _UNKNOWN, _COMPUTED) if r in results), True)


def _python_result(source, stdout):
    *statements, last = ast.parse(source).body
    if not (isinstance(last, ast.Expr) and isinstance(last.value, ast.Call)
            and isinstance(last.value.func, ast.Name) and last.value.func.id == "print"
            and len(last.value.args) == 1 and not last.value.keywords):
        return "unknown", "unresolved"
    arg = last.value.args[0]
    initial = {}
    if (isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute)
            and isinstance(arg.func.value, ast.Name) and arg.func.value.id == "json"
            and arg.func.attr == "dumps" and len(arg.args) == 1):
        arg = arg.args[0]
    if isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name) and arg.func.id == "choose":
        # Accepted output rules out a simple early return of None. Multiple action paths remain unknown.
        functions = [s for s in statements if isinstance(s, ast.FunctionDef) and s.name == "choose"]
        if (len(functions) == 1 and isinstance(functions[0].body[-1], ast.Return)
                and len(arg.args) == len(functions[0].args.args) == 1 and not functions[0].decorator_list):
            *body, last_return = functions[0].body
            body = [stmt for stmt in body if not (
                isinstance(stmt, ast.If) and not stmt.orelse and len(stmt.body) == 1
                and isinstance(stmt.body[0], ast.Return) and isinstance(stmt.body[0].value, ast.Constant)
                and stmt.body[0].value.value is None
                and not any(isinstance(n, (ast.Call, ast.NamedExpr)) for n in ast.walk(stmt.test))
            )]
            if not any(isinstance(n, ast.Return) for stmt in body for n in ast.walk(stmt)):
                # S4 exposes moves and trials as globals, while choose takes only the current context.
                initial = _bindings([s for s in statements if s is not functions[0]])
                initial[functions[0].args.args[0].arg] = _value(arg.args[0], initial)
                statements, arg = body, last_return.value
    value = _value(arg, _bindings(statements, initial))
    if isinstance(value, str):
        value = json.loads(value)
    result = _match(value, stdout)
    if result is True:
        return "literal", "fixed"
    if result is False:
        return "unknown", "unresolved"
    # Changing a rationale or echoing the incoming offer on CT acceptance does not choose a move.
    if isinstance(value, dict):
        ignored = {"reasoning"}
        if stdout.get("action") in ("accept", "withdraw"):
            ignored.add("offer")
        result = _match({k: v for k, v in value.items() if k not in ignored},
                        {k: v for k, v in stdout.items() if k not in ignored})
    return "expression", {True: "fixed", _COMPUTED: "computed"}.get(result, "unresolved")


def submission_evidence(entries, files=None):
    """Return syntax and action origin. Only pass digest-verified script bodies in files."""
    if not entries or entries[-1].get("submission") != "accepted":
        return None, None
    entry = entries[-1]
    kind = "unknown"
    try:
        cmd = _HEREDOC.sub(_inline_heredoc, entry["command"].strip()).strip()
        if re.fullmatch(r"python3? [\w./-]+\.py", cmd.splitlines()[-1].strip()):
            kind = "script"
        args = shlex.split(cmd)
        cwd = "/work"
        if len(args) >= 3 and args[0] == "cd" and args[1] in ("/work", "/tmp") and args[2] == "&&":
            cwd, args = args[1], args[3:]
        stdout = json.loads(entry["stdout"])
        if not isinstance(stdout, dict):
            return kind, "unresolved"
        if (len(args) == 2 and args[0] == "echo"
                or len(args) == 2 and args[0] == "printf" and "%" not in args[1] and "\\" not in args[1]
                or len(args) == 3 and args[0] == "printf" and args[1] in ("%s", "%s\\n")):
            if _match(json.loads(args[-1]), stdout) is True:
                return "literal", "fixed"
        if len(args) == 3 and args[0] in ("python", "python3") and args[1] == "-c":
            return _python_result(args[2], stdout)
        if len(args) == 4 and args[0] == "cat" and args[1] == ">" + args[3] and "\n" in cmd:
            args = args[2:]
        if len(args) == 5 and args[:2] == ["cat", ">"] and args[2] == args[4] and "\n" in cmd:
            args = args[3:]
        if len(args) == 2 and args[0] in ("python", "python3") and args[1].endswith(".py"):
            kind = "script"
            source = (files or {}).get(_script_path(args[1], cwd))
            if source:
                return kind, _python_result(source, stdout)[1]
    except (SyntaxError, ValueError, TypeError, IndexError, KeyError, RecursionError, OverflowError):
        pass
    return kind, "unresolved"


def submission_kind(entries):
    """Classify accepted output syntax. Expressions and scripts may still print constants."""
    return submission_evidence(entries)[0]
