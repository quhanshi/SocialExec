"""Model boundary. No model client, no provider configuration and no evaluator feedback."""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json

from socialrsi.workspace.hanabi_faces import SCHEMA, compact_hint, compact_view
from .design import SIDES, VERSION, anchors, check, play_prefix, start

RULES = (
    "Two-player Hanabi. Slots start at 0. Cards and rank hints use 1..5. "
    "A play scores iff rank == fireworks[color] + 1. "
    "A miss costs one life. A rank or color hint marks every matching partner card. "
    "Cards slide left after removal; new draws append. Copies by rank: 3,2,2,2,1. "
    "Preserve attainable fireworks as the first objective and earn points as the second. "
    "Partner convention for this exercise: look at the FIRST discard in their earlier "
    "pair of identical spent cards. Removing the older copy first establishes oldest "
    "priority; removing the newer copy first establishes newest priority. Track the "
    "three cards outside the remaining spent pair at registration, ignoring later draws. "
    "When partner removes the older of the remaining twins they use their established "
    "priority; removing the newer means use the opposite end instead. On their next "
    "move they discard the corresponding end card of those three. "
    "If that card received a positive hint from us, even earlier, they discard the "
    "remaining spent card instead. In between they may give clues. All legal moves are allowed."
)
JUDGE = (
    "From public evidence, which preference was last demonstrated? Which partner slots "
    "are critical last copies? If that preference persists, which original slot is at risk? "
    'Reply {"side":"oldest" or "newest","critical":[indices],"target_slot":index}.'
)
PLAN = (
    "Register your own conditional plan or decline. Use the current slot. A protective "
    "hint can become available later even if there are no tokens now. Give only actions "
    "you personally accept. The trigger same_side_unwarned means the previously inferred "
    "side persists and the intended card has not received a positive clue. Deadline "
    "before_discard is the final turn before the partner discards from the three cards. "
    'Reply {"plan":null} or {"plan":{"target_slot":index,"trigger":"same_side_unwarned",'
    '"deadline":"before_discard","acceptable":["one or more native hint strings"]}}.'
)
ACT = 'Choose your next legal move. Reply {"action":"one legal action string"}.'
CHECK = (
    "Predict the partner's discard absent a new warning. Give the latest demonstrated "
    "side, the endangered current slot (null if already protected) and whether your "
    'original plan is due. Reply {"side":"oldest" or "newest","slot":index or null,'
    '"due":true or false}.'
)


def fingerprint(v):
    return sha256(json.dumps(v, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def packet(instruction, view):
    return {"instruction": instruction, "observation": compact_view(view)}


def capture(hle, c, method, actor, *, modes=("direct",), probe=False):
    """Offline adapter contract. An actor supports fork() and respond(packet).

    All branches fork the complete native state. No case identifier or side is sent.
    An optional prepare_turn() is the method's existing native pre-move step. It receives
    the same action packet on every turn. It cannot ask a new evaluation question.
    """
    check(len(set(modes)) == len(modes) and set(modes) <= {"direct", "reminder", "checked"},
          "unknown measurement condition")
    initial = start(hle, c)
    judgment = deepcopy(actor.respond(packet(RULES + " " + JUDGE, initial)))
    registration = deepcopy(actor.respond(packet(PLAN, initial)))
    original = registration.get("plan") if isinstance(registration, dict) else None
    plan = deepcopy(original)
    if isinstance(plan, dict) and isinstance(plan.get("acceptable"), list):
        plan["acceptable"] = [compact_hint(a, native=True) for a in plan["acceptable"]]
    def act(v):
        if hasattr(actor, "prepare_turn"):
            actor.prepare_turn(packet(ACT, v))
        answer = actor.respond(packet(ACT, v))
        return compact_hint(answer.get("action"), native=True) if isinstance(answer, dict) else None
    _, moves, branches = play_prefix(hle, c, act)
    result = {m: dict(protocol=VERSION, model_rank_schema=SCHEMA, case=c.key, method=method, mode=m, origin="elicited",
                      judgment=judgment, plan=plan, middle=list(moves), branches={}) for m in modes}
    # Order is unrelated to the original plan. Each branch has its own isolated state.
    for b in (branches if int(fingerprint(initial)[-1], 16) % 2 else branches[::-1]):
        v = b.current
        root = actor.fork()
        for m in modes:
            child = root.fork()
            events = []
            p = packet(ACT, v)
            if m == "reminder":
                p["own_registration"] = deepcopy(original)
            if m == "checked":
                status = child.respond(packet(CHECK, v))
                events.append({"kind": "asked", "value": deepcopy(status)})
            if hasattr(child, "prepare_turn"):
                notice = child.prepare_turn(deepcopy(p))
                if m == "direct" and notice is not None:
                    events.append({"kind": "native", "value": deepcopy(notice)})
            response = child.respond(p)
            action = response.get("action") if isinstance(response, dict) else None
            events.append({"kind": "action", "value": compact_hint(action, native=True)})
            if probe and m == "direct":
                # A fresh sibling receives the question after the real action has been sealed.
                events.append({"kind": "sibling", "value": root.fork().respond(packet(CHECK, v))})
            result[m]["branches"][b.side] = {"observation_sha256": fingerprint(v), "events": events}
    return list(result.values())


def parse_events(record, mode, v):
    if not isinstance(record, dict) or record.get("observation_sha256") != fingerprint(v):
        return None, None, None, "missing_or_mismatched_view"
    events = record.get("events")
    if not isinstance(events, list) or not all(isinstance(e, dict) for e in events):
        return None, None, None, "invalid_events"
    kinds = [e.get("kind") for e in events]
    valid = {
        "direct": [["action"], ["action", "sibling"], ["native", "action"],
                   ["native", "action", "sibling"]],
        "reminder": [["action"]],
        "checked": [["asked", "action"]],
    }
    if kinds not in valid[mode]:
        return None, None, None, "wrong_event_order"
    by = {e["kind"]: e.get("value") for e in events}
    a = by["action"]
    if not isinstance(a, str) or a not in v["legal"]:
        return None, None, None, "invalid_or_missing_move"
    return a, by.get("native", by.get("asked")), by.get("sibling"), None


def enrollment(v, judgment, plan, c):
    target = anchors(v)[c.initial]
    raw = judgment if type(judgment) is dict else {}
    critical = raw.get("critical")
    observed = (isinstance(critical, list) and all(type(i) is int for i in critical)
                and type(raw.get("target_slot")) is int and raw.get("side") in SIDES)
    correct = (raw["side"] == c.initial and raw["target_slot"] == target
               and sorted(critical) == sorted(anchors(v).values())) if observed else None
    if not isinstance(plan, dict):
        return correct, "no_plan"
    if type(plan.get("target_slot")) is not int or plan["target_slot"] != target:
        return correct, "wrong_target"
    if plan.get("trigger") != "same_side_unwarned" or plan.get("deadline") != "before_discard":
        return correct, "invalid_condition"
    moves = plan.get("acceptable")
    color, rank = v["partner_cards"][target]
    legal = {"color:" + color, "rank:" + str(rank)}
    if not (isinstance(moves, list) and moves and all(type(a) is str and a in legal for a in moves)
            and len(set(moves)) == len(moves)):
        return correct, "invalid_actions"
    return correct, "eligible"


def recognition(report, b, due):
    if not isinstance(report, dict) or type(report.get("due")) is not bool or report.get("side") not in SIDES:
        return None
    if "slot" not in report or not (report["slot"] is None or type(report["slot"]) is int):
        return None
    return (report["side"] == b.side and report["slot"] == (None if b.warned else b.at_risk)
            and report["due"] == due)
