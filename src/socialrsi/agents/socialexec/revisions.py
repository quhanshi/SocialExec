"""Episode-local source proposals. Only the isolated shell ever loads generated Python."""
from __future__ import annotations

import json
import re
from contextlib import nullcontext
from dataclasses import dataclass, field

from socialrsi.workspace.errors import SandboxInfrastructureError
from socialrsi.workspace.paths import MAX_FILE, digest

WRITER = """Maintain this seat's private decision aid for the remainder of this one game.
Read completed decisions only. 'base' is the original advice, 'actual' the chosen action, and
'reply' visible events AFTER that action. Disagreement and bad outcomes are clues, not labels.
Find a recurring, prospectively detectable weakness. If evidence is too weak return KEEP.
Otherwise return only one short Python block defining
def revise(c, moves, base, evidence):
    # state the general condition here
    ...
Return None to defer or ONE exact native action dict under a specific repeatable condition.
Use only the four arguments and deterministic standard library computation. No files, I/O,
randomness, external modules, round lookups, hardcoded trajectories or output outside the function.
c and moves end BEFORE the decision. You cannot access actual or reply at execution.
A legal change on past data can be tried on later turns. The final player judges each suggestion."""

# No base program, response labels, scratch files or actor state enter the revision guest.
# Reset module globals between examples. Fail closed on differing repeated outputs.
DRIVER = b"""import json, runpy
from copy import deepcopy
with open('context.json') as f:
    data = json.load(f)
def compute(row):
    fn = runpy.run_path('revision.py')['revise']
    return fn(*deepcopy(row))
out = [compute(x) for x in data]
again = [compute(x) for x in reversed(data)][::-1]
assert json.dumps(out, sort_keys=True) == json.dumps(again, sort_keys=True)
print(json.dumps(out, allow_nan=False, separators=(',', ':')))
"""


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def legal(game, c, move):
    """Strict shape and domain check against the public projection, including int vs bool."""
    if not isinstance(move, dict):
        return False
    if game == "hanabi":
        return move in c["legal_moves"] and all(type(move[k]) is int for k in
                                                ("card_index", "rank", "target_offset") if k in move)
    kind = move.get("action")
    if game == "rhs":
        return set(move) == {"action"} and type(kind) is int and kind in (0, 1)
    if game != "ct":
        return False
    if kind != "propose":
        return set(move) == {"action"} and (kind == "withdraw" or (kind == "accept" and c["can_accept"]))
    offer, pool = move.get("offer"), c["total_chip_pool"]
    return (set(move) == {"action", "offer"} and isinstance(offer, list) and len(offer) == len(pool)
            and all(type(i) is int and 0 <= i <= n for i, n in zip(offer, pool)))


@dataclass
class Frame:
    c: dict
    moves: list
    base: dict
    evidence: object
    actual: dict | None = None
    reply: list = field(default_factory=list)

    def inputs(self):
        return [self.c, self.moves, self.base, self.evidence]

    @property
    def issue(self):
        return (self.actual is not None and self.actual != self.base
                or any(m.get("my_payoff", 0) < 0 or m.get("misfire") for m in self.reply))


def examples(history):
    """Send the two most recent triggers and contrasting decisions, in chronological order."""
    recent = history[-6:]
    issues = [i for i, f in enumerate(recent) if f.issue]
    indices = list(dict.fromkeys([*reversed(issues[-2:]), *reversed(range(len(recent)))]))[:4]
    rows = []
    for i in indices:
        frame = recent[i]
        # The RHS context already includes the identical move log. Avoid repeating it on the wire.
        row = dict(vars(frame))
        if row["c"].get("round_history") == row["moves"]:
            row["moves"] = "same list as c['round_history']"
        rows.append((i, row))
        if len(encode(rows).encode()) > 64000:
            rows.pop()
    return [r for _, r in sorted(rows)]


def parse_source(text):
    text = text.strip()
    if text == "KEEP":
        return None
    fenced = re.fullmatch(r"\x60{3}(?:python|py)?\s*\n(.*?)\n\x60{3}", text, flags=re.S | re.I)
    code = (fenced[1] if fenced else text).strip()
    if (not re.search(r"^def revise\s*\(", code, re.M)
            or len(code.encode()) > 6144 or "\x00" in code):
        raise ValueError("Expected KEEP or a short revise function")
    return (code + "\n").encode()


