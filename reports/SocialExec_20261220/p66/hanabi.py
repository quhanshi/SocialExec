"""Compact Hanabi diagnostics using only own observations, engine counters and public actions."""
from __future__ import annotations

from collections import Counter
from itertools import product

from .core import HERE, RUN, BATCHES, canonical, read, save_table


def identities(entry):
    def possible(field):
        value = entry.get(field)
        return [value] if value is not None else entry["plausible_" + field + "s"]
    return set(product(possible("color"), possible("rank")))


def enables(view, move):
    """A clue newly forces a play under the recipient's rank and color masks alone."""
    field = "rank" if move["action_type"] == "REVEAL_RANK" else "color"
    axis = int(field == "rank")
    for actual, knowledge in zip(view["partner_hand"], view["partner_card_knowledge"], strict=True):
        before = identities(knowledge)
        hit = actual[field] == move[field]
        after = {p for p in before if (p[axis] == move[field]) == hit}
        assert after and (actual["color"], actual["rank"]) in after
        if (all(view["fireworks"][c] == r for c, r in after)
                and any(view["fireworks"][c] != r for c, r in before)):
            return True
    return False


def diagnose(rows):
    stats = Counter()
    for row in rows:
        doc = read(RUN / "trials" / row["name"] / (canonical(row["pair"])[:16] + ".json"))
        assert not doc["error"] and doc["score"] == row["score"] and doc["pair"] == row["pair"]
        assert canonical([x["report"] for x in doc["details"]]) == row["reports"]
        for step in doc["details"]:
            move, view = step["report"]["move"], step["visible"]
            kind = move["action_type"]
            if kind == "DISCARD":
                stats["discards"] += 1
                entry = view["own_card_knowledge"][move["card_index"]]
                marked = entry["color"] is not None or entry["rank"] is not None
                stats["critical"] += step["critical_discard"]
                stats["marked_critical"] += int(marked and step["critical_discard"])
            elif kind == "PLAY":
                stats["plays"] += 1
                stats["misfires"] += step["lost_life"]
            else:
                assert kind in ("REVEAL_RANK", "REVEAL_COLOR")
                stats["hints"] += 1
                stats["enabling_clues"] += int(enables(view, move))
    assert sum(r["actions"] for r in rows) == sum(stats[k] for k in ("plays", "hints", "discards"))
    return {k: stats[k] for k in ("plays", "misfires", "hints", "enabling_clues", "discards",
                                  "critical", "marked_critical")}


def main():
    output = []
    for p in sorted((HERE / "candidates").glob("hanabi-h*.json"),
                    key=lambda p: int(p.stem.split("-h")[1].rstrip("m"))):
        candidate = read(p)
        for batch in BATCHES:
            rows = [r for r in candidate["rows"] if r["batch"] == batch]
            if rows and not any(r["error"] for r in rows):
                output.append(dict(name=p.stem, batch=batch, n=len(rows),
                                   score=candidate["scores"][batch]["score"], **diagnose(rows)))
    save_table(HERE / "hanabi.csv", output)


if __name__ == "__main__":
    main()
