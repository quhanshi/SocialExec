"""Execute only a draft's own self-test in the isolated container. No task data is passed."""
import json
import math
import sys
import traceback
import types
from collections import Counter
from copy import deepcopy


def fixture(frame):
    """Observe the draft's own nonempty test inputs, without generating or replacing any."""
    def actions(items):
        return sorted(json.dumps(a, sort_keys=True) for a in items)

    try:
        _, ctx, rows = (frame.f_locals[k] for k in frame.f_code.co_varnames[:3])
        if not isinstance(rows, (tuple, list)):
            return "unknown"
        if not rows:
            return "empty"
        offered = actions(r["action"] for r in rows)
        if offered == actions(ctx.view["legal_moves"]) == actions(ctx.space):
            return "agree"
        return "differ"
    except (AttributeError, KeyError, TypeError, ValueError, IndexError):
        return "missing"


def check(bundle):
    for name in ("interaction", "parts", "episode", "fallback_hook", "starter"):
        mod = types.ModuleType(name)
        sys.modules[name] = mod
        exec(compile(bundle[name], name + ".py", "exec"), mod.__dict__)
    from starter import Program
    import fallback_hook
    env = dict(Program=Program, math=math, Counter=Counter, deepcopy=deepcopy,
               choose_fallback=fallback_hook.choose_fallback, getattr=fallback_hook.public_attr)
    seen = {"rules.py": set(), "tests.py": set()}
    called = Counter()
    fixtures = Counter()

    def trace(frame, event, arg):
        filename = frame.f_code.co_filename
        if filename not in seen:
            return None
        if event == "call":
            called[frame.f_code.co_name] += 1
            if filename == "rules.py" and frame.f_code.co_name == "suggest":
                fixtures[fixture(frame)] += 1
        if event == "line":
            seen[filename].add(frame.f_lineno)
        return trace

    status = "passed"
    error = ""
    try:
        policy = dict(env, __name__="rules")
        exec(compile(bundle["rules.py"], "rules.py", "exec"), policy)
        obj = policy["Rules"]()
        if "tests.py" in bundle:
            tests = dict(env, __name__="tests")
            exec(compile(bundle["tests.py"], "tests.py", "exec"), tests)
            run, args = tests["selftest"], (obj,)
        else:
            run, args = obj.selftest, ()
        sys.settrace(trace)
        result = run(*args)
        if result is False:
            status, error = "failed", "selftest returned False"
    except BaseException as exc:
        sys.settrace(None)
        status = "failed"
        frames = [f"{f.filename}:{f.lineno}" for f in traceback.extract_tb(exc.__traceback__)
                  if f.filename in seen]
        error = " ".join([type(exc).__name__, *frames[-4:]])
    finally:
        sys.settrace(None)
    return dict(status=status, error=error, called=called, fixtures=fixtures,
                seen={k:sorted(v) for k,v in seen.items()}, hook=len(fallback_hook.calls))


if __name__ == "__main__":
    print(json.dumps(check(files)))  # files injected by verify.py in a networkless guest
