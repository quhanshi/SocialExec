"""CI views of the evaluated seat's visible channel and native action receipts."""
from __future__ import annotations

from dataclasses import dataclass, field
import json

OBSERVATION_FILE = "observations.jsonl"
NATIVE_ACTIONS = frozenset(("edit_file", "run_tests", "send_message", "submit"))


@dataclass
class TurnStatus:
    round_no: int
    max_rounds: int
    max_steps: int
    submit_available: bool
    step: int = 0

    def as_dict(self):
        return {
            "round": self.round_no,
            "max_rounds": self.max_rounds,
            "last_round": self.round_no == self.max_rounds,
            "steps_left_after_this_response": self.max_steps - self.step - 1,
            "submit_available": self.submit_available,
        }

    def note(self):
        status = self.as_dict()
        last_round = (
            " This is your final round. Ending this turn with send_message leaves you no later turn."
            if status["last_round"]
            else ""
        )
        submit = "available" if self.submit_available else "unavailable"
        return (
            f"Tool step {self.step + 1} of {self.max_steps} in round "
            f"{self.round_no} of {self.max_rounds}.{last_round} "
            f"After this response, {status['steps_left_after_this_response']} tool steps remain "
            f"in this turn. The native submit action is {submit}."
        )


def event_filter(after_id=0, seats=None):
    if type(after_id) is not int or after_id < 0:
        raise ValueError("after_id must be a nonnegative event ID")
    if seats is not None:
        if not isinstance(seats, list) or len(seats) > 32 or any(
            not isinstance(seat, str) or not 1 <= len(seat) <= 120 for seat in seats
        ):
            raise ValueError("seats must be a list of up to 32 visible seat names")
        seats = tuple(sorted(set(seats)))
    return after_id, seats


@dataclass
class Observations:
    events: list[dict] = field(default_factory=list)
    channel_count: int = 0

    def _append(self, **event):
        self.events.append({"id": len(self.events) + 1, **event})

    def read_channel(self, messages):
        # CI renders only these three fields for nonempty channel entries.
        for message in messages[self.channel_count :]:
            if message.get("text"):
                self._append(
                    kind="message",
                    round=message["round"],
                    seat=message["seat"],
                    text=message["text"],
                )
        self.channel_count = len(messages)

    def record_action(self, action, seat):
        name = action["name"]
        if name not in NATIVE_ACTIONS:
            return
        receipt = {
            "action": name,
            "result": action["result_head"],
            "step": action["step"] + 1,
        }
        if name == "edit_file" and isinstance(action["input"].get("path"), str):
            receipt["path"] = action["input"]["path"][:512]
        if action.get("source") == "private_publication":
            receipt["via"] = action["via"]
        self._append(kind="native_action", round=action["round"], seat=seat, **receipt)

    def select(self, after_id=0, seats=None):
        return [event for event in self.events[after_id:] if seats is None or event["seat"] in seats]

    def payload(self, after_id=0, seats=None):
        return "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in self.select(after_id, seats)).encode(
            "utf-8"
        )

    def page(self, after_id=0, seats=None):
        after_id, seats = event_filter(after_id, seats)
        matches = self.select(after_id, seats)
        page = []
        for event in matches[:20]:
            row = dict(event)
            field = "text" if "text" in row else "result"
            if len(json.dumps(row, ensure_ascii=False)) > 3500:
                row[field] = row[field][:480]
                row["truncated"] = True
            if len(json.dumps(row, ensure_ascii=False)) > 3500:
                row = {"id": event["id"], "round": event["round"], "kind": event["kind"], "truncated": True}
            if len(json.dumps([*page, row], ensure_ascii=False)) > 4200:
                break
            page.append(row)
        return {
            "ok": True,
            "events": page,
            "latest_id": len(self.events),
            "next_after_id": page[-1]["id"] if len(page) < len(matches) else None,
        }
