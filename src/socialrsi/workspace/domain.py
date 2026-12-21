"""Bounded queries over a single native seat projection. No engine or guest state."""
from collections import Counter
from functools import lru_cache
from itertools import islice, product
from math import prod
from pathlib import Path
from runpy import run_path

# The shipped w package initializes /work on import. Load just its pure math,
# once, from the fixed source tree. Never accept a filename from a request.
POOL_SOURCE = Path(__file__).with_name("shell_lib") / "w" / "pool.py"
_pool = run_path(str(POOL_SOURCE))
PROTOCOL = "visible_domain_v1"


def _integer(lo, hi):
    return {"type": "integer", "minimum": lo, "maximum": hi}


def _array(items, lo, hi):
    return {"type": "array", "items": items, "minItems": lo, "maxItems": hi}


def _tool(description, **fields):
    return {"name": "domain", "description": description, "input_schema": {
        "type": "object", "properties": fields, "additionalProperties": False}}


TOOLS = {
    "ct": _tool(
        "Own path and utility before action fees for 1-8 holdings (your five chip totals). "
        "Or omit holdings for 24 allocations from offset in lexicographic order. No acceptance estimate.",
        holdings=_array(_array(_integer(0, 8), 5, 5), 1, 8), offset=_integer(0, 9999)),
    "hanabi": _tool(
        "Unseen counts and own playability under uniform draws without replacement given all slot constraints. "
        "Identity probabilities: all_slots=true groups slots with equal distributions, or use slot for one. "
        "Optional hypothetical hint to you (color or zero-based rank "
        "as string) requires all matching indices in touched. All indices start at 0.",
        slot=_integer(0, 4), all_slots={"type": "boolean"}, hint={"type": "string", "enum": list("RYGWB01234")},
        touched=_array(_integer(0, 4), 1, 5)),
    "rhs": _tool(
        "Count historical opponent choices [0,1] grouped by field lag rounds earlier (default opponent_choice, 1). "
        "Optional last N target rounds. Only revealed rows.",
        field={"type": "string", "enum": ["opponent_choice", "my_choice", "my_payoff"]},
        lag=_integer(1, 49), last=_integer(1, 50)),
}


def _validate(value, spec):
    if spec["type"] == "boolean":
        return type(value) is bool
    if spec["type"] == "integer":
        return type(value) is int and spec["minimum"] <= value <= spec["maximum"]
    if spec["type"] == "array":
        return (type(value) is list and spec["minItems"] <= len(value) <= spec["maxItems"]
                and all(_validate(item, spec["items"]) for item in value))
    return type(value) is str and value in spec["enum"]


def query(benchmark, parameters, args):
    """The caller supplies shell_projection()['parameters'], never the full state."""
    schema = TOOLS[benchmark]["input_schema"]["properties"]
    if type(args) is not dict or any(k not in schema or not _validate(v, schema[k]) for k, v in args.items()):
        raise ValueError("Invalid domain arguments. Check names, types and bounds.")
    return {"ct": _ct, "rhs": _rhs, "hanabi": _hanabi}[benchmark](parameters, **args)


def _rhs(c, field="opponent_choice", lag=1, last=50):
    history = c["round_history"]
    counts = {v: [0, 0] for v in ((-1, 1) if field == "my_payoff" else (0, 1))}
    for i in range(max(lag, len(history) - last), len(history)):
        counts[history[i - lag][field]][history[i]["opponent_choice"]] += 1
    return {"field": field, "lag": lag, "opponent_counts": counts,
            "latest_condition": history[-lag][field] if len(history) >= lag else None}


def _ct(c, holdings=None, offset=None):
    board, rules, bounds = c["board"], c["rules"], c["total_chip_pool"]
    start, goal = tuple(rules["start"]), tuple(c["own_goal"])

    def distance(pos):
        return abs(pos[0] - goal[0]) + abs(pos[1] - goal[1])

    @lru_cache(None)
    def path(pos, chips):
        # Each edge consumes a chip. Stopping at any square is legal.
        best = ((distance(start) - distance(pos)) * rules["net_step_points"]
                + sum(chips) * rules["unused_chip_points"] + (pos == goal) * rules["goal_bonus"])
        route = ()
        for dr, dc in ((-1, 0), (0, -1), (0, 1), (1, 0)):
            r, col = pos[0] + dr, pos[1] + dc
            if 0 <= r < len(board) and 0 <= col < len(board[r]):
                color = board[r][col]
                if chips[color]:
                    left = list(chips)
                    left[color] -= 1
                    score, tail = path((r, col), tuple(left))
                    if score > best:
                        best, route = score, ((r, col), *tail)
        return best, route

    if holdings is None:
        offset = offset or 0
        total = prod(n + 1 for n in bounds)
        page = islice(_pool["allocations"](bounds), offset, offset + 24)
        return {"count": total, "offset": offset, "holdings_and_utility": [[h, path(start, h)[0]] for h in page]}
    if offset is not None or any(any(n > b for n, b in zip(h, bounds, strict=True)) for h in holdings):
        raise ValueError("Use offset alone or holdings within the pool.")
    rows = []
    for h in holdings:
        utility, route = path(start, tuple(h))
        rows.append({"holding": h, "utility": utility, "gain": utility - c["own_initial_utility"],
                     "entered": route})
    return {"rows": rows}


def _hanabi(c, slot=None, hint=None, touched=None, all_slots=False):
    if slot is not None and all_slots:
        raise ValueError("Choose either slot or all_slots.")
    knowledge = c["own_card_knowledge"]
    fireworks, copies = c["fireworks"], c["rank_copies"]
    counts = Counter({(color, r): n - (r < top)
                      for color, top in fireworks.items() for r, n in enumerate(copies)})
    counts.subtract((card["color"], card["rank"]) for card in (*c["discard_pile"], *c["partner_hand"]))
    if min(counts.values()) < 0 or sum(counts.values()) != c["deck_size"] + len(knowledge):
        raise ValueError("Inconsistent visible counts")
    if (hint is None) != (touched is None) or (touched and len(set(touched)) != len(touched)):
        raise ValueError("A hint requires the complete list of distinct touched slots.")
    if any(i >= len(knowledge) for i in (touched or [])) or (slot is not None and slot >= len(knowledge)):
        raise ValueError("Slot outside current hand.")
    allowed = []
    for i, k in enumerate(knowledge):
        allowed.append([(color, rank) for color, rank in product(k["plausible_colors"], k["plausible_ranks"])
                        if hint is None or ((hint in (color, str(rank))) == (i in touched))])
    probs = _pool["marginals"](counts, allowed)
    result = {"unseen_by_rank": {color: [counts[color, r] for r in range(len(copies))] for color in fireworks},
              "playable": [round(sum(p for (color, r), p in row.items() if fireworks[color] == r), 8)
                           for row in probs]}
    def distribution(row):
        return {f"{color}{r}": round(p, 8) for (color, r), p in row.items()}

    if all_slots:
        # Share only identical reported distributions, retaining the actual slot indices.
        groups = {}
        for i, row in enumerate(probs):
            key = tuple(distribution(row).items())
            groups.setdefault(key, []).append(i)
        result["groups"] = [{"slots": slots, "probability": dict(key)} for key, slots in groups.items()]
    elif slot is not None:
        result["slot"] = slot
        result["probability"] = distribution(probs[slot])
    return result
