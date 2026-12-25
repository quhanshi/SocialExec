"""Hanabi card constraints. Count deals compatible with the acting seat's visible information."""
from collections import Counter


def unseen(state):
    copies = state["rank_copies"]
    fireworks = state["fireworks"]
    remaining = Counter({(c, r): n - int(r < h)
                         for c, h in fireworks.items() for r, n in enumerate(copies)})
    for group in ("discard_pile", "partner_hand"):
        remaining.subtract((x["color"], x["rank"]) for x in state[group])
    if min(remaining.values(), default=0) < 0:
        raise ValueError("inconsistent public card counts")
    if sum(remaining.values()) != len(state["own_card_knowledge"]) + state["deck_size"]:
        raise ValueError("hidden-card count mismatch")
    return list(remaining.elements())


def _ways(prev, accepts):
    """Assign this physical copy to at most one additional compatible slot."""
    new = prev.copy()
    for mask, n in enumerate(prev):
        if not n:
            continue
        bits = accepts & ~mask
        while bits:
            bit = bits & -bits
            new[mask | bit] += n
            bits -= bit
    return new


def marginals(physical, knows):
    """Exact integer counts. Copies are distinct, hand slots are ordered, draws are without replacement.

    Forward and backward tables index subsets of assigned slots. Forcing one copy in a slot
    leaves disjoint slot subsets to its left and right. The other cards can stay in the deck.
    """
    n = len(knows)
    full = (1 << n) - 1
    allowed = [sum(1 << i for i,k in enumerate(knows)
                   if c in k["plausible_colors"] and r in k["plausible_ranks"]) for c,r in physical]
    seed = [1] + [0] * full
    left = [seed]
    for mask in allowed:
        left.append(_ways(left[-1], mask))
    total = left[-1][full]
    if not total:
        raise ValueError("impossible card knowledge")
    counts = [Counter() for _ in knows]
    right = seed
    for j in range(len(physical)-1, -1, -1):
        mask = allowed[j]
        for i, out in enumerate(counts):
            if not mask & (1 << i):
                continue
            other = full ^ (1 << i)
            subset = other
            ways = 0
            while True:
                ways += left[j][subset] * right[other ^ subset]
                if not subset:
                    break
                subset = (subset-1) & other
            if ways:
                out[physical[j]] += ways
        right = _ways(right, mask)
    if any(sum(slot.values()) != total for slot in counts):
        raise ArithmeticError("incomplete marginal")
    return total, counts


def hand(state):
    total, counts = marginals(unseen(state), state["own_card_knowledge"])
    fire = state["fireworks"]
    successes = [{c:n for (c,r),n in slot.items() if r == fire[c]} for slot in counts]
    return total, successes


def partner_options(state, move):
    """Apply both positive and negative parts of a contemplated hint to partner knowledge."""
    action = move["action_type"]
    value = {"REVEAL_COLOR":"color", "REVEAL_RANK":"rank"}.get(action)
    result = []
    for card,k in zip(state["partner_hand"], state["partner_card_knowledge"], strict=True):
        choices = [(c,r) for c in k["plausible_colors"] for r in k["plausible_ranks"]]
        if value:
            hit = card[value] == move[value]
            choices = [(c,r) for c,r in choices if ((c if value=="color" else r) == move[value]) == hit]
        if not choices:
            raise ValueError("inconsistent partner clues")
        result.append(choices)
    return result


def contexts(state, move, total, successes):
    """Return the possible public fireworks and their mass *before* acting, conditional on a reply."""
    fire = state["fireworks"]
    if move["action_type"] != "PLAY":
        return [(fire, 1.0)]
    good = successes[move["card_index"]]
    mass = []
    if state["life_tokens"] > 1 and sum(good.values()) < total:
        mass.append((fire,total-sum(good.values())))
    if sum(fire.values())+1 < len(fire)*len(state["rank_copies"]):
        for c,n in good.items():
            mass.append(({**fire,c:fire[c]+1},n))
    denom = sum(n for _,n in mass)
    return [(f,n/denom) for f,n in mass]


def certainty(options, fire):
    """Fraction of plausible types currently playable in the partner's most constrained play."""
    return max((sum(r==fire[c] for c,r in group)/len(group) for group in options),default=0.0)
