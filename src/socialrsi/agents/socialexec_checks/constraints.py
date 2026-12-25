"""Visible constraints on a proposed correction. No simulator or opponent access."""
from __future__ import annotations

from collections import Counter
from itertools import combinations, product


def play_status(c, action):
    """Bound Hanabi playability using a superset of possible identities, not a hidden hand.

    A nonempty subset of colors x ranks permits a proof at either extreme. We deliberately
    avoid treating relative set sizes as probabilities. This test ignores card multiplicity,
    so 'uncertain' can include plays provable by a more expensive joint assignment.
    """
    if not isinstance(action, dict) or action.get("action_type") != "PLAY":
        return "other"
    cards = c.get("own_card_knowledge")
    fw = c.get("fireworks")
    slot = action.get("card_index")
    if not isinstance(fw, dict) or not isinstance(cards, list) or type(slot) is not int or not 0 <= slot < len(cards):
        return "unknown"
    knowledge = cards[slot]
    colors = knowledge.get("plausible_colors")
    ranks = knowledge.get("plausible_ranks")
    if not colors or not ranks or any(k not in fw for k in colors):
        return "unknown"
    base = c.get("rank_base", 0)
    outcomes = {rank == fw[color] + base for rank in ranks for color in colors}
    if outcomes == {False}:
        return "impossible"
    if outcomes == {True}:
        return "certain"
    return "uncertain"


def fits(allowed, capacities):
    """Hall's criterion with interchangeable copies. At most 31 nonempty slot subsets."""
    return all(sum(capacities[card] for card in set().union(*subset)) >= n
               for n in range(1, len(allowed) + 1) for subset in combinations(allowed, n))


def joint_status(c, move):
    """Check for a feasible playable hand and a feasible unplayable hand separately.

    Only card multiplicities and projected clues are used. No sampled identities,
    probability threshold, partner model, or assignment from the simulator is needed.
    """
    loose = play_status(c, move)
    if loose != "uncertain":
        return loose
    if not {"rank_copies", "partner_hand", "discard_pile", "deck_size"} <= c.keys():
        return "unknown"
    knowledge, fw, copies = c["own_card_knowledge"], c["fireworks"], c["rank_copies"]
    base = c.get("rank_base", 0)
    counts = Counter({(col, rank): count - int(rank < top + base) for col, top in fw.items()
                      for rank, count in enumerate(copies, base)})
    counts.subtract((a["color"], a["rank"]) for a in c["partner_hand"] + c["discard_pile"])
    if (not counts or min(counts.values()) < 0 or len(knowledge) > 5
            or sum(counts.values()) != len(knowledge) + c["deck_size"]):
        return "unknown"
    allowed = [{card for card in product(k.get("plausible_colors") or [], k.get("plausible_ranks") or [])
                if counts[card] > 0} for k in knowledge]
    target = move["card_index"]
    options = allowed[target]
    ok = []
    for playable in (True, False):
        allowed[target] = {(col, rank) for col, rank in options if (fw[col] + base == rank) == playable}
        ok.append(fits(allowed, counts))
    return {(True, False): "certain", (False, True): "impossible",
            (True, True): "uncertain", (False, False): "unknown"}[tuple(ok)]


def failure(c, move, mode="possible"):
    """A public feasibility check or a more conservative, opt-in certification requirement."""
    if mode not in ("possible", "certain", "joint", "raw"):
        raise ValueError("Unknown revision check")
    status = joint_status(c, move) if mode == "joint" else play_status(c, move)
    return rejection(status, mode)


def rejection(status, mode):
    if mode == "raw" or status in ("other", "certain"):
        return ""
    if status == "impossible":
        return "No plausible identity is playable. Check the next required rank for that color."
    if mode in ("certain", "joint"):
        return "The visible knowledge does not guarantee this play for every plausible identity."
    return ""
