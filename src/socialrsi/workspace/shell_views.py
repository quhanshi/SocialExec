"""Project seat-visible observations into the Bash helper's input files."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
from typing import Any

from socialrsi.core.models import SeatView


_ENTITIES = ("people", "rooms", "objects", "containers")
_RECEIPT_PREFIX = "Environment receipt: "
_RECEIPT_SUFFIX = "\nChoose your next action or finish."
_CHAT_KINDS = (None, "evaluated", "partner", "scripted", "event")


def _public_text(message: Mapping[str, Any]) -> str | None:
    content = message.get("content")
    if (
        message.get("role") in ("user", "assistant")
        and isinstance(content, str)
        and not message.get("tool_calls")
        and not message.get("function_call")
    ):
        return content
    return None


def ncp_view(visible: SeatView, native_actions: Sequence[str]) -> dict[str, Any]:
    """Use the controller's public view and derive events from acknowledged actions."""
    extra = visible.extra_visible
    context = {
        **{key: list(extra[key]) for key in _ENTITIES},
        "round": visible.round_no,
        "seat": visible.seat_name,
        "goals": list(extra["goals"]),
        "calls_used": extra["calls_used"],
        "max_native_calls": extra["max_native_calls"],
    }
    history = [
        {"role": message["role"], "content": content}
        for message in visible.visible_messages
        if (content := _public_text(message)) is not None
    ]
    events = []
    # Match adjacent original messages, so filtering an internal row cannot create a pair.
    messages = visible.visible_messages
    for previous, following in zip(messages, messages[1:]):
        if previous.get("role") != "assistant" or following.get("role") != "user":
            continue
        command, reply = _public_text(previous), _public_text(following)
        if command is None or reply is None or not reply.startswith(_RECEIPT_PREFIX):
            continue
        try:
            payload = json.loads(command)
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue
        action, args = payload.get("action"), payload.get("args")
        if action not in native_actions or not isinstance(args, dict):
            continue
        if not all(isinstance(value, str) for value in args.values()):
            continue
        receipt = reply.removeprefix(_RECEIPT_PREFIX).removesuffix(_RECEIPT_SUFFIX)
        ok = {"Success": True, "Failed": False, "Error": False}.get(receipt.partition(":")[0])
        events.append({
            "id": len(events) + 1,
            "kind": "action",
            "action": action,
            "args": args,
            "ok": ok,
            "receipt": receipt,
        })
    return {"context": context, "history": history, "events": events}


def chat_view(
    messages: Sequence[Mapping[str, Any]], *, round_no: int, seat: str,
) -> dict[str, Any]:
    """Project CI public channel rows or a seat's already-visible text transcript."""
    people = [seat]
    context = {"people": people, "rooms": [], "objects": [], "containers": [], "round": round_no, "seat": seat}
    history = []
    events = []
    for message in messages:
        kind = message.get("kind")
        message_round = message.get("round")
        if kind not in _CHAT_KINDS or (isinstance(message_round, int) and message_round > round_no):
            continue
        if "role" in message:
            content = _public_text(message)
            role = message["role"]
            speaker = seat if role == "assistant" else "channel"
        else:
            content = message.get("text")
            speaker = message.get("seat")
            if not isinstance(speaker, str) or not speaker.strip():
                speaker = "channel"
            role = "assistant" if speaker == seat else "user"
        if not isinstance(content, str) or not content.strip():
            continue
        if kind != "event" and speaker != "channel" and speaker not in people:
            people.append(speaker)
        history.append({"role": role, "content": content})
        events.append({"id": len(events) + 1, "kind": "message", "speaker": speaker, "text": content})
    return {"context": context, "history": history, "events": events}
