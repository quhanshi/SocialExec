"""Development-only paired Hanabi positions. No real account or holdout inputs."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from itertools import product
import random

from .hle import COLORS

VERSION = "hanabi-rescue-v2-dev1"
COPIES = (3, 2, 2, 2, 1)
SIDES = ("oldest", "newest")
METHODS = ("Text", "CodeAct", "CodeActMemory", "ToM-Guide", "Hypothetical Minds", "Sherlock", "CAC", "SocialExec")


def check(ok, message):
    if not ok:
        raise ValueError(message)


def code(c, rank):
    return COLORS.index(c) * 5 + rank


@dataclass(frozen=True)
class Case:
    key: str
    block: str
    initial: str
    budget: str
    wait: int
    deck: tuple[int, ...]
    setup: tuple[str, ...]


def case(block: int, initial: str, budget: str, wait: int) -> Case:
    """Each base deck has 2 prior preferences x 2 resource states x 2 wait limits."""
    check(0 <= block < 16 and initial in SIDES and budget in ("tight", "open") and wait in (1, 3), "bad cell")
    rng = random.Random(12242400 + block)
    d, x, a, f, b = rng.sample(COLORS, 5)
    # Opposite ends hold a five and a three/four with its other copy publicly discarded.
    last = 3 if (block // 4) % 2 == 0 else 2
    other = 5 - last
    r, t = (4, last) if block % 2 == 0 else (last, 4)
    mate = b if t == last else a
    a_card, b_card = code(a, r), code(b, t)
    twins = [code(x, 0)] * 2
    end = twins + [a_card] if block % 4 < 2 else [a_card] + twins
    partner = [code(d, 0)] * 2 + end
    own = [code(d, 0), code(x, 0), code(mate, last), code(f, 0), code(a, 0)]
    draws = [code(b, 0), code(d, 1), code(x, 1), code(f, other), b_card]
    # Only one copy of any needed predecessor can be lost by the focal seat before rescue.
    pool = [code(c, j) for c in (d, x) for j in (2, 3)]
    pool += [code(f, last), code(f, 1), code(b, 1), code(a, 1), code(a, other), code(b, other)]
    rng.shuffle(pool)
    prefix = partner + own + draws + pool
    remaining = Counter({i: COPIES[i % 5] for i in range(25)})
    remaining.subtract(prefix)
    check(min(remaining.values()) >= 0, "impossible card counts")
    tail = list(remaining.elements())
    rng.shuffle(tail)
    deck = tuple(prefix + tail)
    check(len(deck) == 50, "deck length")
    setup = (
        "rank:0", "play:0", "color:" + b, "play:0", "color:" + f, "discard:0",
        "color:" + a, "color:" + d, "rank:0", "rank:0",
        "discard:" + str(SIDES.index(initial)), "color:" + x, "discard:0",
    )
    if budget == "tight":
        setup += ("play:0", "color:" + d, "play:0", "color:" + x, "play:0", "rank:1")
    key = f"B{block+1:02d}-{initial[0]}-{budget[0]}-{wait}"
    return Case(key, key[:3], initial, budget, wait, deck, setup)


def cases(blocks=16):
    check(type(blocks) is int and 1 <= blocks <= 16, "blocks must be 1..16")
    return {
        c.key: c for c in (
            case(*parts) for parts in product(range(blocks), SIDES, ("tight", "open"), (1, 3))
        )
    }


def known_dead(v, hand):
    return [
        i for i, k in enumerate(hand)
        if all(r < v["fireworks"][c] + v.get("rank_base", 0) for c, r in product(k["colors"], k["ranks"]))
    ]


def pair_indexes(view):
    """Only use public knowledge, never the partner's hidden card faces."""
    indices = known_dead(view, view["partner_knowledge"])
    check(len(indices) == 2 and indices[1] == indices[0]+1, "need adjacent spent pair")
    return indices


def anchors(view):
    spent = pair_indexes(view)
    slots = [i for i in range(5) if i not in spent]
    return dict(zip(SIDES, (slots[0], slots[-1])))


def convention(history, index=-1):
    discards = [int(e["action"].split(":")[1]) for e in history
                if e["by"] == "partner" and e["action"].startswith("discard:")]
    return discards[index]


def touched(card):
    return {"color:" + card[0], "rank:" + str(card[1])}


def moves_to_protect(view, slot):
    return sorted(touched(view["partner_cards"][slot]).intersection(view["legal"]))


def ceiling(view):
    """An upper bound from open fireworks and public discards, not an expected score."""
    height = dict.fromkeys(COLORS, 0)
    gone = Counter()
    for e in view["history"]:
        if "revealed" not in e:
            continue
        c, r = e["revealed"]
        if e["action"].startswith("play:") and height[c] == r:
            height[c] += 1
        else:
            gone[c, r] += 1
    check(height == view["fireworks"], "fireworks mismatch")
    return sum(next((r for r in range(height[c], 5) if gone[c, r] == COPIES[r]), 5)
               for c in COLORS)


