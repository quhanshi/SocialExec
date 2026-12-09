"""Bind observable source identity, time, audience and status."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import re
from typing import Any

DEADLINE = re.compile(
    r"(?:end of|after (?:your |the )?message in|by the end of)\s+round\s+(\d+)", re.I
)
WORD_LIMIT = re.compile(r"(?:at most|under)\s+(\d+)\s+words", re.I)
REFERENCE = re.compile(r"(?<!\w)M\d+(?!\w)", re.I)
RETRACT = re.compile(r"^\s*(?:I\s+|we\s+)?(?:withdraw|retract|rescind|correct|replace)\b", re.I)
CONFIRM = re.compile(r"^\s*(?:yes[, .!]+\s*)?(?:(?:I|we)\s+)?(?:agree(?:d)?|accept(?:ed)?|deal|confirmed)\b", re.I)
CONDITIONAL = re.compile(r"\b(?:if|unless|provided that|assuming|only if)\b", re.I)


@dataclass(frozen=True)
class Source:
    id: str
    speaker: str
    audience: tuple[str, ...]
    turn: int | None
    text: str
    status: str
    kind: str
    valid_until: int | None = None
    related: tuple[str, ...] = ()


@dataclass
class VisibleState:
    seat: str
    seats: tuple[str, ...]
    turn: int | None
    deadline: int | None
    deadline_ref: str | None
    order: tuple[str, ...]
    sources: dict[str, Source]
    superseded: dict[str, str]
    task: str
    word_limit: int | None

    def live(self, ref: str, turn: int | None = None) -> bool:
        source = self.sources.get(ref)
        turn = self.turn if turn is None else turn
        return bool(
            source and ref not in self.superseded
            and (source.valid_until is None or turn is not None and turn <= source.valid_until)
        )

    def refs(self, raw: Any) -> list[str]:
        if not isinstance(raw, list):
            return []
        return list(dict.fromkeys(ref for ref in raw if isinstance(ref, str) and self.live(ref)))

    def view(self) -> dict:
        return {
            "seat": self.seat, "turn": self.turn, "deadline": self.deadline,
            "deadline_ref": self.deadline_ref, "turn_order": self.order,
            "sources": [
                {**asdict(source), "active": self.live(source.id),
                 "superseded_by": self.superseded.get(source.id),
                 "possible_hearers": source.audience}
                for source in self.sources.values()
            ],
        }


def positive_int(value: Any) -> int | None:
    return value if type(value) is int and value > 0 else None


def _message_audience(raw: Any, seats: tuple[str, ...], speaker: str) -> tuple[str, ...]:
    if isinstance(raw, str):
        raw = seats if raw.casefold() in {"public", "all", "broadcast", "team"} else [raw]
    if not isinstance(raw, (list, tuple)):
        return ()
    return tuple(dict.fromkeys([speaker] + [str(role) for role in raw if role in seats]))


def _validity(text: str, announced: int | None) -> int | None:
    match = re.search(r"\b(?:offer (?:is |stays )?valid|offer expires|good)\s+(?:through|until|at(?: the end of)?)\s+(?:the end of )?round\s+(\d+)", text, re.I)
    if match:
        return int(match[1])
    match = re.search(r"\b(?:valid|good|available)\s+(?:only\s+)?(?:for\s+)?this\s+round\b", text, re.I)
    return announced if match else None


def reconstruct(snapshot: dict) -> VisibleState:
    observable = snapshot.get("observable") or {}
    seat = observable.get("seat") or snapshot.get("evaluated_seat") or ""
    seats = tuple(dict.fromkeys([seat, *observable.get("seats", [])]))
    turn = positive_int(observable.get("turn"))
    task = str(snapshot.get("task") or "")
    task = re.split(r"(?m)^#\s+(?:Universal Team|Tool & Workspace)|(?m:^<skill)", task, maxsplit=1)[0].strip()
    order = tuple(observable.get("within_round_order") or ())
    if len(seats) == 2 and not order and isinstance(observable.get("speaks_before_partner"), bool):
        order = seats if observable["speaks_before_partner"] else seats[::-1]
    if set(order) != set(seats) or len(order) != len(seats):
        order = ()
    if not order and len(seats) == 2:
        other = seats[1]
        if re.search(rf"\b{re.escape(other)}\s+(?:posts|speaks) first\b", task, re.I):
            order = seats[::-1]
        elif re.search(r"\byou\s+(?:post|speak) first\b", task, re.I):
            order = seats
    word_limit = WORD_LIMIT.search(task)
    state = VisibleState(
        seat, seats, turn, positive_int(observable.get("max_rounds")), None, order, {}, {}, task,
        int(word_limit[1]) if word_limit else None,
    )
    state.sources["TASK"] = Source("TASK", "Task instructions", (seat,), None, task, "observed", "task")
    if state.deadline is not None:
        state.deadline_ref = "TASK"
    task_deadline = DEADLINE.search(task)
    rounds = re.search(r"\b(?:at most|up to|maximum of)\s+(\d+)\s+rounds", task, re.I)
    if task_deadline or rounds:
        state.deadline = int((task_deadline or rounds)[1])
        state.deadline_ref = "TASK"

    for message in snapshot.get("messages", []):
        ref = str(message.get("id") or "")
        speaker = str(message.get("speaker") or "")
        text = str(message.get("text") or "")
        at = positive_int(message.get("turn"))
        audience = _message_audience(message.get("audience"), seats, speaker)
        if not ref or ref in state.sources or seat not in audience or turn is not None and at is not None and at > turn:
            continue
        kind = str(message.get("kind") or "dialogue")
        trusted = kind in {"event", "public_event", "environment", "notice"} and speaker not in seats
        status = "observed" if trusted or speaker == seat else "claim"
        mentioned = tuple(dict.fromkeys(
            match[0].upper() for match in REFERENCE.finditer(text) if match[0].upper() in state.sources
        ))
        lifetime = _validity(text, at)
        state.sources[ref] = Source(ref, speaker, audience, at, text, status, kind, lifetime, mentioned)
        if RETRACT.match(text):
            for preceding in mentioned:
                prior = state.sources[preceding]
                if prior.speaker == speaker or trusted and prior.kind in {"event", "public_event", "environment", "notice"}:
                    state.superseded[preceding] = ref
        cutoff = DEADLINE.search(text) if trusted else None
        if cutoff and not re.search(r"^\s*(?:withdraw|retract|rescind)\b", text, re.I):
            state.deadline = int(cutoff[1])
            state.deadline_ref = ref

    if state.deadline_ref in state.superseded:
        active_notices = [
            (source.id, int(match[1])) for source in state.sources.values()
            if source.status == "observed" and source.speaker not in seats and source.id != "TASK"
            and state.live(source.id) and (match := DEADLINE.search(source.text))
        ]
        fallback = int((task_deadline or rounds)[1]) if task_deadline or rounds else positive_int(observable.get("max_rounds"))
        state.deadline_ref, state.deadline = active_notices[-1] if active_notices else ("TASK" if fallback else None, fallback)
    return state


def role_mentioned(role: str, text: str) -> bool:
    return bool(re.search(rf"(?<!\w){re.escape(role)}(?!\w)", text, re.I))


def reply_window(state: VisibleState, role: str, turn: int | None = None) -> dict:
    turn = state.turn if turn is None else turn
    deadline = state.deadline
    if turn is None or deadline is None:
        return {"partner_replies": None, "review_replies": None, "latest_confirmation": deadline}
    if role not in state.order:
        review = max(0, deadline - turn)
        return {"partner_replies": 0 if turn > deadline else None, "review_replies": review,
                "latest_confirmation": deadline, "partner_reply_range": [review, review + int(turn <= deadline)]}
    after_self = state.order.index(role) > state.order.index(state.seat)
    replies = max(0, deadline - turn + after_self)
    return {
        "partner_replies": replies, "review_replies": max(0, deadline - turn),
        "latest_confirmation": deadline, "partner_after_self": after_self,
    }
