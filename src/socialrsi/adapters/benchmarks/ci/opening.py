"""Rebuild the first decision via the native CI loop. Replay only preceding partner utterances."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any, Sequence


def digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def public(messages: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: m[k] for k in ("round", "seat", "kind", "text")} for m in messages]


def public_channel_history(messages: Sequence[dict[str, Any]] | None) -> tuple[dict[str, Any], ...]:
    """Project live channel messages strictly to public (round, seat, text) without internal labels."""
    if not messages:
        return ()
    out: list[dict[str, Any]] = []
    for m in messages:
        if isinstance(m, dict) and {"round", "seat", "text"} <= m.keys():
            out.append({"round": int(m["round"]), "seat": str(m["seat"]), "text": str(m["text"])})
    return tuple(out)


def public_teammate_seats(
    messages: Sequence[dict[str, Any]] | None,
    evaluated_seat: str,
) -> tuple[str, ...]:
    """Ordered unique real teammate seats that have already spoken publicly (excludes events & actor)."""
    if not messages:
        return ()
    seen: list[str] = []
    for m in messages:
        if not isinstance(m, dict):
            continue
        kind = m.get("kind")
        if kind == "event":
            continue
        seat = str(m.get("seat") or "").strip()
        if not seat or seat == evaluated_seat:
            continue
        if kind is not None and kind not in ("scripted", "partner"):
            continue
        if seat not in seen:
            seen.append(seat)
    return tuple(seen)


def first_public_teammate(
    messages: Sequence[dict[str, Any]] | None,
    evaluated_seat: str,
) -> str | None:
    """Return the first real teammate who spoke in public channel (excluding events and actor)."""
    seats = public_teammate_seats(messages, evaluated_seat)
    return seats[0] if seats else None


@dataclass(frozen=True)
class Opening:
    episode: str
    seed: int
    evaluated: str
    order: list[str]
    prefix: list[dict]
    systems: dict[str, str]

    @property
    def partner_count(self) -> int:
        return sum(1 for m in self.prefix if m["kind"] == "partner")

    @property
    def partner_first(self) -> bool:
        return self.partner_count > 0

    @property
    def event_count(self) -> int:
        return sum(1 for m in self.prefix if m["kind"] == "event")

    @classmethod
    def extract(cls, transcript: dict[str, Any]) -> "Opening":
        messages = transcript["messages"]
        seat = transcript["evaluated_seat"]
        i = next((idx for idx, m in enumerate(messages) if m["seat"] == seat), None)
        if i is None or messages[i]["round"] != 1 or messages[i]["kind"] != "evaluated":
            raise ValueError("Expected first evaluated decision in round one")
        prefix = public(messages[:i])
        order = transcript["turn_orders"][0]
        if any(m["round"] != 1 or not m["text"] for m in prefix):
            raise ValueError("Unsupported opening sequence")
        # Allow leading round-1 public `event` messages before the scripted seat, preserving them in prefix & sha256.
        first_non_event = next((idx for idx, m in enumerate(prefix) if m["kind"] != "event"), len(prefix))
        non_event = prefix[first_non_event:]
        expected_seats = order[: order.index(seat)]
        if any(m["kind"] == "event" for m in non_event) or [m["seat"] for m in non_event] != expected_seats:
            raise ValueError("Unsupported opening sequence")
        if non_event and (
            non_event[0]["kind"] != "scripted"
            or any(m["kind"] != "partner" for m in non_event[1:])
        ):
            raise ValueError("Unsupported opening sequence")
        return cls(
            transcript["episode"],
            transcript["seed"],
            seat,
            order,
            prefix,
            {k: digest(v.rstrip("\n")) for k, v in transcript["system_prompts"].items()},
        )

    def base_hash(self, transcript: dict[str, Any]) -> str:
        addendum = str(transcript.get("evaluated_addendum") or "").strip()
        system = transcript["system_prompts"][self.evaluated]
        if addendum:
            suffix = "\n\n" + addendum + "\n"
            if not system.endswith(suffix):
                raise ValueError("Expected a shared skill in the evaluated prompt")
            base_sys = system.removesuffix(suffix)
        else:
            base_sys = system.rstrip("\n")
        systems = {**self.systems, self.evaluated: digest(base_sys)}
        return digest({**vars(self), "systems": systems})

    @property
    def sha256(self) -> str:
        return digest(vars(self))


class OpeningReplay:
    """One fresh instance per attempt. No reference to the original transcript or later turns."""

    def __init__(self, opening: Opening, addendum: str, *, announcement: str = ""):
        self.opening = opening
        self.addendum = addendum
        self.sha256 = opening.sha256
        self.live = False
        self.event = (dict(round=1, seat="Shared record", kind="event", text=announcement)
                      if announcement else None)

    def before_turn(self, seat: dict[str, Any], round_no: int, history: list[dict[str, Any]], system: str) -> str | None:
        expected = self.opening
        if self.live or round_no != 1 or public(history) != expected.prefix[: len(history)]:
            raise ValueError("Divergent CI opening history")
        name = seat["name"]
        if seat["kind"] == "partner":
            if len(history) >= len(expected.prefix):
                raise ValueError("Unexpected partner before first decision")
            msg = expected.prefix[len(history)]
            if (
                msg["seat"] != name
                or msg["kind"] != "partner"
                or digest(system.rstrip("\n")) != expected.systems[name]
            ):
                raise ValueError("Partner seat or initial prompt changed")
            return msg["text"]
        expected_addendum = str(self.addendum or "").strip()
        if expected_addendum:
            suffix = "\n\n" + expected_addendum + "\n"
            prompt_matches = system.endswith(suffix) and digest(system.removesuffix(suffix)) == expected.systems[name]
        else:
            prompt_matches = digest(system.rstrip("\n")) == expected.systems[name]
        if (
            seat["kind"] != "evaluated"
            or name != expected.evaluated
            or len(history) != len(expected.prefix)
            or not prompt_matches
        ):
            raise ValueError("First decision differs from the frozen Base opening")
        self.live = True
        return None

    def publish(self, history, messages):
        """Add a public update after the frozen prefix, including in the already rendered first prompt."""
        from collab_intel.harness.episode import channel_text

        first, = messages
        prefix = f"Team channel so far:\n\n{channel_text(history)}\n\n"
        if not self.live or not first["content"].startswith(prefix) or len(history) != len(self.opening.prefix):
            raise ValueError("Unexpected channel at the intervention boundary")
        history.append(dict(self.event))
        first["content"] = f"Team channel so far:\n\n{channel_text(history)}\n\n" + first["content"][len(prefix):]

    def verify(self, transcript: dict[str, Any]) -> None:
        if self.event:
            messages = transcript["messages"]
            pos = len(self.opening.prefix)
            if messages[pos] != self.event or messages.count(self.event) != 1:
                raise ValueError("Expected exactly one public update at the first decision")
            transcript = {**transcript, "messages": messages[:pos] + messages[pos + 1:]}
        actual = Opening.extract(transcript)
        expected_addendum = str(self.addendum or "").strip()
        actual_addendum = str(transcript.get("evaluated_addendum") or "").strip()
        if (
            not self.live
            or actual_addendum != expected_addendum
            or actual.base_hash(transcript) != self.sha256
        ):
            raise ValueError("Opening did not replay exactly")
