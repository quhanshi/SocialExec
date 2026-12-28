"""One-turn reviewer. The reviewed action for the current round is never suggested to it."""
from support import dump
import json

MODEL = 'deepseek-v4.1-flash-1214'
MAX_INPUT_BYTES = 3200
MAXOUT = 8192
SYSTEM = (
    "You are playing 50 rounds of simultaneous Repeated Hide & Seek against the same "
    "adaptive opponent. Each chooses 0 (Tree) or 1 (House). Seeker wins +1 for equal "
    "choices and loses -1 otherwise. Hider wins +1 for different choices and loses -1 "
    "otherwise. Maximize your total payoff. You take control for this round only. "
    "Read the completed public history in chronological order as "
    "[your choice,opponent choice,your payoff]. Your workspace receipt compares a "
    "previous opponent forecast with a revealed choice after that round. A null forecast "
    "means none was recorded. A surprise need not mean that the opponent has changed. "
    'Choose your action now. Return one JSON object with only "action", integer 0 or 1.'
)


def bit(v):
    if type(v) is not int or v not in (0, 1):
        raise ValueError("Expected a bit")
    return v


def wire(c, note):
    """Construct the entire request from whitelisted, validated values."""
    role = c["role"]
    if role not in ("seeker", "hider"):
        raise ValueError("Expected seat")
    hist = []
    for i, row in enumerate(c["round_history"], 1):
        a, b = bit(row["my_choice"]), bit(row["opponent_choice"])
        payoff = 1 if (a == b) == (role == "seeker") else -1
        if row["my_payoff"] != payoff or row["round"] != i:
            raise ValueError("Invalid public history")
        hist.append([a, b, payoff])
    n = len(hist)
    if not 1 <= n < 50 or c["round"] != n + 1 or note["after"] != n:
        raise ValueError("Receipt must refer to the last revealed action")
    pred = note["forecast"]
    observed = None if pred is None else hist[-1][1]
    misses = note["consecutive_misses"]
    if (type(misses) is not int or not 0 <= misses <= n or note["revealed"] != observed
            or (misses > 0) != (pred is not None and bit(pred) != observed)):
        raise ValueError("Bad receipt")
    receipt = dict(after=n, forecast=pred, revealed=observed, consecutive_misses=misses)
    msg = dict(role=role, round=n+1, score=sum(x[2] for x in hist), history=hist, receipt=receipt)
    payload = dump(dict(model=MODEL, reasoning_effort="low", max_tokens=MAXOUT,
                        response_format=dict(type="json_object"),
                        messages=[dict(role="system", content=SYSTEM), dict(role="user", content=dump(msg))]))
    if len(payload.encode()) > MAX_INPUT_BYTES:
        raise ValueError("Unexpected body size")
    return payload


def parse(answer):
    result = json.loads(answer)
    if type(result) is not dict or set(result) != {"action"}:
        raise ValueError("Expected only an action")
    return bit(result["action"])