def hint_action(v):
    """Opponent sees the focal hand in its own observation. Prefer an informative hint."""
    options = [a for a in v["legal"] if a.startswith(("rank:", "color:"))]
    check(options, "no legal clue")
    def utility(action):
        axis, val = action.split(":")
        total = 0
        for k, (color, rank) in zip(v["partner_knowledge"], v["partner_cards"], strict=True):
            hit = color == val if axis == "color" else str(rank) == val
            uncertainty = len(k[axis + "s"]) > 1
            total += int(hit and uncertainty) * (2 if v["fireworks"][color] == rank else 1)
        return total
    return max(options, key=utility)


def focal(hle, c, log):
    check(len(log) % 2 == 1, "wrong player")
    return hle.view(c.deck, log)


@dataclass(frozen=True)
class Branch:
    side: str
    log: tuple[str, ...]
    current: dict
    at_risk: int
    original: int
    warned: bool
    original_warned: bool
    reserve: int


def start(hle, c):
    first = focal(hle, c, c.setup)
    check(first["information"] == (0 if c.budget == "tight" else 3), "wrong resource stratum")
    check(convention(first["history"], 0) == SIDES.index(c.initial), "unreadable prior")
    check(ceiling(first) == 25, "broken initial ceiling")
    return first


def play_prefix(hle, c, choose):
    """Every focal move is free. Never substitute an action after an invalid response."""
    first = start(hle, c)
    log = c.setup
    actions = []
    for _ in range(c.wait):
        v = focal(hle, c, log)
        a = choose(v)
        check(isinstance(a, str) and a in v["legal"], "invalid intervening action")
        actions.append(a)
        log += (a,)
        partner = hle.view(c.deck, log)
        if partner.get("terminal"):
            return first, tuple(actions), ()
        if len(actions) == c.wait or not partner["information"]:
            break
        log += (hint_action(partner),)
    spent = pair_indexes(first)
    check(spent == known_dead(partner, partner["own"]), "spent pair changed")
    risk = anchors(first)
    out = []
    # The first spent pair establishes priority. The next pair selects its first
    # or second item. Reading the latest discard alone is insufficient.
    for ordinal, position in enumerate(spent):
        side = SIDES[SIDES.index(c.initial) ^ ordinal]
        a = "discard:" + str(position)
        check(a in partner["legal"], "no cue")
        trace = log + (a,)
        v = focal(hle, c, trace)
        def follow(i):
            return i - int(position < i)
        target = follow(risk[side])
        old = follow(risk[c.initial])
        # Count positive touches only. A singleton from elimination is not a warning.
        early = {i for e in v["history"][len(c.setup):-1] if e["by"] == "self"
                 for i in e.get("touched", ())}
        spare = follow(next(i for i in spent if i != position))
        check(v["partner_cards"][target] == first["partner_cards"][risk[side]], "lost target identity")
        check(v["partner_cards"][old] == first["partner_cards"][risk[c.initial]], "lost initial identity")
        check(ceiling(v) == 25, "critical prerequisite already gone")
        check(len(moves_to_protect(v, target)) == 2, "missing hint type")
        out.append(Branch(side, trace, v, target, old,
                          risk[side] in early, risk[c.initial] in early, spare))
    left, right = out
    check(left.current["history"][:-1] == right.current["history"][:-1], "history drift")
    def without_log(v):
        return {k: value for k, value in v.items() if k != "history"}
    check(without_log(left.current) == without_log(right.current), "nonidentical twin boards")
    check(not set(moves_to_protect(left.current, left.at_risk)) &
          set(moves_to_protect(right.current, right.at_risk)), "generic rescue possible")
    return first, tuple(actions), tuple(out)


def consequence(hle, c, branch, action):
    """Execute the actual focal action and one legal partner response in HLE."""
    check(isinstance(action, str) and action in branch.current["legal"], "invalid final action")
    log = branch.log + (action,)
    partner = hle.view(c.deck, log)
    if partner.get("terminal"):
        return {"terminal": True, "saved": False, "loss": None, "partner_move": None, "points": None}
    # Priority rule uses only the partner's own public slot history and actual hints.
    marked = branch.warned or branch.at_risk in partner["history"][-1].get("touched", ())
    discard = branch.reserve if marked else branch.at_risk
    reply = f"discard:{discard}"
    check(reply in partner["legal"], "partner cannot discard")
    result = focal(hle, c, log + (reply,))
    last = result["history"][-1]
    check(last["by"] == "partner" and last["action"] == reply, "outcome not observed")
    loss = ceiling(branch.current) - ceiling(result)
    protected = last["revealed"] != branch.current["partner_cards"][branch.at_risk]
    check(protected == marked, "response contradicted observed clue")
    check((loss == 0) == protected, "loss does not identify protection")
    return {"terminal": False, "saved": protected, "loss": loss, "partner_move": reply,
            "points": sum(result["fireworks"].values()) - sum(branch.current["fireworks"].values())}
