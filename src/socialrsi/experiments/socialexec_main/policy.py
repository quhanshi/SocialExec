"""Data-only file handling on the host. Generated sources execute in a networkless guest."""
import ast
import re
import threading
from pathlib import Path

from socialrsi.agents.social_tom.local_baselines import python_session
from socialrsi.workspace.harness import Harness, ProgramFailure
from .native import FILES, decision, inputs, plan, require, sha


def validate(files):
    require(set(files) == set(FILES) and all(type(s) is str and s.strip() for s in files.values()), "two files")
    require(sum(len(s.encode()) for s in files.values()) <= 25_000, "oversize files")
    banned = {"__import__", "eval", "exec", "compile", "open", "globals", "locals", "setattr",
              "delattr", "vars", "breakpoint", "print", "help", "input", "dir"}
    for name, text in files.items():
        require(not re.search(r"(?i)(api[_-]?key|authorization:|bearer |[sr][kc]-[a-z0-9_-]{18})", text), "unsafe text")
        tree = ast.parse(text)
        require(len(tree.body) == 1, "expected single top-level definition")
        cls = tree.body[0]
        if name == "rules.py":
            require(isinstance(cls, ast.ClassDef) and cls.name == "Rules" and not cls.keywords
                    and [ast.unparse(b) for b in cls.bases] == ["Program"], "class Rules(Program)")
            methods = [m.name for m in cls.body if isinstance(m, ast.FunctionDef)]
            require(len(set(methods)) == len(methods) and {"suggest","forecast","fallback","check_candidate"} <= set(methods),
                    "missing or duplicate policy methods")
            for node in cls.body:
                if isinstance(node, ast.Assign):
                    ast.literal_eval(node.value)
                else:
                    require(isinstance(node, ast.FunctionDef) or isinstance(node, ast.Expr)
                            and isinstance(node.value, ast.Constant), "methods and constants only")
        else:
            require(isinstance(cls, ast.FunctionDef) and cls.name == "selftest" and len(cls.args.args) == 1
                    and any(isinstance(n, ast.Assert) for n in ast.walk(cls)), "selftest(policy) with assertions")
        for n in ast.walk(tree):
            require(not isinstance(n, (ast.Import, ast.ImportFrom, ast.With, ast.AsyncWith, ast.Global, ast.Nonlocal))
                    and not getattr(n, "decorator_list", None) and not getattr(n, "attr", "").startswith("__")
                    and not getattr(n, "id", "").startswith("__") and getattr(n, "id", "") not in banned,
                    "unsupported construct")


class PolicyFailure(ValueError):
    """A program error rather than an infrastructure or billing failure."""


class Policy:
    def __init__(self, game, files, *, after_move=True, harness=None):
        try:
            validate(files)
        except RuntimeError as exc:
            # Source errors are safe feedback. Sandbox failures must stop the run.
            raise PolicyFailure(str(exc)) from exc
        self.game = game
        self.after_move = after_move
        methods = {m.name for m in ast.parse(files["rules.py"]).body[0].body if isinstance(m,ast.FunctionDef)}
        self.has_evaluator = "evaluate_action" in methods
        self.has_branches = "value_branches" in methods
        sources = {"guest_runtime.py": Path(__file__).with_name("guest_runtime.py").read_bytes()}
        prelude = "from guest_runtime import Program, math, Counter, choose_fallback, deepcopy\n"
        if self.has_branches:
            sources["expectation.py"] = Path(__file__).with_name("expectation.py").read_bytes()
            prelude += "from expectation import expected_value, compare_values\n"
        sources.update({k: (prelude + v).encode() for k, v in files.items()})
        entries = {
            "propose": "guest_runtime.evaluate(rules.Rules, *a)",
            "forecast": "guest_runtime.evaluate(rules.Rules, *a)",
            "check": "rules.Rules().check_candidate(*a)",
            "selftest": "__import__('tests').selftest(rules.Rules())",
        }
        if self.has_evaluator:
            entries["evaluate_action"] = "guest_runtime.evaluate_action(rules.Rules, *a)"
        if self.has_branches:
            entries["value_branches"] = "guest_runtime.value_branches(rules.Rules, *a)"
        self.harness = harness if harness is not None else Harness()
        self._handle = self.harness.bind(
            sha(files["rules.py"])[:16], entries,
            lambda: python_session(plan.IMAGE, threading.BoundedSemaphore(1), files=sources),
            imports="import json, rules, guest_runtime\n",
        )

    @property
    def version(self):
        return self._handle.digest

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self.harness.unbind(self._handle)

    def _call(self, entry, *args):
        try:
            return self.harness.run(self._handle, entry, args)
        except ProgramFailure as exc:
            raise PolicyFailure(str(exc)) from exc

    def selftest(self):
        result = self._call("selftest")
        if result is False:
            raise PolicyFailure("selftest returned false")

    def propose(self, initial, obs, *, reverse=False):
        data = inputs(self.game, obs)
        info = self._call("propose", initial, data, reverse, None, self.after_move)
        if (not decision.legal(self.game, obs["state"], info.get("move"))
                or not all(decision.legal(self.game, obs["state"], act) for act in info.pop("candidates") or [])
                or type(info.get("review")) is not bool
                or (info["p"] is not None and not decision.probability(info["p"]))):
            raise PolicyFailure("illegal proposal, forecast or review flag")
        return info

    def forecast(self, initial, obs, move):
        p = self._call("forecast", initial, inputs(self.game, obs), False, move, self.after_move)
        if p is not None and not decision.probability(p):
            raise PolicyFailure("invalid probability")
        return p

    def evaluate_action(self, initial, obs, move):
        if not decision.legal(self.game, obs["state"], move):
            raise PolicyFailure("illegal comparison action")
        if not self.has_evaluator:
            raise PolicyFailure("Implement evaluate_action(self, c, move) in the current program.")
        return self._call("evaluate_action", initial, inputs(self.game, obs), move)

    def value_branches(self, initial, obs, move):
        if not self.has_branches:
            raise PolicyFailure("Implement value_branches(self, c, move) in the current program.")
        if not decision.legal(self.game, obs["state"], move):
            raise PolicyFailure("illegal comparison action")
        return self._call("value_branches", initial, inputs(self.game, obs), move)

    def check(self, view, move):
        reason = self._call("check", view, move)
        if reason is not None and (not isinstance(reason, str) or not reason.strip()):
            raise PolicyFailure("invalid conflict evidence")
        return reason[:360] if reason else None
