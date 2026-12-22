"""Protocol for the upstream C++ SmartBot, using only two-player public transitions."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from socialrsi.experiments.resources import ROOT

SOURCE = ROOT/"resources/benchmarks/hanabi/smartbot"
BINARY = ROOT/".cache/socialrsi_smartbot/bin"/("smartbot.exe" if os.name == "nt" else "smartbot")
COLORS = "RYGWB"  # bijection from the protocol's five ordinal colors
KINDS = {"PLAY": "P", "DISCARD": "D", "REVEAL_COLOR": "C", "REVEAL_RANK": "R"}


def encode_before(v):
    own = v["observer_player"] == v["current_player"]
    hand = v["partner_hand"]
    return [int(not own), len(v["own_card_knowledge"]), v["information_tokens"],
            v["life_tokens"], v["deck_size"], *(v["fireworks"][c] for c in COLORS),
            len(hand), *(n for card in hand for n in (COLORS.index(card["color"]), card["rank"]))]


def encode_after(before, after):
    """Derive the revealed card or marked slots, never touch the simulator's hidden hands."""
    event = after["recent_public_moves"][-1]
    move = event["move"]
    kind = KINDS[move["action_type"]]
    own = event["player"] == before["observer_player"]
    if event["player"] != before["current_player"]:
        raise ValueError("Expected exactly one public move")
    if kind in ("R", "C"):
        field = "rank" if kind == "R" else "color"
        slots = before["partner_hand"] if own else after["own_card_knowledge"]
        mask = sum(1 << i for i, slot in enumerate(slots) if slot[field] == move[field])
        if not mask:
            raise ValueError("A legal clue must mark at least one card")
        return [kind, move[field] if kind == "R" else COLORS.index(move[field]), mask, 0]
    if len(after["discard_pile"]) == len(before["discard_pile"])+1:
        card = after["discard_pile"][-1]
        color, rank = card["color"], card["rank"]
    else:
        color, = [c for c in COLORS if after["fireworks"][c] == before["fireworks"][c]+1]
        rank = before["fireworks"][color]
    return [kind, move["card_index"], COLORS.index(color), rank]


class SmartBotSeat:
    def __init__(self):
        if not BINARY.is_file():
            raise RuntimeError("Build resources/benchmarks/hanabi/smartbot with CMake first")
        self.proc = subprocess.Popen([str(BINARY)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     text=True, encoding="ascii", bufsize=1)

    def send(self, values):
        self.proc.stdin.write(" ".join(map(str, values))+"\n")
        self.proc.stdin.flush()

    def act(self, view):
        if view["observer_player"] != view["current_player"]:
            raise ValueError("SmartBot cannot choose the teammate's move")
        self.send(encode_before(view))
        answer = self.proc.stdout.readline()
        if not answer:
            raise RuntimeError("SmartBot exited without a decision")
        kind, raw = answer.split()
        i = int(raw)
        for move in view["legal_moves"]:
            if KINDS[move["action_type"]] != kind:
                continue
            if (COLORS.index(move["color"]) if kind == "C" else move.get("card_index", move.get("rank"))) == i:
                return move
        raise ValueError(f"Illegal SmartBot action {kind} {i}")

    def observe(self, before, after):
        if before["current_player"] != before["observer_player"]:
            self.send(encode_before(before))
        self.send(encode_after(before, after))

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=5)
        except (BrokenPipeError, subprocess.TimeoutExpired):
            self.proc.kill()
            self.proc.wait()
        finally:
            self.proc.stdout.close()
