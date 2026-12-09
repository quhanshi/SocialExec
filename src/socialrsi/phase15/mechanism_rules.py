"""Public timing and publication rules for the mechanism diagnostic."""

from __future__ import annotations

from dataclasses import dataclass
import re

from .engine_state import VisibleState

ONE_MESSAGE = re.compile(
    r"\b(?:one message per person per round|each round every member posts one message|"
    r"each (?:member|person|participant|seat) (?:posts|sends|speaks) (?:one message|once) per round|"
    r"each (?:member|person|participant|seat) gets one (?:message|turn) (?:in each|per) round)\b", re.I,
)
REPLACEABLE = re.compile(
    r"(?:\b(?:last|latest)\b[^.\n]{0,150}\b(?:by|before|through)\b[^.\n]{0,80}\b(?:round|cutoff|deadline)\b[^.\n]*"
    r"|\b(?:may|can)\s+(?:replace|revise|update)\b[^.\n]{0,120}\b(?:deadline|cutoff)\b[^.\n]*)", re.I,
)
WALL_CLOCK = re.compile(
    r"\b(?:within|in the next)\s+(\d+)\s+(minutes?|hours?|days?)\b", re.I
)
FORMAT_LINE = re.compile(r"\bline\s+['\u2018\u201c\"]([A-Z][A-Z ]{1,39}:)([^'\u2019\u201d\"]*)['\u2019\u201d\"]")
START = re.compile(r"\b(?:arrives?|starts?)\s+at\s+([A-Za-z][\w -]+)\s+at\s+(\d{2}:\d{2})\b", re.I)
TRAVEL = re.compile(r"(?im)^\s*-\s*Travel minutes from\s+([^:\n]+):\s*([^\n]+)")
AVAILABILITY = re.compile(
    r"(?im)^\s*-\s*([^:\n]+?) will be at ([^:\n]+?) from "
    r"(\d{2}:\d{2}) to (\d{2}:\d{2}); meet \1 for at least (\d+) minutes"
)
MEETING_LINE = re.compile(r"([^,\n]+),\s*([^,\n]+),\s*(\d{2}:\d{2})\s*[-–]\s*(\d{2}:\d{2})")


@dataclass(frozen=True)
class PublicRules:
    turn: int | None
    deadline: int | None
    order: tuple[str, ...]
    seat: str
    posted: frozenset[str]
    one_message: bool
    replacement_rule: str | None
    header: str | None
    inline_value: bool
    wall_clock: tuple[int, str] | None
    authorized_to_publish: bool

    def reply_options(self, actor: str, sent: int) -> tuple[tuple[int, int], ...]:
        """Return (receipt round, first usable own round) for supported orders."""
        if actor == self.seat:
            return ()
        if self.order and actor in self.order:
            after = self.order.index(actor) > self.order.index(self.seat)
            if self.one_message and sent == self.turn and actor in self.posted:
                return ((sent + 1, sent + 1 + after),)
            return ((sent + (not after), sent + 1),)
        earlier = ((sent, sent + 1),) if sent != self.turn or actor not in self.posted or not self.one_message else ()
        return (*earlier, (sent + 1, sent + 1), (sent + 1, sent + 2))


def public_rules(state: VisibleState) -> PublicRules:
    task = state.task
    one_message = bool(ONE_MESSAGE.search(task))
    replacement = REPLACEABLE.search(task)
    header = FORMAT_LINE.search(task)
    clock = WALL_CLOCK.search(task)
    publisher = re.search(r"\bOnly ([A-Z][\w -]*?) (?:posts?|publishes?|sends?|may post|can post)\b", task)
    authorized = publisher is None or publisher[1].strip().casefold() in {state.seat.casefold(), "you"}
    return PublicRules(
        state.turn, state.deadline, state.order, state.seat, frozenset(
            source.speaker for source in state.sources.values()
            if source.kind in {"chat", "dialogue"} and source.turn == state.turn
        ), one_message, replacement[0] if replacement else None, header[1] if header else None,
        bool(header and "<" in header[2]), (int(clock[1]), clock[2]) if clock else None,
        authorized,
    )


def _minute(value: str) -> int | None:
    hour, minute = map(int, value.split(":"))
    return hour * 60 + minute if hour < 24 and minute < 60 else None


def publication_error(message: str, task: str, rules: PublicRules) -> str | None:
    if not rules.authorized_to_publish:
        return "the public task designates another publishing seat"
    if not message.strip():
        return "no concrete publication text was supplied"
    if not rules.header:
        return None
    first, _, body = message.strip().partition("\n")
    if rules.inline_value:
        value = first.removeprefix(rules.header).strip()
        if not first.startswith(rules.header) or not value:
            return f"public format requires {rules.header} followed by an option"
        options = re.search(r"(?im)^Options:\s*\n((?:[ \t]*-\s*[^\n]+\n?)+)", task)
        if options and value not in [line.strip().removeprefix("-").strip() for line in options[1].splitlines()]:
            return "publication names an option outside the public list"
        return None
    if first.strip() != rules.header or not body.strip():
        return f"public format requires {rules.header} on its own line and a body"
    start = START.search(task)
    if not start or not TRAVEL.search(task) or not AVAILABILITY.search(task):
        return None
    return _itinerary_error(body, task, start)


def _itinerary_error(body: str, task: str, start: re.Match) -> str | None:
    place, time = start.groups()
    prior_place, prior_end = place.casefold(), _minute(time)
    known = {name.casefold(): (place.casefold(), _minute(lo), _minute(hi), int(duration))
             for name, place, lo, hi, duration in AVAILABILITY.findall(task)}
    travel = {
        source.strip().casefold(): {
            place.strip().casefold(): int(minutes)
            for place, minutes in re.findall(r"([^,]+?)\s+(\d+)(?:,|\.|$)", table)
        } for source, table in TRAVEL.findall(task)
    }
    seen = set()
    for line in body.strip().splitlines():
        meeting = MEETING_LINE.fullmatch(line.strip())
        if not meeting:
            return "a meeting line does not match the public itinerary format"
        name, place, lo, hi = (value.strip().casefold() for value in meeting.groups())
        begin, end = _minute(lo), _minute(hi)
        if name not in known:
            return "itinerary includes a meeting without a parsed public availability window"
        if name in seen or prior_end is None or begin is None or end is None or begin >= end:
            return "itinerary contains duplicate meetings or invalid times"
        actual_place, earliest, latest, duration = known[name]
        if actual_place != place or earliest is None or latest is None or begin < earliest or end > latest or end - begin < duration:
            return "a meeting violates its public place, availability, or minimum duration"
        distance = 0 if place == prior_place else travel.get(prior_place, {}).get(place)
        if distance is None or prior_end + distance > begin:
            return "travel to a meeting does not fit the public itinerary"
        prior_place, prior_end = place, end
        seen.add(name)
    return None
