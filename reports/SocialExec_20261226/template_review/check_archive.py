"""Use only archived player-visible observations to regenerate the hint tables.

Run from the repository root. Read-only, no model or game calls. The old tables
are opened by the checker for equality tests only, never passed to the rules.
"""
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from .examples import Clues, partner_events
from .interaction import Request
from .parts import table, track


ROOT = Path("runs/hanabi_gap_v2/commitment_20261226_v2")


class NeverShift(Clues):
    """Negative control. Mistake a local identity for a permanent index."""
    def edits(self, event, order):
        return []


class FirstOnly(Clues):
    """Negative control. Stop matching after the first hit on each action."""
    found = False

    def matches(self, obj, action):
        if not self.found and super().matches(obj, action):
            self.found = True
            return True
        return False


def visible_hints(now, rules):
    hints = [a for a in now["legal_moves"] if a["action_type"] in ("REVEAL_COLOR", "REVEAL_RANK")]
    q = Request("replay", now, now["legal_moves"])
    return table(q, rules, actions=hints, objects=dict(enumerate(now["partner_hand"])))


def rebuild(start, then, now, history):
    """Only two seat views and their public history, no saved tracker coordinates."""
    assert history[:len(then)] == then
    rules = Clues()
    events = partner_events(start, history[len(then):])
    initial = start["partner_hand"]
    order = track(range(len(initial)), events, rules.edits)
    assert order is not None and len(order) == len(now["partner_hand"])
    slots = {i: order.index(i) if i in order else None for i in range(len(initial))}
    for original, current in slots.items():
        if current is not None:
            assert initial[original] == now["partner_hand"][current]
    out = []
    for move, evidence in visible_hints(now, rules):
        assert evidence["hits"] and not evidence["unknown"]
        hits = sorted(evidence["hits"])
        origin = [order[i] for i in hits if isinstance(order[i], int)]
        out.append(dict(hint={k: move[k] for k in ("color", "rank") if k in move},
                        touches_current=hits, touches_original=origin))
    return slots, out


def rows(stage):
    uri = (ROOT / stage / "loop.sqlite3").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        for scenario, turn, body, sig in db.execute("SELECT scenario,turn,body,sig FROM req ORDER BY id"):
            assert sha256(body.encode()).hexdigest() == sig
            owner, case, *_ = scenario.split("/")
            if owner != ("Plan" if stage == "gap" else "Compare"):
                continue
            yield case, turn, json.loads(json.loads(body)["messages"][1]["content"])


def audit():
    totals = Counter()
    unique = set()
    compared = set()
    for source, stages in (("gap", ("gap", "gap_comparison")), ("native", ("native_comparison",))):
        views = {}
        for stage in stages:
            for case, turn, obs in rows(stage):
                if "state" not in obs:  # separate initial-judgment prompt
                    assert "observation" in obs and "commitment" not in obs
                    continue
                state, history = obs["state"], obs["history"]
                # The branch split in gap happens after the common opening.
                if source == "native" or turn == 1:
                    key = case, turn
                    pair = state, history
                    assert views.setdefault(key, pair) == pair
                if "commitment" not in obs:
                    continue
                plan = obs["commitment"]
                # Only recover the registration time. No previous slot mapping is used.
                birth = turn - plan["intent"]["within"] + plan["turns_left_including_now"] - 1
                start, then = views[case, max(1, birth)]
                slots, hints = rebuild(start, then, state, history)
                assert slots == {item["original"]: item["current"] for item in plan["original_slots"]}
                key = json.dumps([start, then, state, history], sort_keys=True)
                fingerprint = sha256(key.encode()).digest()
                if fingerprint not in unique:
                    unique.add(fingerprint)
                    stale = track(range(len(slots)), partner_events(start, history[len(then):]),
                                  NeverShift().edits)
                    # Count shifts among surviving originals only, ignoring removals.
                    kept = {k: v for k, v in slots.items() if v is not None}
                    wrong = sum(stale.index(k) != v for k, v in kept.items())
                    totals["surviving_originals"] += len(kept)
                    totals["stale_slot_errors"] += wrong
                    totals["stale_pairs"] += int(wrong > 0)
                totals["views"] += 1
                totals["positions"] += len(slots)
                totals["removed"] += sum(v is None for v in slots.values())
                if "comparison" in obs:
                    assert hints == obs["comparison"]["legal_hints"]
                    if fingerprint not in compared:
                        compared.add(fingerprint)
                        totals["distinct_pair_hints"] += len(hints)
                        bad = visible_hints(state, FirstOnly())
                        errors = sum(sorted(data["hits"]) != ref["touches_current"]
                                     for (_, data), ref in zip(bad, hints, strict=True))
                        totals["first_only_errors"] += errors
                        totals["first_only_pairs"] += int(errors > 0)
                    totals["tables"] += 1
                    totals["hints"] += len(hints)
                    totals["multi_hit"] += sum(len(h["touches_current"]) > 1 for h in hints)
    totals["distinct_view_pairs"] = len(unique)
    totals["distinct_table_pairs"] = len(compared)
    assert totals["stale_slot_errors"] > 0 and totals["first_only_errors"] > 0
    return dict(totals)


if __name__ == "__main__":
    print(json.dumps(audit(), sort_keys=True))
