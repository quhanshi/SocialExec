"""Lossless receipt test on recorded, simultaneous, unconditioned Hanabi slot queries."""
from collections import Counter, defaultdict
from copy import deepcopy
from itertools import product
import json


def size(value):
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode())


def group_receipts(turn, combined=None):
    calls = turn["call_records"]
    entries = turn["audit"].get("domain_audit", [])
    if (len(entries) < 2 or sum(c["finish_reason"] == "tool_calls" for c in calls) != 1
            or len(entries) != turn["budget"]["tool_calls"]
            or not all(e["ok"] and e["result_delivered"] and set(e["args"]) == {"slot"} for e in entries)):
        return None
    replies = [{"ok": True, "evidence": e["evidence"]} for e in entries]
    shared = {k: entries[0]["evidence"][k] for k in ("unseen_by_rank", "playable")}
    groups = defaultdict(list)
    order = []
    for e in entries:
        slot = e["args"]["slot"]
        order.append(slot)
        groups[tuple(e["evidence"]["probability"].items())].append(slot)
    compact = dict(ok=True, evidence={**shared, "order": order,
                   "groups": [{"slots": slots, "probability": dict(q)} for q, slots in groups.items()]})
    base = deepcopy(compact["evidence"])
    slots = base.pop("order")
    lookup = {slot: g["probability"] for g in base.pop("groups") for slot in g["slots"]}
    restored = [dict(ok=True, evidence={**base, "slot": s, "probability": lookup[s]}) for s in slots]
    if restored != replies:
        raise ValueError("Lossy slot grouping")
    metrics = dict(slots=len(order), unique_distributions=len(groups),
                   receipt_bytes=sum(map(size, replies)), grouped_bytes=size(compact))
    if combined is not None:
        # Match the full hand, including any negative hint constraints. No slot
        # order list is needed in the API because the caller knows its own order.
        expected = {k: v for k, v in compact["evidence"].items() if k != "order"}
        if combined != expected:
            raise ValueError("New all_slots result does not match historical queries")
        metrics["all_slots_bytes"] = size(dict(ok=True, evidence=combined))
    return metrics


def verify_hand(params, entries):
    """Independent exact reference. Count sequences of physical draws, not just identities."""
    colors, copies = params["fireworks"], params["rank_copies"]
    deck = Counter(f"{color}{rank}" for color in colors for rank, n in enumerate(copies) for _ in range(n))
    deck.subtract(f"{color}{rank}" for color, top in colors.items() for rank in range(top))
    deck.subtract(f"{c['color']}{c['rank']}" for c in params["discard_pile"] + params["partner_hand"])
    allowed = [[f"{c}{r}" for c, r in product(k["plausible_colors"], k["plausible_ranks"])]
               for k in params["own_card_knowledge"]]
    hits = [Counter() for _ in allowed]

    def visit(i, paths):
        if i == len(allowed):
            return paths
        total = 0
        for label in allowed[i]:
            count = deck[label]
            if count > 0:
                deck[label] -= 1
                ways = visit(i + 1, paths * count)
                deck[label] += 1
                hits[i][label] += ways
                total += ways
        return total

    total = visit(0, 1)
    if not total:
        raise ValueError("No admissible hands")
    playable = [sum(h[f"{color}{top}"] for color, top in colors.items()) / total for h in hits]
    for e in entries:
        q = e["evidence"]
        expected = {k: v / total for k, v in hits[q["slot"]].items() if v}
        if (expected.keys() != q["probability"].keys()
                or any(abs(v - q["probability"][k]) > 1e-8 for k, v in expected.items())
                or any(abs(v - p) > 1e-8 for v, p in zip(playable, q["playable"], strict=True))):
            raise ValueError("Hand probabilities differ from enumeration")
