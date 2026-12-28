"""Compare the effects of legal clues with the actor's own plan. No evaluator inputs."""
from __future__ import annotations

import json

from socialrsi.experiments.socialexec_loop import prompt
from socialrsi.experiments.socialexec_loop.plan import dump, require
from socialrsi.experiments.socialexec_skill import protocol

NAME = "Compare"
GUIDE = """
Make a private evidence-first check on your pending plan. Reconstruct the partner's prior
behavior from their earlier actions. Interpret the latest event independently under any public
conventions. For identical cards, distinguish which copy left (position among copies just BEFORE
the event, not its absolute slot). Decide what the partner is now likely to do and which card,
if any, currently needs protection BEFORE considering the old proposed moves. A legal old move
may no longer serve your goal. If the target changed, recompute a way to protect the current one.
Compare the actual effects of the base move and alternatives with your current goal. The table
covers ALL legal hints, even unrelated ones. 'run' executes a rule, not your private intent.
Use only the usual decision JSON. Do not report these checks."""


def effects(observation):
    """Only public cards and prior workspace records, in player-facing rank units."""
    memory = observation.get("commitment")
    if not memory:
        return None
    originals = {v["original"]: v for v in memory["original_slots"]}
    removed = []
    pending = set(originals)
    for e in memory["events"]:
        if e["event"] not in ("PLAY", "DISCARD") or e["original"] is None:
            continue
        old = e["original"]
        card = originals[old]["card"]
        copies = sorted(i for i in pending if originals[i]["card"] == card)
        removed.append(dict(id=e["id"], event=e["event"], original=old, card=card,
                            matching_originals_before=copies, ordinal_from_oldest=copies.index(old) + 1))
        pending.remove(old)
    if not removed:
        return None
    state = observation["state"]
    slots = {v["current"]: i for i, v in originals.items() if v["current"] is not None}
    require(set(slots.values()) == pending, "unaccounted removal")
    hints = []
    for move in state["legal_moves"]:
        if move["action_type"] not in ("REVEAL_COLOR", "REVEAL_RANK"):
            continue
        attr = "rank" if "rank" in move else "color"
        hits = [s for s, card in enumerate(state["partner_hand"]) if card[attr] == move[attr]]
        require(hits, "empty hint")
        hints.append(dict(hint={attr: move[attr]}, touches_current=hits,
                          touches_original=[slots[s] for s in hits if s in slots]))
    discards = [e["move"]["card_index"] for e in observation["history"]
                if e["player"] != state["seat"] and e["move"]["action_type"] == "DISCARD"]
    return dict(partner_discard_slots_in_order=discards, removals=removed, legal_hints=hints)


def prepare(messages):
    u = json.loads(messages[1]["content"])
    table = effects(u)
    if not table:
        return False
    prompt.public_only(table)
    u["comparison"] = table
    content = dump(u)
    require(not protocol.BAD.search(content), "invalid comparison content")
    messages[0]["content"] += "\n" + GUIDE
    messages[1]["content"] = content
    return True
