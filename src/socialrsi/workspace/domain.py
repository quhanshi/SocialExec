"""Bounded queries over a single native seat projection. No engine or guest state."""
from collections import Counter
from copy import deepcopy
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

# Keep the original schema and result stable for all published controls.
HANABI_EVIDENCE_TOOL = _tool(
    TOOLS["hanabi"]["description"] + " critical_discard is the chance a discard loses the last unplayed "
    "copy. critical_misplay is the chance a play fails AND loses that copy. "
    "Use hints=true for the direct effects of legal clues to your partner (no predicted behavior).",
    **TOOLS["hanabi"]["input_schema"]["properties"], hints={"type": "boolean"})


def tool_for(benchmark, parameters, *, evidence=False):
    """Choose the hint alphabet explicitly. Ranks 1..4 are ambiguous without a schema."""
    tool = HANABI_EVIDENCE_TOOL if evidence else TOOLS[benchmark]
    if benchmark != "hanabi" or not parameters.get("rank_base"):
        return tool
    result = deepcopy(tool)
    result["description"] = result["description"].replace("zero-based rank", "card rank 1..5").replace(
        "All indices start at 0.", "Slots start at 0. Rank arrays are in face order 1..5.")
    result["input_schema"]["properties"]["hint"]["enum"] = list("RYGWB12345")
    return result


def _validate(value, spec):
    if spec["type"] == "boolean":
        return type(value) is bool
    if spec["type"] == "integer":
        return type(value) is int and spec["minimum"] <= value <= spec["maximum"]
    if spec["type"] == "array":
        return (type(value) is list and spec["minItems"] <= len(value) <= spec["maxItems"]
                and all(_validate(item, spec["items"]) for item in value))
    return type(value) is str and value in spec["enum"]


def _check_args(tool, args):
    schema = tool["input_schema"]["properties"]
    if type(args) is not dict or any(k not in schema or not _validate(v, schema[k]) for k, v in args.items()):
        raise ValueError("Invalid domain arguments. Check names, types and bounds.")


def query(benchmark, parameters, args):
    """The caller supplies shell_projection()['parameters'], never the full state."""
    _check_args(tool_for(benchmark, parameters), args)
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


def _hanabi(c, slot=None, hint=None, touched=None, all_slots=False, *, critical=False):
    if slot is not None and all_slots:
        raise ValueError("Choose either slot or all_slots.")
    knowledge = c["own_card_knowledge"]
    fireworks, copies = c["fireworks"], c["rank_copies"]
    base = c.get("rank_base", 0)
    counts = Counter({(color, r): n - (r < top + base)
                      for color, top in fireworks.items() for r, n in enumerate(copies, base)})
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
    result = {"unseen_by_rank": {color: [counts[color, r+base] for r in range(len(copies))] for color in fireworks},
              "playable": [round(sum(p for (color, r), p in row.items() if fireworks[color] + base == r), 8)
                           for row in probs]}
    if critical:
        # The native metric counts all surviving copies, including partner cards.
        # A failed play loses a card only when it is not currently playable.
        discarded = Counter((card["color"], card["rank"]) for card in c["discard_pile"])
        last = {(color, rank) for color, rank in counts
                if rank >= fireworks[color] + base and copies[rank-base] - discarded[color, rank] == 1}
        for key, labels in (("critical_discard", last),
                            ("critical_misplay", {(c, r) for c, r in last if r != fireworks[c] + base})):
            result[key] = [round(sum(p for card, p in row.items() if card in labels), 8) for row in probs]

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


def _partner_hints(c):
    """Apply positive and negative direct HLE clues to the visible partner slots.

    This is deliberately limited to clue constraints. The partner can also see
    our hand, which is unavailable to us. Never reconstruct their private view.
    """
    hand = [(card["color"], card["rank"]) for card in c["partner_hand"]]
    prior = [set(product(k["plausible_colors"], k["plausible_ranks"])) for k in c["partner_card_knowledge"]]
    if len(prior) != len(hand) or any(card not in prior[i] for i, card in enumerate(hand)):
        raise ValueError("Inconsistent visible partner knowledge.")

    def playable(card):
        return c["fireworks"][card[0]] + c.get("rank_base", 0) == card[1]

    guaranteed = [i for i, labels in enumerate(prior) if all(map(playable, labels))]
    hints = []
    for move in c["legal_moves"]:
        kind = move["action_type"]
        if kind not in ("REVEAL_COLOR", "REVEAL_RANK"):
            continue
        axis, value = (0, move["color"]) if kind == "REVEAL_COLOR" else (1, move["rank"])
        touched = [i for i, card in enumerate(hand) if card[axis] == value]
        if not touched or move.get("target_offset", 1) != 1:
            raise ValueError("Inconsistent legal partner hint.")
        after = [{card for card in labels if (card[axis] == value) == (i in touched)}
                 for i, labels in enumerate(prior)]
        hints.append(dict(hint=str(value), touched=touched,
                          changed=[i for i, labels in enumerate(after) if labels != prior[i]],
                          new_playable=[i for i, labels in enumerate(after)
                                        if i not in guaranteed and all(map(playable, labels))]))
    return dict(partner_playable=[i for i, card in enumerate(hand) if playable(card)],
                partner_clue_playable=guaranteed, hints=hints)


def hanabi_evidence(parameters, args):
    """Opt-in domain tool for both D and SD. All input comes from the focal seat."""
    _check_args(tool_for("hanabi", parameters, evidence=True), args)
    options = dict(args)
    outgoing = options.pop("hints", False)
    result = _hanabi(parameters, **options, critical=True)
    if outgoing:
        result.update(_partner_hints(parameters))
    return result


def hanabi_preview(parameters):
    """Compact per-slot risks and clue consequences, with no recommended action."""
    evidence = hanabi_evidence(parameters, {"hints": True})
    evidence.pop("unseen_by_rank")
    lines = [
        "Private Hanabi calculation. Own slots from 0, uniform unseen draws given clues.",
        f"P(play succeeds) {evidence['playable']}",
        f"P(lose last unplayed copy) by discard {evidence['critical_discard']} "
        f"or failed play {evidence['critical_misplay']}",
    ]
    if evidence["hints"]:
        lines.append(f"Partner playable slots {evidence['partner_playable']}. "
                     f"Guaranteed by clues alone {evidence['partner_clue_playable']}.")
        units = "1..5" if parameters.get("rank_base") else "from 0"
        lines.append(f"Legal hints (color or rank {units}): touched / narrowed / newly guaranteed playable. "
                     "Partner response unknown.")
        lines.append(" | ".join(f"{h['hint']} {h['touched']}/{h['changed']}/{h['new_playable']}"
                                for h in evidence["hints"]))
    return dict(text="\n".join(lines), **evidence)
