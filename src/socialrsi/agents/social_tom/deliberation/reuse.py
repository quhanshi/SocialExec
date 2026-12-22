"""Version-scoped comparison reuse. Only host-bound, already revealed evidence is read."""
from dataclasses import dataclass
import io
import json
import re
import tokenize
from typing import Any

from socialrsi.workspace import branches
from socialrsi.workspace.paths import digest


def looks_one_off(source: bytes) -> bool:
    """A conservative cue, never a reason to execute, delete or rewrite any guest file.

    A direct 'import w' comparison without a context/data reference may be a useful
    estimate for the current turn. Do not silently promote it to a standing rule.
    Treat indirect imports or reads as unknown. The successive-error test below
    still applies if a reference occurs only in a comment or dead code.
    """
    if not isinstance(source, bytes) or b"w.branches" not in source:
        return False
    return not re.search(rb"\bw\s*\.(?!branches\b)|\b(?:from|open|read|exec|eval|getattr|__import__)\b"
                         rb"|\bimport\s+(?!w\b)|\bimport\s+w\s+as\b", source)


def static_comparison(source: bytes) -> bool:
    """Ignore Python comments. Tokenization never imports guest code or its declared codec."""
    if not isinstance(source, bytes) or b"w.branches" not in source:
        return False
    try:
        text = source.decode("utf-8-sig")
        lines = text.split("\n")
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type == tokenize.ERRORTOKEN:
                return False
            if token.type == tokenize.COMMENT:
                row, col = token.start
                lines[row-1] = lines[row-1][:col]
    except (UnicodeError, SyntaxError, ValueError, tokenize.TokenError, RecursionError):
        return False
    return looks_one_off("\n".join(lines).encode("utf-8"))


@dataclass
class Reuse:
    version: str | None = None
    reason: str = ""
    prompt_now: bool = False
    followup: bool = False

    @classmethod
    def inspect(cls, workspace, stats: dict[str, Any]):
        if not branches.ready(workspace.files, workspace.audit):
            return cls()
        source = workspace.files[branches.SCRIPT]
        version = digest(source)
        last = next((a for a in reversed(workspace.audit)
                     if (a.get("comparison") or {}).get("version") == version), None)
        if not last:
            return cls()
        # A suspended version is never automatically resumed on the next turn.
        # A deliberate manual rerun supplies a new observation for reevaluation.
        if last["round"] < workspace.round - 1:
            return cls(version, "awaiting_manual_check")
        profile = stats.get("comparison") or {}
        if static_comparison(source):
            return cls(version, "no_visible_input_reference", True)
        if profile.get("version") == version and profile.get("turn") == workspace.round - 1:
            if profile.get("review_due"):
                return cls(version, "recent_misses", True)
            if (profile.get("unchanged_run", 0) >= 3 and profile.get("recent_n", 0) >= 3
                    and profile.get("recent_brier", 0) > 0.25 and workspace.forecast_benchmark == "rhs"):
                return cls(version, "flat_above_chance_loss", True)
        return cls(version)

    @property
    def note(self):
        if not self.reason:
            return ""
        if self.reason == "awaiting_manual_check":
            return ("compare.py remains dormant. Replace it with a current-input check if useful. "
                    "Do not rely on its prior ranking.")
        why = {"recent_misses": "its own forecasts repeatedly missed",
               "no_visible_input_reference": "no fresh input reference was apparent",
               "flat_above_chance_loss": "unchanged forecasts scored worse than an even split recently"}[self.reason]
        return (f"Before acting, reassess compare.py: {why}. Automatic reuse is suspended; the file is intact. "
                "The action you chose can win even when your estimate is wrong. "
                "Use python -m w compare to revise it from current observations, rename it to retire it, "
                "or deliberately test it with python compare.py if still warranted. "
                "Doing nothing leaves it dormant. Check the rule across multiple older inputs.")

    def operation(self, workspace):
        if self.version is None:
            return "none"
        if branches.SCRIPT not in workspace.files:
            return "retired"
        if digest(workspace.files[branches.SCRIPT]) != self.version:
            return "replaced"
        if any(row.get("round") == workspace.round and row.get("comparison") and not row.get("scheduled_check")
               for row in reversed(workspace.audit)):
            return "manual_check"
        return "unchanged"

    def follow_up(self, workspace, text):
        """Use an optional remaining tool-enabled slot before closing, at most once."""
        if not self.prompt_now or self.followup or self.operation(workspace) != "unchanged":
            return None
        try:
            payload = json.loads(text)
        except (ValueError, TypeError, RecursionError):
            return None
        if not isinstance(payload, dict) or not ("action" in payload or "action_type" in payload):
            return None
        self.followup = True
        return ("Your move is still private. compare.py remains suspended. If useful for future turns, "
                "replace its one-turn assumption with a rule computed from fresh observations now, while Bash "
                "is available. Otherwise leave it dormant. Preserve the move unless current evidence refutes it. "
                "Finish with a single native action.")
