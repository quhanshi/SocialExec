"""Visible shell workspace records and small helpers for caller-defined models."""

import json
import keyword
import re
import unicodedata
from collections import deque
from copy import deepcopy
from difflib import get_close_matches
from itertools import islice
from pathlib import Path
from typing import NamedTuple

from ._evidence import Evidence
from .components import compare, distinguish, sensitivity
from .coverage import coverage


__all__ = [
    "context", "history", "events", "messages", "actions",
    "people", "rooms", "objects", "containers", "Ref", "entered",
    "matching_entries", "expect_entry", "pending", "drop_entry", "overlap",
    "mark", "evidence", "unreviewed", "confirmed",
    "replay", "bounded_search", "sensitivity", "compare", "distinguish", "coverage",
]


class Ref(NamedTuple):
    kind: str
    name: str


class _Catalog:
    def __init__(self, kind, names):
        self._kind = kind
        self._names = {name: Ref(kind, name) for name in names}
        self._aliases = {}
        for ref in self._names.values():
            normalized = unicodedata.normalize("NFKC", ref.name).casefold()
            alias = re.sub(r"[\W_]+", "_", normalized).strip("_")
            if alias.isidentifier() and not keyword.iskeyword(alias):
                self._aliases.setdefault(alias, []).append(ref)

    def __iter__(self):
        return iter(self._names.values())

    def __getitem__(self, name):
        if name in self._names:
            return self._names[name]
        suggestions = get_close_matches(name, self._names, cutoff=0.45) or self._names
        choices = ", ".join(map(repr, suggestions)) or "(none)"
        raise KeyError(f"Unknown {self._kind} {name!r}. Visible names: {choices}")

    def __getattr__(self, alias):
        if alias.startswith("_"):
            raise AttributeError(alias)
        matches = self._aliases.get(alias, ())
        if len(matches) == 1:
            return matches[0]
        if matches:
            choices = ", ".join(repr(ref.name) for ref in matches)
            raise AttributeError(f"Ambiguous {self._kind} alias {alias!r}. Index by exact name: {choices}")
        suggestions = get_close_matches(alias, self._aliases, cutoff=0.35) or self._aliases
        choices = ", ".join(suggestions) or "(none)"
        raise AttributeError(f"Unknown {self._kind} alias {alias!r}. Visible aliases: {choices}. Use catalog[name] for exact names.")


_work = Path(__file__).resolve().parents[2]
context = json.loads((_work / "context.json").read_text(encoding="utf-8"))
history = json.loads((_work / "history.json").read_text(encoding="utf-8"))
events = [
    json.loads(line)
    for line in (_work / "events.jsonl").read_text(encoding="utf-8").split("\n")
    if line.strip()
]
messages = [event for event in events if event["kind"] == "message"]
actions = [event for event in events if event["kind"] == "action"]
_notes = Evidence(messages, context.get("seat"), _work)
mark, evidence = _notes.mark, _notes.evidence
unreviewed, confirmed = _notes.unreviewed, _notes.confirmed
people = _Catalog("person", context.get("people", ()))
rooms = _Catalog("room", context.get("rooms", ()))
objects = _Catalog("object", context.get("objects", ()))
containers = _Catalog("container", context.get("containers", ()))


def _entry_args(person, room):
    if not isinstance(person, Ref) or person.kind != "person":
        raise TypeError("Use a person handle from people for the first argument")
    if not isinstance(room, Ref) or room.kind != "room":
        raise TypeError("Use a room handle from rooms for the second argument")
    return {"person": people[person.name].name, "room": rooms[room.name].name}


def matching_entries(person, room, *, after=0):
    """Return successful entry records with their original ids and receipts."""
    args = _entry_args(person, room)
    return [
        deepcopy(event) for event in actions
        if event["id"] > after
        and event["action"] == "enter_room"
        and event["ok"] is True
        and event["args"] == args
    ]


def entered(person, room, *, after=0):
    """Check for a successful entry, not current location or belief."""
    return bool(matching_entries(person, room, after=after))


_plans = _work / ".entries.json"


def pending():
    """Read locally registered entries still missing a later success receipt."""
    rows = json.loads(_plans.read_text(encoding="utf-8")) if _plans.exists() else []
    return [row for row in rows if not entered(
        people[row["person"]], rooms[row["room"]], after=row["after"],
    )]


def expect_entry(person, room):
    """Register once, after the current visible prefix. No environment action."""
    args = _entry_args(person, room)
    rows = pending()
    if not any(all(row[k] == v for k, v in args.items()) for row in rows):
        rows.append(dict(args, after=events[-1]["id"] if events else 0))
        _plans.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")


def drop_entry(person, room):
    """Withdraw a local plan without changing any observed event."""
    args = _entry_args(person, room)
    rows = [row for row in pending() if any(row[k] != v for k, v in args.items())]
    _plans.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")


def overlap(**choices):
    """Return a shared hypothetical label if two decisions admit the same reply."""
    replies = {key: [value] if isinstance(value, str) else list(value) if value is not None else []
               for key, value in choices.items()}
    result = distinguish(replies, [0], lambda key, _: replies[key], lambda key: key, limit=1)[0]
    if result["witnesses"]:
        left, right, label = result["witnesses"][0]
        return {"same_reply": label, "choices": [left, right]}
    return {"no_shared_label_in_examples": True, "unknown": [k for k, v in replies.items() if not v]}


def replay(initial, records, transition):
    """Fold transition(state, record) over records in order."""
    state = initial
    for record in records:
        state = transition(state, record)
    return state


def bounded_search(initial, expand, goal, *, max_depth, max_states, key=None, return_actions=False):
    """Return a shortest path of states within the budgets, or None.

    expand(state) yields successor states and goal(state) tests for a match.
    max_states counts the initial state and each yielded successor, including repeats.
    Pass key(state) to skip revisiting states with the same hashable key.
    With return_actions=True yield (action, next_state) pairs. The result is a
    tuple of actions, empty when already at the goal. None means no plan found.
    """
    if type(max_depth) is not int or max_depth < 0:
        raise ValueError("max_depth must be a nonnegative integer")
    if type(max_states) is not int or max_states < 1:
        raise ValueError("max_states must be a positive integer")

    frontier = deque([(initial, () if return_actions else (initial,))])
    seen = {key(initial)} if key is not None else set()
    remaining = max_states - 1
    while frontier:
        state, path = frontier.popleft()
        if goal(state):
            return path
        depth = len(path) if return_actions else len(path) - 1
        if depth >= max_depth or remaining == 0:
            continue
        for item in islice(expand(state), remaining):
            remaining -= 1
            if return_actions:
                if not isinstance(item, (tuple, list)) or len(item) != 2:
                    raise ValueError("With return_actions=True yield (action, next_state) pairs")
                step, successor = item
            else:
                step = successor = item
            if key is not None:
                label = key(successor)
                if label in seen:
                    continue
                seen.add(label)
            frontier.append((successor, (*path, step)))
    return None
