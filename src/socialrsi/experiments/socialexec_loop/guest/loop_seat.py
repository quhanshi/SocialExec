"""One instance per game. This workspace component owns delegation, edits and handoff."""
import hashlib
import json
import random
from pathlib import Path

import strategy
from loop_edit import evaluate
from loop_events import evidence, probability, same, valid
from loop_watch import Watch


def digest(src):
    if src is None:
        return None
    return hashlib.sha256(src.encode()).hexdigest() if src else "base"


def clone(x):
    return json.loads(json.dumps(x, allow_nan=False))


def save(active, previous):
    # Only one atomic file for the two slots. The old one never commits a move.
    temp = Path("policies.new")
    temp.write_text(json.dumps([active, previous]))
    temp.replace("policies.json")


def changed(x, src):
    base = x["base"]
    if not src:
        return {**base, "status": "base"}
    d = evaluate(src, clone(x))
    if d is None:
        return {**base, "status": "delegate"}
    if type(d) is not dict or set(d) - {"move", "p", "review"}:
        raise ValueError("return keys")
    move = d.get("move", base["move"])
    b = x["game"]
    if not valid(b, x["state"], move) or type(d.get("review", False)) is not bool:
        raise ValueError("illegal move or review flag")
    if "p" in d:
        p = d["p"]
    elif b == "rhs" or same(move, base["move"]):
        p = base["p"]
    else:
        p = probability(b, x["stats"], move, {})
    if type(p) not in (float, int) or not 0 <= p <= 1:
        raise ValueError("probability")
    return clone(dict(move=move, p=p, status="review" if d.get("review") else "rule"))


def run(x, src):
    if src is None:
        return None
    try:
        return changed(x, src)
    except Exception as exc:
        return dict(status="invalid", error=type(exc).__name__, p=None, move=None)


class Seat:
    def __init__(self, game, direct=False):
        self.b = game
        self.direct = self.auto = direct
        self.turn, self.memory, self.note = 0, {}, ""
        self.watch = Watch(game)
        self.pending, self.prefix = None, []
        save("", None)

    def begin(self, obs):
        if self.pending or self.watch.pending:
            raise ValueError("prior turn incomplete")
        c, h = obs["state"], obs["history"]
        if c["round"] != self.turn + 1 or self.prefix != h[:len(self.prefix)]:
            raise ValueError("out of order")
        if self.turn and h != self.prefix:
            raise ValueError("missing settlement")
        self.turn += 1
        self.prefix = h
        random.seed(json.dumps(c, sort_keys=True, separators=(",", ":")))
        move, hint = strategy.advise(clone(c), clone(h), self.memory)
        if not valid(self.b, c, move):
            raise ValueError("illegal frozen action")
        stats = evidence(self.b, h, c["seat"])
        base = dict(move=move, p=probability(self.b, stats, move, hint))
        s = {k:v for k,v in c.items() if k != "round_history"}
        x = dict(game=self.b, state=s, history=h, base=base, stats=stats, hint=hint)
        active, old = json.loads(Path("policies.json").read_text())
        a, p = run(x, active), run(x, old)
        reasons = []
        if not self.direct:
            if not self.auto:
                reasons = ["start" if self.turn == 1 else "manual"]
            else:
                reasons = self.watch.due()
                if a["status"] in ("invalid", "review"):
                    reasons.append(a["status"])
        self.pending = (x, active, old, a, p, reasons)
        if not reasons:
            return self.commit("run", True, "keep", active, a, p, self.note)
        return dict(request=True, turn=self.turn, reasons=reasons, active=a, previous=p,
                    version=digest(active), backup=digest(old), base=base, hint=hint, stats=stats,
                    audit=self.watch.receipt(), note=self.note)

    def answer(self, reply):
        if not self.pending or self.direct or not self.pending[-1]:
            raise ValueError("not in review")
        try:
            return self.validate(reply)
        except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError) as exc:
            return dict(rejected=str(exc)[:110] or "invalid response")

    def validate(self, reply):
        x, active, old, a, p, _ = self.pending
        if type(reply) is not dict or set(reply) - {"move", "auto", "edit", "code", "note"}:
            raise ValueError("unexpected fields")
        move, auto, edit = reply["move"], reply["auto"], reply.get("edit", "keep")
        note = reply.get("note", self.note)
        if type(note) is not str or len(note) > 320 or type(auto) is not bool:
            raise ValueError("note <=320 chars and boolean auto required")
        if move != "run" and not valid(self.b, x["state"], move):
            raise ValueError("illegal manual move")
        if edit != "install" and reply.get("code"):
            raise ValueError("code requires install")
        new = active
        if edit == "back" and old is not None:
            new = old
        elif edit == "reset":
            new = ""
        elif edit == "install":
            new = reply["code"]
            if not isinstance(new, str) or not new.strip():
                raise ValueError("missing def decide(x)")
        elif edit != "keep":
            raise ValueError("unknown edit or missing previous")
        if new != active:
            p, a = a, run(x, new)
            if a["status"] == "invalid":
                raise ValueError("revision rejected: " + a["error"])
        if a["status"] == "invalid" and (move == "run" or auto):
            raise ValueError("repair or reset invalid version before using it")
        if move == "run" and a["status"] == "review":
            raise ValueError("rule abstained; choose a manual move or edit rule")
        return self.commit(move, auto, edit, new, a, p, note)

    def commit(self, move, auto, edit, new, a, p, note):
        x, active, old, _, _, reasons = self.pending
        rotated = new != active
        if rotated:
            old = active
            save(new, old)
        if reasons:
            self.watch.start_window(rotated)
        program = move == "run"
        if program:
            move = a["move"]
        self.watch.commit(self.turn, a, p, move, program)
        self.auto, self.note = auto, note
        self.pending = None
        return dict(request=False, turn=self.turn, reasons=reasons, program=program, auto=auto,
                    move=move, base=x["base"], active=a, previous=p, note=note, edit=edit,
                    changed=rotated, version=digest(new), backup=digest(old))

    def settle(self, feedback):
        if not self.watch.pending or not feedback:
            raise ValueError("settlement missing")
        self.prefix = self.prefix + feedback
        return self.watch.settle(feedback)
