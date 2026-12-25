"""Public observable events and applicability. No access to environment or scorer."""
import json
from loop_evidence import compare


def same(a, b):
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def valid(b, s, m):
    if type(m) is not dict:
        return False
    if b == "hanabi":
        return any(same(m, legal) for legal in s["legal_moves"])
    action = m.get("action")
    if b == "rhs":
        return set(m) == {"action"} and type(action) is int and action in (0, 1)
    if action == "propose":
        offer = m.get("offer")
        return (set(m) == {"action", "offer"} and type(offer) is list and len(offer) == 5 and
                all(type(v) is int and 0 <= v <= hi for v, hi in zip(offer, s["total_chip_pool"])))
    return set(m) == {"action"} and (action == "withdraw" or (action == "accept" and s["can_accept"]))


def group(b, m):
    if b == "hanabi":
        return m["action_type"]
    return m["action"]


def applicable(b, m, actual):
    return b == "rhs" or (same(m, actual) and (b != "ct" or m["action"] == "propose"))


def outcome(b, rows):
    if b == "rhs":
        return rows[0]["opponent_choice"] if rows else None
    if len(rows) < 2:
        return None
    if b == "ct":
        return int(rows[1]["action"] == "accept") if rows[0]["action"] == "propose" else None
    return int(rows[1]["move"]["action_type"] == "PLAY")


def evidence(b, h, seat):
    if b == "rhs":
        # Conditional on our LAST action. This round's simultaneous choice is not revealed yet.
        pairs = [(a["my_choice"], z["opponent_choice"]) for a, z in zip(h, h[1:])]
        lag = h[-1]["my_choice"] if h else 0
        view = compare(pairs, lag)
        return {"lag": lag if h else None, **{k: round(v, 5) if type(v) is float else v
                                              for k, v in view.items()}}
    groups = {}
    for a, z in zip(h, h[1:]):
        if a["player"] != seat or z["player"] == seat:
            continue
        y = outcome(b, [a, z])
        if y is not None:
            key = group(b, a["move"] if b == "hanabi" else a)
            row = groups.setdefault(key, [0, 0])
            row[0] += 1
            row[1] += y
    return groups


def probability(b, stats, move, e):
    if b == "rhs":
        # P03 exposes a point forecast with a historical success score, not ground truth.
        pred = e.get("pred")
        if pred is None:
            return 0.5
        conf = e.get("score", 0.6)
        return round(conf if pred else 1 - conf, 6)
    n, yes = stats.get(group(b, move), [0, 0])
    return (yes + 1) / (n + 2)
