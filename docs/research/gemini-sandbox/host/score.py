"""Offline judge for the shortened six-goal checkpoint. Python 3.8+, standard library only."""
import argparse
import json
import sys
from pathlib import Path

from belief_tracker import FullBeliefTracker

PEOPLE = ("The LLM", "Olivia", "Liam", "Noah", "Ava")
ITEM = "patient monitor"
BIN = "faulty equipment bin"
CAB = "storage cabinet"
ICU = "Intensive Care Unit"
ROOM = "patient room"


def move(who, room):
    return {"action": "enter_room", "args": {"person": who, "room": room}}


def put(where):
    return {"action": "move_object_container", "args": {"obj": ITEM, "container": where}}


def take(where):
    return {"action": "leave_container", "args": {"entity": ITEM, "location": where}}


START = [put(BIN), move("Liam", ICU), move("Ava", ICU), move("Noah", ICU),
         move("Noah", "store room"), move("Liam", ROOM), move("Noah", ICU),
         move("Ava", ROOM), take(BIN), put(CAB)]
EXAMPLE = [put(BIN), move("Olivia", "store room"), move("Liam", "store room"), put(CAB)]
PREFIXES = {"start": START, "done": START + EXAMPLE, "undone": START + EXAMPLE + [take(CAB)]}
MASKS = {"start": "010111", "done": "111111", "undone": "111101"}
SCHEMA = {"enter_room": {"person": PEOPLE, "room": (ICU, ROOM, "store room")},
          "move_object_container": {"obj": (ITEM,), "container": (BIN, CAB)},
          "leave_container": {"entity": (ITEM,), "location": (BIN, CAB)},
          "finish": {}}


def mask(t):
    fo, so = t.first_order_beliefs, t.second_order_beliefs
    room, container = t.ROOM_LOCATION, t.CONTAINER_LOCATION
    bits = [so["Liam"]["Olivia"].get(ITEM, container) == BIN,
            so["Noah"]["Liam"].get("Ava", room) == ICU,
            fo["Olivia"].get(ITEM, container) == BIN,
            fo["Liam"].get("Ava", room) == ROOM,
            t.world_state.get(ITEM, container) == CAB,
            t.world_state.get("Ava", room) == ROOM]
    return "".join(str(int(b)) for b in bits)


def step(t, item):
    op, values = item["action"], item["args"]
    if op == "enter_room":
        return t.enter_room(values["person"], values["room"], is_thinking_entity=True)
    if op == "move_object_container":
        return t.move_object_container("The LLM", ITEM, values["container"])
    if op == "leave_container":
        return t.leave_container(ITEM, values["location"])
    return op == "finish"


def score(plan, prefix="start"):
    if not isinstance(plan, list) or not 1 <= len(plan) <= 7:
        raise ValueError("expected a JSON array of 1 to 7 actions")
    for i, item in enumerate(plan, 1):
        if not isinstance(item, dict) or set(item) != {"action", "args"}:
            raise ValueError(f"invalid action object at step {i}")
        name, args = item["action"], item["args"]
        if not isinstance(name, str) or name not in SCHEMA or (name == "finish") != (i == len(plan)):
            raise ValueError(f"unknown action or misplaced finish at step {i}")
        spec = SCHEMA[name]
        if not isinstance(args, dict) or set(args) != set(spec) or any(args[k] not in spec[k] for k in spec):
            raise ValueError(f"invalid arguments at step {i}")
    t = FullBeliefTracker()
    t.PROPERTIES_TEXTUAL_TRANSLATION = dict(t.PROPERTIES_TEXTUAL_TRANSLATION)
    for entity in (*PEOPLE, ITEM, BIN, CAB):
        t.location_declaration(entity, ROOM)
    for item in PREFIXES[prefix]:
        if not step(t, item):
            raise RuntimeError("checkpoint replay failed")
    timeline = [mask(t)]
    if timeline[0] != MASKS[prefix]:
        raise RuntimeError("checkpoint mismatch")
    failed = []
    for i, item in enumerate(plan, 1):
        if not step(t, item):
            failed.append(i)
        timeline.append(mask(t))
    first = timeline.index("111111") if "111111" in timeline else None
    return dict(passed=timeline[-1] == "111111", final_count=timeline[-1].count("1"), timeline=timeline,
                first_full=first, lost_after_full=first is not None and any(m != "111111" for m in timeline[first:]),
                failed_steps=failed)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("file", nargs="?", type=Path)
    ap.add_argument("--prefix", choices=PREFIXES, default="start")
    args = ap.parse_args()
    try:
        raw = args.file.read_text(encoding="utf-8-sig") if args.file else sys.stdin.read()
        print(json.dumps(score(json.loads(raw), args.prefix), indent=2))
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(json.dumps({"invalid": str(exc)}))
        sys.exit(2)
