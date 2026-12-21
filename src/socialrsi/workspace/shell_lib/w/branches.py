"""V4.5 guest. The model supplies its own actions, response probabilities and utilities."""
import hashlib
import json
from copy import deepcopy
from pathlib import Path

PATH = Path("/work/compare.py")
MARKER = Path("/work/.socialexec-branches.json")


def install():
    """Run only inside the private Bash sandbox."""
    import os
    import sys

    source = sys.stdin.buffer.read(32769)
    if not source.strip() or len(source) > 32768:
        raise SystemExit("Use python -m w compare with a nonempty program up to 32 KiB on stdin.")
    compile(source, str(PATH), "exec")
    PATH.write_bytes(source)
    os.execv(sys.executable, [sys.executable, str(PATH)])


def branches(actions, outcomes):
    """Call outcomes(action) -> {response: (probability, utility)} once per action."""
    import __main__
    from . import c

    if Path(getattr(__main__, "__file__", "")).resolve() != PATH:
        raise ValueError("Submit via python -m w compare or run python compare.py")
    if MARKER.exists():
        MARKER.unlink()
        raise ValueError("Call w.branches once with all candidate actions")
    rows = []
    for action in actions:
        if len(rows) >= 6:
            raise ValueError("Compare at most 6 actions")
        # Keep the original action for host validation. A stale Hanabi move can fail
        # inside a callback before the host can drop that row on a scheduled rerun.
        if "legal_moves" in c and action not in c["legal_moves"]:
            rows.append({"action": action, "responses": []})
            continue
        scenarios = outcomes(deepcopy(action))
        if not isinstance(scenarios, dict) or not 1 <= len(scenarios) <= 4:
            raise ValueError("outcomes(action) must return {reply: (probability, utility)}")
        # A list preserves the difference between binary choices, booleans and strings.
        rows.append({"action": action, "responses": [[k, p, u] for k, (p, u) in scenarios.items()]})
    event = dict(round=c["round"], version=hashlib.sha256(PATH.read_bytes()).hexdigest(), rows=rows)
    MARKER.write_text(json.dumps(event, allow_nan=False, separators=(",", ":")), encoding="utf-8")
