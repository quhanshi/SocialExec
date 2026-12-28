"""Executable design example. One seat, one immediate binary feedback channel.

The workspace supplies a turn-local policy (including the frozen guard).
invoke completes one bounded session and returns a validated model decision.
No network, provider, environment, benchmark or scoring dependencies here.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Control:
    auto: bool = False
    enabled: bool = True
    actions: int = 0
    misses: int = 0


@dataclass(frozen=True)
class Decision:
    reasons: tuple[str, ...]
    control: Control
    proposal: dict


@dataclass(frozen=True)
class Review:
    draft: dict
    evidence: str
    proposal: dict


@dataclass(frozen=True)
class Pending:
    """Sealed before the environment advances. No future feedback here."""
    reasons: tuple[str, ...]
    draft: dict
    move: dict
    program: bool
    program_p: float | None
    prediction: dict | None
    control: Control


def reasons(c, turn, status, due):
    why = []
    if turn == 1:
        why.append("start")
    elif not c.auto:
        why.append("manual")
    else:
        if c.actions >= 8:
            why.append("periodic")
        if c.misses >= 2:
            why.append("forecast")
        if status != "ready":
            why.append(status)
    if due:
        why.append("plan")
    return tuple(why)


def decide(c, turn, due, policy, invoke):
    """policy.current() is cached for this turn and refreshed after an install."""
    proposal = policy.current()
    why = reasons(c, turn, proposal["status"], due)
    auto, enabled, count, streak = c.auto, c.enabled, c.actions, c.misses
    prediction = None
    if why:
        answer = invoke(Decision(why, c, proposal))
        proposal = policy.current()
        auto = answer["auto"]
        enabled = auto or answer.get("use_policy", proposal["status"] != "disabled")
        program = answer["move"] == "run"
        draft = proposal["move"] if program else answer["move"]
        prediction = answer.get("prediction")
        count = streak = 0
    else:
        program, draft = True, proposal["move"]

    move = draft
    evidence = policy.check(draft)
    if evidence:
        review = invoke(Review(draft, evidence, proposal))
        move = review["move"]
        if move != draft:
            program, prediction = False, None
            count = streak = 0
        prediction = review.get("prediction") or prediction

    p = None
    if proposal["status"] in ("ready", "review"):
        p = proposal["p"] if move == proposal["move"] else policy.forecast(move)
    return Pending(why, draft, move, program, p, prediction,
                   Control(auto, enabled, count + int(program), streak))


def settle(pending, observed):
    """For delayed events the full design instead resolves in original action order."""
    c, p = pending.control, pending.program_p
    miss = None
    if pending.program and observed is not None and p not in (None, 0.5):
        miss = (p > 0.5) != bool(observed)
    return Control(c.auto, c.enabled, c.actions, c.misses + 1 if miss else 0)
