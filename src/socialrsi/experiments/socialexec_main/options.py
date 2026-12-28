"""Frozen per-seat permissions shared by prompts and the runtime."""
import ast
from dataclasses import dataclass


COMPARISONS = ("compare_actions", "branches", "expected_value")
FLAGS = ("shadow", "review_disagreement", "read_runtime")


@dataclass(frozen=True, slots=True)
class Options:
    scope: bool = False
    shadow: bool = False
    review_disagreement: bool = False
    read_runtime: bool = False
    comparison: str | None = None

    def __post_init__(self):
        if any(type(getattr(self, name)) is not bool for name in ("scope", *FLAGS)):
            raise ValueError("Mechanism switches must be booleans.")
        if self.comparison is not None and self.comparison not in COMPARISONS:
            raise ValueError("Unknown comparison mode.")
        if self.review_disagreement and not self.shadow:
            raise ValueError("Disagreement review requires shadow mode.")

    @property
    def label(self):
        parts = [name for name in ("scope", *FLAGS) if getattr(self, name)]
        if self.comparison:
            parts.append(self.comparison)
        return "+".join(parts) or "full"

    def validate_methods(self, source):
        """Check the declared capability before starting a billed session."""
        if not self.comparison:
            return
        methods = {f.name: f.args for cls in ast.parse(source).body
                   if isinstance(cls, ast.ClassDef) and cls.name == "Rules"
                   for f in cls.body if isinstance(f, ast.FunctionDef)}
        # Branch reports also contain facts when the policy supplies an evaluator.
        required = []
        if self.comparison == "compare_actions" or "evaluate_action" in methods:
            required.append("evaluate_action")
        if self.comparison != "compare_actions":
            required.append("value_branches")
        for name in required:
            args = methods.get(name)
            if not args or len(args.args) != 3 or args.posonlyargs or args.kwonlyargs:
                raise ValueError(f"{self.comparison} requires {name}(self, c, move) in rules.py. "
                                 "Supply an extended frozen program with --workspace.")
