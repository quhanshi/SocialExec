"""Optional policy-generation step. Submitted source is data on the host."""
import ast
import json
import textwrap
from copy import deepcopy


STARTER = '''def fallback(self, c, rows):
    """Select one remaining row's action when the primary policy abstains."""
    pass'''


def messages(task, primary):
    """Show the task and the primary policy, never a reference fallback or a scored trace."""
    return [
        dict(role="system", content='Return one JSON object {"variants":["<Python method>"]}.'),
        dict(role="user", content=task + "\n\nPrimary policy (read only):\n" + primary + """

Fill ONLY the method below. It will be reused across episodes. The primary policy has
made no selection. Its rejected actions are unavailable even if they appear in c.view.
Use the current visible observation c.view and the nonempty list rows. Each row has
an 'action' and may include 'hits' and 'unknown' sets. Return exactly one row['action'].
Design a deterministic decision rule and tie-break using the task objective and the
available evidence. Do not assume list order indicates quality. Do not change inputs.
No outside data, imports, I/O, introspection, random choices or calls to the main policy.
Use ordinary Python builtins. Return one method, no class, decorators or annotations.
""" + STARTER),
    ]


def method(source):
    """Check the slot and source shape. Execution still requires the isolated guest."""
    if type(source) is not str or not 0 < len(source.encode()) <= 4000:
        raise ValueError("invalid fallback source length")
    source = textwrap.dedent(source).strip() + "\n"
    tree = ast.parse(source)
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
        raise ValueError("expected just the fallback method")
    fn = tree.body[0]
    args = fn.args
    if (fn.name != "fallback" or [a.arg for a in args.args] != ["self", "c", "rows"]
            or args.posonlyargs or args.kwonlyargs or args.vararg or args.kwarg or args.defaults
            or getattr(fn, "type_params", ())):
        raise ValueError("expected fallback(self, c, rows)")
    forbidden = {"eval", "exec", "compile", "open", "input", "print", "globals", "locals",
                 "vars", "getattr", "setattr", "delattr", "dir", "breakpoint", "help", "self"}
    for node in ast.walk(tree):
        if (isinstance(node, (ast.Import, ast.ImportFrom, ast.With, ast.AsyncWith, ast.ClassDef,
                              ast.AsyncFunctionDef, ast.Global, ast.Nonlocal, ast.Yield, ast.YieldFrom))
                or isinstance(node, ast.FunctionDef) and (node.decorator_list or node.returns)
                or isinstance(node, ast.arg) and node.annotation
                or isinstance(node, ast.Name) and (node.id in forbidden or node.id.startswith("__"))
                or isinstance(node, ast.Attribute) and node.attr.startswith("__")):
            raise ValueError("unsupported fallback construct")
    if not any(isinstance(n, ast.Return) and n.value is not None
               and not (isinstance(n.value, ast.Constant) and n.value.value is None)
               for n in ast.walk(fn)):
        raise ValueError("missing fallback decision")
    return source


def generate(ask, task, primary, name="A"):
    """Use the caller's metered generation callback once, never during a turn."""
    reply = json.loads(ask("build/fallback/" + name, 1, 0, messages(task, primary)))
    if (type(reply) is not dict or set(reply) != {"variants"}
            or type(reply["variants"]) is not list or len(reply["variants"]) != 1):
        raise ValueError("expected one fallback submission")
    return method(reply["variants"][0])


def choose(fallback, c, rows):
    """Guest only for submitted methods. Enforce eligibility against the unmodified rows."""
    if not rows:
        raise ValueError("no eligible fallback actions")
    pick = fallback(deepcopy(c), deepcopy(rows))
    if pick is None:
        raise ValueError("fallback returned no action")
    for row in rows:
        action = row["action"]
        if type(pick) is type(action) and pick == action:
            return deepcopy(action)
    raise ValueError("fallback must select a remaining action")
