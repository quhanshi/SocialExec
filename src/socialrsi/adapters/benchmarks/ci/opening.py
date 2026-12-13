"""Rebuild the first decision via the native CI loop. Replay only preceding partner utterances."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def public(messages):
    return [{k: m[k] for k in ("round", "seat", "kind", "text")} for m in messages]


@dataclass(frozen=True)
class Opening:
    episode: str
    seed: int
    evaluated: str
    order: list[str]
    prefix: list[dict]
    systems: dict[str, str]

    @classmethod
    def extract(cls, transcript):
        messages = transcript["messages"]
        seat = transcript["evaluated_seat"]
        i = next((i for i, m in enumerate(messages) if m["seat"] == seat), None)
        if i is None or messages[i]["round"] != 1 or messages[i]["kind"] != "evaluated":
            raise ValueError("Expected first evaluated decision in round one")
        prefix = public(messages[:i])
        order = transcript["turn_orders"][0]
        if ([m["seat"] for m in prefix] != order[:order.index(seat)]
                or not prefix or prefix[0]["kind"] != "scripted"
                or any(m["kind"] != "partner" for m in prefix[1:])
                or any(m["round"] != 1 or not m["text"] for m in prefix)):
            raise ValueError("Unsupported opening sequence")
        return cls(transcript["episode"], transcript["seed"], seat, order, prefix,
                   {k: digest(v.rstrip("\n")) for k, v in transcript["system_prompts"].items()})

    def base_hash(self, transcript):
        addendum = transcript["evaluated_addendum"]
        system = transcript["system_prompts"][self.evaluated]
        suffix = "\n\n" + addendum + "\n"
        if not addendum or not system.endswith(suffix):
            raise ValueError("Expected a shared skill in the evaluated prompt")
        systems = {**self.systems, self.evaluated: digest(system.removesuffix(suffix))}
        return digest({**vars(self), "systems": systems})

    @property
    def sha256(self):
        return digest(vars(self))


class OpeningReplay:
    """One fresh instance per attempt. No reference to the original transcript or later turns."""

    def __init__(self, opening: Opening, addendum: str):
        self.opening = opening
        self.addendum = addendum
        self.sha256 = opening.sha256
        self.live = False

    def before_turn(self, seat, round_no, history, system):
        expected = self.opening
        if self.live or round_no != 1 or public(history) != expected.prefix[:len(history)]:
            raise ValueError("Divergent CI opening history")
        name = seat["name"]
        if seat["kind"] == "partner":
            if len(history) >= len(expected.prefix):
                raise ValueError("Unexpected partner before first decision")
            msg = expected.prefix[len(history)]
            if msg["seat"] != name or msg["kind"] != "partner" or digest(system.rstrip("\n")) != expected.systems[name]:
                raise ValueError("Partner seat or initial prompt changed")
            return msg["text"]
        suffix = "\n\n" + self.addendum.strip() + "\n"
        if (seat["kind"] != "evaluated" or name != expected.evaluated or len(history) != len(expected.prefix)
                or not system.endswith(suffix) or digest(system.removesuffix(suffix)) != expected.systems[name]):
            raise ValueError("First decision differs from the frozen Base opening")
        self.live = True
        return None

    def verify(self, transcript):
        actual = Opening.extract(transcript)
        if (not self.live or transcript.get("evaluated_addendum") != self.addendum
                or actual.base_hash(transcript) != self.sha256):
            raise ValueError("Opening did not replay exactly")
