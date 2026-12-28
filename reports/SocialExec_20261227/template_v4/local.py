"""Opt-in local Hanabi workspaces for subsequent development. No account or run database needed."""
from pathlib import Path
import textwrap

from socialrsi.experiments.socialexec_loop.plan import require
from socialrsi.experiments.socialexec_skill.history import runtime
from reports.SocialExec_20261226.factorial.fallback import guarded_source
from reports.SocialExec_20261226.modular.generate import PUBLIC
from reports.SocialExec_20261226.modular.run import files
from . import fallback as hook

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[1]/"SocialExec_20261226"/"factorial"/"selected.py.txt"
TASK = "Two-player Hanabi with an unknown teammate. Maximize final team score.\n" + PUBLIC


def _primary():
    """Adapt the frozen base before its last resort, upstream of the discard ranker."""
    source = BASE.read_text(encoding="utf8")
    edits = (
        ("            lm = c.view.get('legal_moves') or []\n            return lm[0] if lm else None",
         "            raise ValueError('no legal actions')"),
        ("                    return act\n\n        if info > 0:",
         "                    return act\n                row['rejected'] = True\n\n        if info > 0:"),
        ("        return rows[0]['action']\n",
         "        remaining = [r for r in rows if not r.get('rejected')]\n"
         "        return choose_fallback(self.fallback, c, remaining)\n"),
    )
    for before, after in edits:
        require(source.count(before) == 1, "unexpected V4 primary policy")
        source = source.replace(before, after)
    return source


def generate_fallback(ask, name="A"):
    """Generate one reusable method with the supplied study's metered ask callback."""
    return hook.generate(ask, TASK, _primary().split("    def selftest(")[0], name)


def initial_files(task, *, reviewed=False, fallback=None):
    """Reuse the checked program. The optional review never overwrites the translation."""
    require(task.benchmark=="hanabi" and type(reviewed) is bool,"Hanabi program only")
    if fallback is None:
        base = guarded_source(BASE.read_text(encoding="utf8"))
    else:
        base = ("from fallback_hook import choose as choose_fallback\n" + _primary()
                + "\n" + textwrap.indent(hook.method(fallback), "    "))
    candidate=HERE/("selected.py.txt" if reviewed else "translated.py.txt")
    bundle = files(task, base, "split", candidate.read_text(encoding="utf8"))
    if fallback is not None:
        bundle["fallback_hook.py"] = (HERE/"fallback.py").read_bytes()
    return bundle


def workspace(task, *, fallback=None):
    """Pass to history.runtime.episode as workspace_factory. No change to the default H controller."""
    return runtime.Workspace(task,files=initial_files(task, fallback=fallback))


def reviewed_workspace(task, *, fallback=None):
    """The screened program used in the live four-way comparison."""
    return runtime.Workspace(task,files=initial_files(task,reviewed=True, fallback=fallback))
