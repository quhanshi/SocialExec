"""Repository-only verification of the full template on archived visible Hanabi input."""
from collections import Counter
from hashlib import sha256
import json

from .check_archive import rows
from .examples import partner_events
from .full.episode import Episode, Request
from .full.examples import Clues


def reproduce(start, then, now, history):
    """No old hit tables or tracking labels enter the program."""
    assert history[:len(then)] == then
    opening = {"hand": start["partner_hand"]}
    engine = Episode(Clues, opening=opening)
    rules = Clues()
    ids = rules.seed(opening)
    for event in partner_events(start, history[len(then):]):
        move = event["move"]
        if move["action_type"] not in ("PLAY", "DISCARD"):
            continue
        visible = {"removed": move["card_index"], "draw": event["draw"]}
        key = str(event["id"])
        engine.observe(key, visible)
        ids = rules.update(ids, key, visible)
    assert ids is not None and len(ids) == len(now["partner_hand"])
    initial = rules.seed(opening)
    slots = {i: ids.index(name) if name in ids else None for i, name in enumerate(initial)}
    actions = [a for a in now["legal_moves"] if a["action_type"] in ("REVEAL_COLOR", "REVEAL_RANK")]
    req = Request("replay", {"hand": now["partner_hand"]}, actions)
    report = engine.preview(req, actions)
    hints = []
    for row in report["rows"]:
        assert row["hits"] and not row["unknown"]
        touched = sorted(ids.index(key) for key in row["hits"])
        hints.append(dict(hint={k: row["action"][k] for k in ("color", "rank") if k in row["action"]},
                          touches_current=touched,
                          touches_original=[initial.index(ids[i]) for i in touched if ids[i] in initial]))
    return slots, hints


def main():
    totals, seen, tables = Counter(), set(), set()
    for stages in (("gap", "gap_comparison"), ("native_comparison",)):
        openings = {}
        for stage in stages:
            for case, turn, obs in rows(stage):
                if "state" not in obs:
                    assert "commitment" not in obs
                    continue
                now, history = obs["state"], obs["history"]
                if turn == 1 or stage == "native_comparison":
                    assert openings.setdefault((case, turn), (now, history)) == (now, history)
                if "commitment" not in obs:
                    continue
                plan = obs["commitment"]
                birth = turn - plan["intent"]["within"] + plan["turns_left_including_now"] - 1
                start, then = openings[case, max(1, birth)]
                key = sha256(json.dumps([start, then, now, history], sort_keys=True).encode()).digest()
                slots, hints = reproduce(start, then, now, history)
                assert slots == {p["original"]: p["current"] for p in plan["original_slots"]}
                totals["views"] += 1
                totals["slots"] += len(slots)
                seen.add(key)
                if "comparison" in obs:
                    assert hints == obs["comparison"]["legal_hints"]
                    if key not in tables:
                        tables.add(key)
                        totals["distinct_pair_hints"] += len(hints)
    totals.update(distinct_views=len(seen), distinct_tables=len(tables))
    assert totals["distinct_views"] and totals["distinct_tables"]
    print(dict(totals))


if __name__ == "__main__":
    main()
