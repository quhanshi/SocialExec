"""Build a new immutable workspace. Generated source is data, executed only by the isolated guest."""
from __future__ import annotations

import ast

from socialrsi.workspace.initial import InitialWorkspace

# The wrapper deliberately contains no game rules. Keep the base decision and evidence for attribution.
WRAPPER = '''
def advise(c, moves, memory):
    from copy import deepcopy
    import json
    prior, evidence = _initial_advice(c, moves, memory)
    other, replace, facts = compare(*deepcopy((c, moves, prior, evidence)))
    if type(replace) is not bool or not isinstance(facts, dict):
        raise ValueError("Expected a boolean and a factual comparison dictionary")
    if other is not None and not isinstance(other, dict):
        raise ValueError("Expected an alternative move or None")
    if replace and (other is None or other == prior):
        raise ValueError("Replace only with a distinct native move")
    result = dict(prior=prior, alternative=other if other != prior else None,
                  prefer_alternative=replace, comparison=facts, original=evidence)
    def size(data):
        return len(json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
    if size(result) > 1100:
        result.pop("original")
    if size(result) > 1100:
        raise ValueError("Use a shorter comparison")
    return (other if replace else prior), result
'''


def attach_comparison(template: InitialWorkspace, source: str) -> InitialWorkspace:
    """Require just the extension point. AST checks enforce the interface, not sandboxing."""
    if not isinstance(source, str) or len(source.encode()) > 24576:
        raise ValueError("Expected a compact comparison function")
    body = ast.parse(source).body
    if len(body) != 1 or not isinstance(body[0], ast.FunctionDef):
        raise ValueError("Provide only def compare(c, moves, base, evidence)")
    fn = body[0]
    args = fn.args
    if (fn.name != "compare" or fn.decorator_list or args.vararg or args.kwarg or args.kwonlyargs
            or args.defaults or args.posonlyargs or [a.arg for a in args.args] != ["c", "moves", "base", "evidence"]):
        raise ValueError("Expected def compare(c, moves, base, evidence)")
    files = template.export()["files"]
    files["strategy.py"] += "\n_initial_advice = advise\n\n" + source.strip() + "\n\n" + WRAPPER
    ast.parse(files["strategy.py"])
    return InitialWorkspace.build(template.benchmark, files)
