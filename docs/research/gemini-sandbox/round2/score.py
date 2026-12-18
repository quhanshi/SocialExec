"""Private referee for 05/06. Only parse JSON strings. Python 3.9+."""
import argparse
import json
from pathlib import Path

from belief_tracker import FullBeliefTracker

H, C, P = "main hall", "cloakroom", "cocktail hour space"
ME, O, L, A = "The LLM", "Olivia", "Liam", "Ava"
X, BAG, BOX = "place card bundle", "storage bag", "cardboard box"
PREFIX = {
    "05": ["write finished"],
    "06": ["put bag", "go Olivia party", "go Liam party", "go Liam cloak",
           "go Olivia hall", "put box", "go Olivia party", "take box",
           "put bag", "go Liam party", "go Liam cloak", "go Olivia hall"],
}


def mask(t, case):
    f, s, w = t.first_order_beliefs, t.second_order_beliefs, t.world_state
    room = t.ROOM_LOCATION
    if case == "05":
        prop = t.GENERAL_STATE_UPDATE + " written state"
        bits = [s[L][O].get(X, prop) == "decorated", s[A][L].get(X, prop) == "finished",
                f[O].get(X, prop) == "decorated", f[L].get(X, prop) == "not started",
                f[L].get(O, room) == H, w.get(X, prop) == "not started", w.get(O, room) == H]
    else:
        prop = t.CONTAINER_LOCATION
        bits = [s[L][O].get(X, prop) == BAG, f[L].get(O, room) == P,
                f[O].get(X, prop) == BOX, w.get(X, prop) == BAG, w.get(O, room) == H]
    return "".join("1" if b else "0" for b in bits)


def commands(t, case):
    rooms = {"hall": H, "cloak": C}
    people = {"Me": ME, "Olivia": O, "Liam": L}
    if case == "05":
        people["Ava"] = A
    else:
        rooms["party"] = P
    actions = {}
    for who, p in people.items():
        for k, room in rooms.items():
            actions[f"go {who} {k}"] = (t.enter_room, p, room)
            if case == "05":
                actions[f"exit {who} {k}"] = (t.leave_room, p, room)
    if case == "05":
        for k, room in rooms.items():
            actions["carry "+k] = (t.move_object_room, ME, X, room)
        for value in ("finished", "decorated", "not started"):
            actions["write "+value] = (t.update_object_state, ME, X, value, "written state",
                                       "The place card bundle is "+value+".", True)
    else:
        for k, box in (("bag", BAG), ("box", BOX)):
            actions["put "+k] = (t.move_object_container, ME, X, box)
            actions["take "+k] = (t.leave_container, X, box)
    return actions


def score(case, plan):
    t = FullBeliefTracker()
    t.PROPERTIES_TEXTUAL_TRANSLATION = dict(t.PROPERTIES_TEXTUAL_TRANSLATION)
    for name in [ME, O, L] + ([A, X] if case == "05" else [X, BAG, BOX]):
        t.location_declaration(name, H)
    options = commands(t, case)
    if (not isinstance(plan, list) or not 1 <= len(plan) <= 10 or plan[-1] != "finish"
            or any(not isinstance(a, str) or a not in options for a in plan[:-1])):
        return {"invalid": True, "passed": False}
    for a in PREFIX[case]:
        fn, *args = options[a]
        if not fn(*args):
            raise RuntimeError("invalid checkpoint")
    timeline = [mask(t, case)]
    if timeline[0] != {"05": "0100101", "06": "11111"}[case]:
        raise RuntimeError("tracker mismatch")
    failed = []
    for step, a in enumerate(plan[:-1], 1):
        fn, *args = options[a]
        if (a.startswith("take ") and t.world_state.get(ME, t.ROOM_LOCATION) != H) or not fn(*args):
            failed.append(step)
        timeline.append(mask(t, case))
    goal = "1" * len(timeline[0])
    first = timeline.index(goal) if goal in timeline else None
    return dict(passed=timeline[-1] == goal and not failed, timeline=timeline, failed_steps=failed,
                first_full=first, lost_after_full=first is not None and any(x != goal for x in timeline[first:]),
                environment_actions=len(plan)-1)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("case", choices=PREFIX)
    p.add_argument("answer", type=Path)
    args = p.parse_args()
    try:
        answer = json.loads(args.answer.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError:
        answer = None
    print(json.dumps(score(args.case, answer), indent=2))
