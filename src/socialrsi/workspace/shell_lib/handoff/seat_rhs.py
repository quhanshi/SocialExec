"""RHS guest: load the regular strategy, issue a move or yield one turn."""
import hashlib
import json
from pathlib import Path
import random

import monitor
import strategy


def fingerprint():
    files = ("strategy.py", "signals.py", "seat_rhs.py", "monitor.py")
    return hashlib.sha256(b"\0".join(Path(name).read_bytes() for name in files)).hexdigest()


def decide(c, moves, state, mode):
    """Same pre-turn memory on retry. Only the previous public choice can settle a forecast."""
    turn = c["round"]
    if (c["role"] != c["seat"] or turn != len(moves) + 1 or moves != c["round_history"]
            or (moves and moves[-1]["round"] != turn - 1)):
        raise ValueError("Inconsistent public context")
    if state and (state["seat"] != c["seat"] or state["turn"] > turn):
        raise ValueError("Seat mismatch or out-of-order history")
    prior = state.get("before" if state.get("turn") == turn else "after", {})
    memory = json.loads(json.dumps(prior))
    # P03's original generic entry point uses this exact, seat-visible tie-breaking seed.
    random.seed(json.dumps(c, sort_keys=True, separators=(",", ":")))
    action, evidence = strategy.advise(c, moves, memory.setdefault("policy", {}))
    pred = evidence.get("pred")
    if pred is not None and (type(pred) is not int or pred not in (0, 1)):
        raise ValueError("Bad explicit forecast")
    observed = moves[-1]["opponent_choice"] if moves else None
    note = monitor.check(memory, turn=turn, version=fingerprint(), observed=observed,
                         prediction=pred, mode=mode)
    # Score-only probability from P03's smoothed reliability. It never drives the handoff.
    confidence = evidence.get("score", 0.6)
    p1 = 0.5 if pred is None else confidence if pred else 1.0 - confidence
    state.clear()
    state.update(turn=turn, seat=c["seat"], before=prior, after=memory)
    return dict(turn=turn, forecast=pred, p1=p1, candidate=action, receipt=note,
                move=action if note is None else None)


def play(c, moves, mode="miss"):
    """S4 policy entry. Omitted move yields control and receives no automatic credit."""
    path = Path("handoff.json")
    state = json.loads(path.read_bytes()) if path.exists() else {}
    result = decide(c, moves, state, mode)
    state["last"] = result
    data = json.dumps(state, allow_nan=False)
    if len(data.encode()) > 65536:
        raise ValueError("Handoff state exceeds 64 KiB")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(data, encoding="utf8")
    tmp.replace(path)
    # S4 treats text as private evidence and asks the model for the action.
    if result["move"] is None:
        return json.dumps(result["receipt"], separators=(",", ":"))
    return result["move"]
