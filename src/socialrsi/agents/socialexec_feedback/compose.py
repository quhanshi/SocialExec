"""Combine model-written functions without importing or running them on the host."""
from __future__ import annotations

from pathlib import Path
import re

from socialrsi.agents.socialexec_compare import attach_comparison
from socialrsi.workspace.initial import InitialWorkspace

GUEST = '''
def advise(c, moves, memory):
    from copy import deepcopy
    current = len(moves)
    stats = memory.setdefault("stats", {name: [0, 0] for name in _experts})
    previous = memory.pop("pending", None)
    if previous is not None:
        last = moves[-1]
        if last["my_choice"] not in (0, 1) or last["my_payoff"] not in (-1, 1):
            raise ValueError("Missing binary outcome")
        winner = last["my_choice"] if last["my_payoff"] == 1 else 1 - last["my_choice"]
        resolve(previous, stats, current, winner)
    elif current:
        raise ValueError("Cannot invent votes before this workspace was installed")
    base, original = _original_advice(c, moves, memory.setdefault("initial", {}))
    alternative = {"action": 1 - base["action"]}
    votes = {}
    for name, forecaster in _experts.items():
        other, prefer, _ = forecaster(*deepcopy((c, moves, base, original)))
        if type(prefer) is not bool or (other is not None and other not in (base, alternative)):
            raise ValueError("Invalid binary proposal")
        if prefer and other != alternative:
            raise ValueError("Missing alternative")
        votes[name] = prefer
    switch, weight = recommend(stats, votes, _use_history)
    memory["pending"] = {"step": current, "base": base["action"], "votes": votes}
    facts = {"prior": base, "original": original, "alternative": alternative,
             "prefer_alternative": switch, "comparison": {"votes": votes, "prior_wins_losses": stats,
             "weight": weight, "resolved_through": current, "use_history": _use_history}}
    return (alternative if switch else base), facts
'''


def feedback_workspace(template, forecasters, *, use_history=True):
    """Only RHS has a complete visible counterfactual payoff for either simultaneous action."""
    if template.benchmark != "rhs" or type(use_history) is not bool or not forecasters:
        raise ValueError("Expected binary simultaneous outcomes and at least one forecaster")
    files = template.export()["files"]
    modules = [files["strategy.py"], "_original_advice = advise",
               Path(__file__).with_name("votes.py").read_text(encoding="utf-8"),
               f"_use_history = {use_history!r}", "_experts = {}"]
    for name, source in sorted(forecasters.items()):
        if not re.fullmatch("[a-z][a-z0-9_]{0,23}", name):
            raise ValueError("Invalid forecaster identifier")
        attach_comparison(template, source)
        modules.extend((source.strip(), f"_experts[{name!r}] = compare"))
    files["strategy.py"] = "\n\n".join((*modules, GUEST))
    files["GUIDE.md"] += ("\nThe comparison records each program's vote, its resolved wins and losses "
                          "on past disagreements and the vote weight. Only completed rounds may update memory. "
                          + ("The weighted majority decides." if use_history else "The unweighted majority decides.")
                          + " A same-round gain need not improve future payoffs.\n")
    return InitialWorkspace.build("rhs", files)