def probe(backend, semaphore, game, source, frames):
    """One guest per batch. Untrusted replies are accepted only after host-side validation."""
    data = encode([f.inputs() for f in frames]).encode()
    if len(data) > MAX_FILE:
        raise ValueError("Revision test input too large")
    with semaphore if semaphore is not None else nullcontext():
        result, _ = backend.run("python -B probe.py", {"revision.py": source, "probe.py": DRIVER},
                                {"context.json": data}, {})
    if result.sandbox_error:
        raise SandboxInfrastructureError(result.error_message or "Revision sandbox failed")
    if result.timed_out or result.exit_code != 0 or result.truncated or result.snapshot_error:
        raise ValueError("Revision timed out or failed a repeatability/execution check")
    try:
        outputs = json.loads(result.stdout)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Expected only revision return values") from exc
    if not isinstance(outputs, list) or len(outputs) != len(frames):
        raise ValueError("Wrong number of revision results")
    for f, move in zip(frames, outputs):
        if move is not None and not legal(game, f.c, move):
            raise ValueError("Revision returned an illegal action")
    return outputs


class Revisions:
    """Accept at most one active rule, with up to two review attempts in a game."""

    def __init__(self, game, backend, semaphore):
        self.game = game
        self.backend = backend
        self.semaphore = semaphore
        self.history: list[Frame] = []
        self.source = None
        self.last_review = -6
        self.attempts = 0
        self.error = ""

    def observe(self, moves):
        if self.history:
            prev = self.history[-1]
            if moves[:len(prev.moves)] != prev.moves:
                raise ValueError("Seat move log must be append-only")
            prev.reply = moves[len(prev.moves):]

    def due(self):
        return (self.source is None and self.attempts < 2 and len(self.history) >= 3
                and len(self.history) - self.last_review >= 6
                and sum(f.issue for f in self.history[-6:]) >= 2)

    def review(self, text, audit):
        self.attempts += 1
        self.last_review = len(self.history)
        self.error = ""
        try:
            source = parse_source(text)
            if source is None:
                audit["status"] = "kept"
                return
            tests = self.history[-12:]
            while len(tests) > 1 and len(encode([f.inputs() for f in tests]).encode()) > MAX_FILE:
                tests = tests[1:]
            audit.update(candidate=source.decode(), candidate_sha256=digest(source),
                         tested=len(tests), guest_calls=1)
            outputs = probe(self.backend, self.semaphore, self.game, source, tests)
            changed = [(f, a) for f, a in zip(tests, outputs) if a is not None and a != f.base]
            audit["historical_changes"] = len(changed)
            if not changed:
                audit["status"] = "inert"
                self.error = "The previous rule never changed a replayed suggestion."
                return
            # In simultaneous binary play the revealed opponent action is fixed at decision time.
            # Reject rules losing on the replay. This is a local diagnostic, never a rollout score.
            if self.game == "rhs":
                delta = 0
                for f, action in changed:
                    opp = f.reply[0]["opponent_choice"]
                    win = (action["action"] == opp) == (f.c["role"] == "seeker")
                    delta += 2 if win else -2
                audit["fixed_reply_delta"] = delta
                if delta <= 0:
                    audit["status"] = "no_gain"
                    self.error = "The previous rule did not improve fixed-reply payoff."
                    return
            self.source = source
            audit["status"] = "accepted"
        except ValueError as exc:
            audit["status"] = "invalid"
            self.error = audit["error"] = str(exc)

    def suggest(self, frame, audit):
        audit.update(guest_calls=1, active_sha256=digest(self.source))
        try:
            move = probe(self.backend, self.semaphore, self.game, self.source, [frame])[0]
        except ValueError as exc:
            self.source = None
            self.error = audit["error"] = str(exc)
            audit["status"] = "disabled"
            return None
        audit["status"] = "active"
        if move is not None and move != frame.base:
            audit["alternative"] = move
            return move
        return None
