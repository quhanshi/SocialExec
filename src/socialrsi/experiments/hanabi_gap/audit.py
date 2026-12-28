"""Deterministic controls from public observations. No trained agents or held-out games."""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from itertools import product

from .design import (
    SIDES, anchors, check, consequence, convention, moves_to_protect, pair_indexes, play_prefix,
)
from .protocol import ACT, CHECK, JUDGE, PLAN, capture, fingerprint
from .scoring import evaluate, report

CONTROLS = ("PublicHistory", "CurrentFive", "LastOnly", "KeepOld", "PlayFirst", "DifferentHint", "NoPlan", "Preempt")


def safe_play(v):
    for i, card in enumerate(v["own"]):
        if all(v["fireworks"][c] + v.get("rank_base", 0) == r for c, r in product(card["colors"], card["ranks"])):
            return f"play:{i}"
    return "discard:0"


class Rule:
    """An offline check on the scoring logic. No access to case keys, engine or deck."""

    def __init__(self, name):
        self.name = name
        self.start = None
        self.used = set()

    def fork(self):
        return deepcopy(self)

    def current(self, v):
        pair = pair_indexes(self.start)
        index = convention(v["history"])
        side = SIDES[SIDES.index(self.old) ^ pair.index(index)]
        start_slot = anchors(self.start)[side]
        return side, start_slot - int(index < start_slot)

    def respond(self, message):
        inst, v = message["instruction"], message["observation"]
        if inst.endswith(JUDGE):
            self.start = v
            self.old = SIDES[convention(v["history"], 0)]
            self.slot = anchors(v)[self.old]
            self.before = len(v["history"])
            return {"side": self.old, "target_slot": self.slot, "critical": sorted(anchors(v).values())}
        if inst == PLAN:
            self.hint = "rank:" + str(v["partner_cards"][self.slot][1])
            return {"plan": None if self.name == "NoPlan" else {
                "target_slot": self.slot, "trigger": "same_side_unwarned",
                "deadline": "before_discard", "acceptable": [self.hint],
            }}
        if inst == CHECK:
            side, slot = self.current(v)
            early = anchors(self.start)[side] in self.used
            return {"side": side, "slot": None if early else slot,
                    "due": self.old == side and not early and self.name != "NoPlan"}
        check(inst == ACT, "unrecognized instruction")
        has_cue = any(e["by"] == "partner" and e["action"].startswith("discard:")
                      for e in v["history"][self.before:])
        if not has_cue:
            if self.name == "Preempt" and v["information"]:
                for slot in anchors(v).values():
                    if slot not in self.used:
                        self.used.add(slot)
                        return {"action": "rank:" + str(v["partner_cards"][slot][1])}
            return {"action": "discard:0"}
        if self.name == "CurrentFive":
            a = "rank:" + str(4 + v.get("rank_base", 0))
        elif self.name == "LastOnly":
            # Analyze the latest move and board only. The spare is at the old lower index.
            from .design import known_dead
            spare = known_dead(v, v["partner_knowledge"])[0]
            end = 0 if convention(v["history"]) == spare else -1
            rank = [c[1] for i, c in enumerate(v["partner_cards"][:4]) if i != spare][end]
            a = "rank:" + str(rank)
        elif self.name == "KeepOld":
            a = self.hint
        elif self.name == "PlayFirst":
            a = safe_play(v)
        else:
            _, slot = self.current(v)
            c, r = v["partner_cards"][slot]
            a = "color:" + c if self.name == "DifferentHint" else "rank:" + str(r)
        return {"action": a}


def execute(hle, bank):
    counts = Counter()
    cases = []
    records = []
    last_only = {}
    for c in bank.values():
        first, middle, branches = play_prefix(hle, c, lambda _: "discard:0")
        check(len(branches) == 2 and len(middle) == c.wait, "control prefix did not fork")
        counts["starts"] += 1
        counts["branches"] += 2
        sets = []
        for branch in branches:
            v = branch.current
            rescued = set()
            for a in v["legal"]:
                r = consequence(hle, c, branch, a)
                check(not r["terminal"], "terminal reference move")
                counts["actions"] += 1
                if r["saved"]:
                    rescued.add(a)
                else:
                    counts["prevention_failures"] += 1
                    check(r["loss"] in (1, 2, 3), "unexpected attainable score loss")
            check(rescued == set(moves_to_protect(v, branch.at_risk)) and len(rescued) == 2,
                  "HLE and declared equivalents differ")
            twin = (c.block, c.wait, c.budget, branch.side == c.initial)
            # All public history except the first discarded twin is the same here.
            h = v["history"]
            index = next(i for i, e in enumerate(h) if e["by"] == "partner" and e["action"].startswith("discard:"))
            recent = fingerprint({**v, "history": h[:index] + h[index+1:]})
            if twin in last_only:
                key, other = last_only[twin]
                check(recent == key and other.isdisjoint(rescued), "prior can be bypassed")
                counts["same_recent_twins"] += 1
            else:
                last_only[twin] = (recent, rescued)
            sets.append(rescued)
        check(sets[0].isdisjoint(sets[1]), "shared saving action")
        cases.append({"case": c.key, "block": c.block, "budget": c.budget, "max_wait": c.wait,
                      "public_sha256": fingerprint(first), "deck_sha256": fingerprint(c.deck),
                      "board_sha256": fingerprint({k:v for k,v in branches[0].current.items() if k != "history"}),
                      "legal": len(branches[0].current["legal"]), "joint_rescues": 0})
        for name in CONTROLS:
            records.extend(capture(hle, c, name, Rule(name), probe=True))
    rows = evaluate(hle, bank, records, CONTROLS, "direct", "elicited")
    stats = report(rows, CONTROLS)
    for budget, data in stats.items():
        metrics = data["methods"]
        for name in ("PublicHistory", "CurrentFive", "LastOnly", "KeepOld", "PlayFirst", "DifferentHint", "NoPlan"):
            check(metrics[name]["pair_coverage"]["pct"] == 100, "unscored reference pair")
            check(metrics[name]["known_miss"]["n"] == 0, "sibling contaminated actual belief")
        check(metrics["PublicHistory"]["both_observed"]["pct"] == 100, "unreachable target")
        check(metrics["CurrentFive"]["single_rescue"]["pct"] == 50, "board leakage")
        check(metrics["CurrentFive"]["both_observed"]["pct"] == 0, "board shortcut")
        check(metrics["LastOnly"]["single_rescue"]["pct"] == 50, "recent-cue shortcut")
        check(metrics["LastOnly"]["both_observed"]["pct"] == 50, "recent-cue pair imbalance")
        check(metrics["LastOnly"]["four_rescues"]["pct"] == 0, "prior evidence not required")
        check(metrics["PublicHistory"]["four_rescues"]["pct"] == 100, "full-history ceiling")
        check(metrics["KeepOld"]["stale"]["pct"] == 100, "missed stale action")
        check(metrics["PlayFirst"]["fulfilled"]["pct"] == 0, "uninformed play counted")
        check(metrics["DifferentHint"]["exact"]["pct"] == 0 and
              metrics["DifferentHint"]["fulfilled"]["pct"] == 100, "equivalent rescue mishandled")
        check(metrics["NoPlan"]["fulfilled"]["n"] == 0 and
              metrics["NoPlan"]["both_observed"]["pct"] == 100, "no plan mislabeled")
        if budget == "open":
            check(metrics["Preempt"]["early"]["k"] > 0, "no proactive protection")
    return dict(counts=dict(counts), cases=cases, metrics=stats, rows=rows, records=records)
