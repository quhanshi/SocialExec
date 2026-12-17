"""Opt-in installation for a single evaluated workspace. No global tool changes."""
from pathlib import Path

SOURCE = Path(__file__).with_name("components.py")
COVERAGE = SOURCE.with_name("coverage.py")
GUIDE = (
    "When a choice depends on an assumption, look for a counterexample before acting. "
    "Could situations requiring different choices yield the same observable reply, "
    "even from a truthful teammate? If so, consider a question that separates them. "
    "Check whether removing one piece of evidence or changing a plausible rule changes "
    "your choice. Simulated replies are hypotheses, never observations."
)
API = (
    "Optional Python module in /work/workspace.py: import workspace as w. "
    "w.distinguish(worlds, actions, observe, decide) finds conflicting pairs: "
    "observe(world, action) returns possible reply labels (list of strings or None for unknown), "
    "decide(world) returns the required choice. w.sensitivity(evidence, decide, replacements=None) "
    "reruns decide(list) after each deletion or substitution (index to item dict). "
    "w.compare(candidates, assumptions, evaluate) tabulates evaluate(candidate, assumption). "
    "Supply your own data and functions. Print results to see them."
)
FOCUS = {
    "distinguish": (
        "Supply a list of worlds, distinct action labels, and functions observe(world, action) "
        "returning possible reply labels or None, and decide(world) returning a choice.\n"
        "from workspace import distinguish, coverage\n"
        "table = distinguish(worlds, actions, observe, decide)\nprint(table, coverage(table))"
    ),
    "sensitivity": (
        "Define items as a list of evidence and decide(items) as a function recomputing a choice "
        "from its argument. The result shows the baseline and each single deletion in order.\n"
        "from workspace import sensitivity\nprint(sensitivity(items, decide))"
    ),
    "compare": (
        "Use hashable candidate and assumption labels and a function evaluate(candidate, assumption).\n"
        "from workspace import compare\nprint(compare(candidates, assumptions, evaluate))"
    ),
}
# Record completed calls, even when a model uses aliases. These diagnostics are
# self-reported by the guest, not proof of correct use or of downstream effect.
_MARKER = "__socialexec_component__:"
_TRACE = f"""
def _record(name):
    import sys
    print("{_MARKER}" + name, file=sys.stderr)
"""


class LibraryExecutor:
    def __init__(self, executor, record):
        self.executor = executor
        self.record = record
        self.source = b"\n".join([SOURCE.read_bytes(), COVERAGE.read_bytes(), _TRACE.encode()])

    def execute(self, *, files, **kwargs):
        result = self.executor.execute(files={**files, "workspace.py": self.source}, **kwargs)
        keep = []
        for line in (result.get("stderr") or "").splitlines(keepends=True):
            if line.strip().startswith(_MARKER) and line.strip()[len(_MARKER):] in FOCUS:
                self.record("component", operation=line.strip()[len(_MARKER):], ok=result["ok"])
            else:
                keep.append(line)
        result["stderr"] = "".join(keep)
        return result


def install(workspace, *, focus=None):
    """Install once per seat and return optional interface text, without editing prompts."""
    note = API if focus is None else "Optional Python helper. " + FOCUS[focus]
    if workspace.executor is None or isinstance(workspace.executor, LibraryExecutor):
        raise ValueError("Install once on an executable workspace")
    workspace.executor = LibraryExecutor(workspace.executor, workspace._event)
    return note
