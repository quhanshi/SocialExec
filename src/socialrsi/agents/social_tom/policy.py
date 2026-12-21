"""Opt-in, model-authored policies run in the same private sandbox as normal checks."""
from __future__ import annotations

import ast
import json
from textwrap import dedent, indent

POLICY_TOOL = {
    "name": "policy",
    "description": (
        "Install and run a Python decision rule for this seat and game. Supply def choose(c): ... "
        "or just its body. c is the current context dict. Return a native action dict to play it now or "
        "None to ask you this turn. Runs again on each future turn with fresh c. No prints. Call alone."
    ),
    "input_schema": {
        "type": "object",
        "properties": {"python": {"type": "string"}},
        "required": ["python"],
        "additionalProperties": False,
    },
}
POLICY_HINT = (
    " For a recurring decision, use policy once to automate cases you can justify. "
    "Check for changed evidence and return None when unsure. Your code is saved as policy.py. "
    "A new policy call replaces it. Errors pause automatic play."
)
POLICY_RUN = "python policy.py"
TRIAL_POLICY_TOOL = {
    **POLICY_TOOL,
    "description": (
        "Save def choose(c): ... or its body as policy.py. It runs now and before future decisions "
        "with fresh c, moves and trials in scope. Return a native action dict to act, a short string "
        "to show yourself evidence, or None to decide manually. No prints. Call alone to install or replace."
    ),
}
TRIAL_POLICY_HINT = (
    " For repeated work, install a policy once. Return a short calculation or counterexample as text "
    "when judgment is needed. Automate actions only while your rule holds. Errors pause replay."
)


def policy_advice(stdout: str) -> str | None:
    """A quoted string is private evidence, even when it contains action-shaped JSON."""
    try:
        result = json.loads(stdout)
    except (ValueError, RecursionError):
        return None
    if not isinstance(result, str):
        return None
    return result if len(result) <= 640 else result[:637] + "..."


def _definition(code: str) -> str:
    # Parsing never executes guest code. A second wrapper around a complete
    # function would silently make every future decision return None.
    try:
        tree = ast.parse(code)
    except (SyntaxError, RecursionError) as exc:
        raise ValueError(f"Invalid policy Python: {exc}") from None
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)]
    if any(fn.name == "choose" for fn in functions) and not any(
        isinstance(node, ast.Return) for node in tree.body
    ):
        return code
    if not any(isinstance(node, ast.Return) for node in ast.walk(tree)):
        raise ValueError("Return an action dict or None from choose(c).")
    return "def choose(c):\n" + indent(code, "    ")


def install_command(args: dict, *, with_trials: bool = False) -> tuple[bytes, str]:
    """Create a literal file in the guest. No host evaluation, interpolation or shell expansion."""
    if not isinstance(args, dict) or set(args) != {"python"} or not isinstance(args["python"], str):
        raise ValueError("Expected policy(python) with def choose(c) or its body.")
    body = dedent(args["python"]).strip("\n")
    if not body.strip() or "\0" in body:
        raise ValueError("Expected a Python function body, including a return statement.")
    inputs = "from w.trials import c, moves, trials" if with_trials else "from w import context as c"
    source = (
        f"import json\n{inputs}\n\n"
        + _definition(body)
        + "\n\nprint(json.dumps(choose(c), allow_nan=False))\n"
    )
    delimiter = "SOCIALEXEC_POLICY"
    while delimiter in source.splitlines():
        delimiter += "_"
    return source.encode(), f"cat > policy.py <<'{delimiter}'\n{source}{delimiter}\n{POLICY_RUN}"

