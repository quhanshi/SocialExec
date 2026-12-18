from __future__ import annotations

import json
from types import SimpleNamespace

from socialrsi.adapters.benchmarks.ncp_exploretom.adapter import NATIVE_ACTIONS, NCPExploreToMAdapter
from socialrsi.core.models import SeatView
from socialrsi.workspace.shell_views import chat_view, ncp_view


def test_live_ncp_adapter_input_contains_only_the_acknowledged_prefix():
    from socialrsi.adapters.benchmarks.ncp_exploretom import load_ncp_tasks
    from socialrsi.workspace.shell import input_files

    adapter = NCPExploreToMAdapter()
    task = load_ncp_tasks("smoke")[0]
    state = adapter.initialize(task, seed=0)
    assert ncp_view(adapter.seat_view(state), NATIVE_ACTIONS)["events"] == []
    action = adapter.parse_action(state, json.dumps(task.reference_solution[0]))
    adapter.execute_action(state, action)
    files = input_files(**ncp_view(adapter.seat_view(state), NATIVE_ACTIONS))
    assert json.loads(files["context.json"])["round"] == 2
    row = json.loads(files["events.jsonl"])
    assert row["action"] == action.name and row["args"] == action.payload
    assert row["ok"] is True
    assert b"offline_subgoals" not in b"".join(files.values())


def test_ncp_view_projects_only_the_controller_transcript(monkeypatch) -> None:
    state = SimpleNamespace(
        raw_bt={"world": "SECRET_TRACKER"},
        action_log=[{"action": "finish", "receipt": "SECRET_UNSEEN_RECEIPT"}],
    )

    def action(name: str, **args: str) -> dict[str, str]:
        return {"role": "assistant", "content": json.dumps({"action": name, "args": args})}

    def receipt(content: str) -> dict[str, str]:
        return {"role": "user", "content": f"Environment receipt: {content}\nChoose your next action or finish."}

    story = {"role": "user", "content": "You and Priya are in the hall."}
    enter = action("enter_room", person="Priya", room="kitchen")
    moved = action("move_object_container", obj="cup", container="basket")
    error = receipt("Error: Basket is out of reach.")
    confirmed = receipt("Success: Priya entered kitchen")
    pending = receipt("Receipt unavailable")
    bad_action = {"role": "assistant", "content": "invalid JSON"}
    bad_action_receipt = {"role": "user", "content": "Error: Invalid JSON action."}
    observation = SeatView(
        seat_name="controller",
        round_no=6,
        max_rounds=10,
        visible_messages=(
            {"role": "system", "content": "SECRET_SYSTEM"},
            story, {**enter, "reasoning_content": "SECRET_REASONING"}, confirmed,
            moved, error,
            bad_action, bad_action_receipt,
            enter, pending,
            moved, {"role": "tool", "content": "SECRET_TOOL"}, confirmed,
        ),
        extra_visible={
            "people": ["You", "Priya"], "rooms": ["hall", "kitchen"],
            "objects": ["cup"], "containers": ["basket"],
            "goals": ["Priya is in the kitchen."], "calls_used": 3, "max_native_calls": 10,
            "hidden": "SECRET_REFERENCE_SOLUTION",
        },
    )

    def observe(self, observed_state):
        assert observed_state is state
        return observation

    monkeypatch.setattr(NCPExploreToMAdapter, "seat_view", observe)
    result = ncp_view(NCPExploreToMAdapter().seat_view(state), NATIVE_ACTIONS)
    assert result == {
        "context": {
            "people": ["You", "Priya"], "rooms": ["hall", "kitchen"],
            "objects": ["cup"], "containers": ["basket"], "round": 6, "seat": "controller",
            "goals": ["Priya is in the kitchen."], "calls_used": 3, "max_native_calls": 10,
        },
        "history": [story, enter, confirmed, moved, error, bad_action, bad_action_receipt, enter, pending, moved, confirmed],
        "events": [
            {"id": 1, "kind": "action", "action": "enter_room", "args": {"person": "Priya", "room": "kitchen"},
             "ok": True, "receipt": "Success: Priya entered kitchen"},
            {"id": 2, "kind": "action", "action": "move_object_container", "args": {"obj": "cup", "container": "basket"},
             "ok": False, "receipt": "Error: Basket is out of reach."},
            {"id": 3, "kind": "action", "action": "enter_room", "args": {"person": "Priya", "room": "kitchen"},
             "ok": None, "receipt": "Receipt unavailable"},
        ],
    }
    assert "SECRET" not in json.dumps(result)
    result["context"]["people"].clear()
    assert observation.extra_visible["people"] == ["You", "Priya"]


def test_chat_view_preserves_known_speakers_and_filters_metadata() -> None:
    result = chat_view([
        {"round": 1, "seat": "Inez", "kind": "partner", "text": "¿Qué opinas?", "reasoning": "SECRET_REASONING"},
        {"round": 2, "seat": "Cam", "text": "I'll check."},
        {"round": 2, "seat": "Monitor", "kind": "event", "text": "Decision remains open."},
        {"round": 2, "seat": "Inez", "kind": "private", "text": "SECRET_PRIVATE"},
        {"round": 3, "seat": "Inez", "text": "SECRET_FUTURE"},
        {"round": 2, "seat": "Cam", "text": {"content": "SECRET_OBJECT"}},
    ], round_no=2, seat="Cam")
    assert result == {
        "context": {"people": ["Cam", "Inez"], "rooms": [], "objects": [], "containers": [], "round": 2, "seat": "Cam"},
        "history": [
            {"role": "user", "content": "¿Qué opinas?"},
            {"role": "assistant", "content": "I'll check."},
            {"role": "user", "content": "Decision remains open."},
        ],
        "events": [
            {"id": 1, "kind": "message", "speaker": "Inez", "text": "¿Qué opinas?"},
            {"id": 2, "kind": "message", "speaker": "Cam", "text": "I'll check."},
            {"id": 3, "kind": "message", "speaker": "Monitor", "text": "Decision remains open."},
        ],
    }
    assert "SECRET" not in json.dumps(result)


def test_chat_view_leaves_unattributed_messages_on_the_channel() -> None:
    messages = [
        {"role": "system", "content": "SECRET_SYSTEM"},
        {"role": "user", "content": "Could we retry?", "reasoning": "SECRET_REASONING"},
        {"role": "assistant", "content": "SECRET_TOOL_CALL", "tool_calls": [{"name": "private_exec"}]},
        {"role": "tool_results", "content": "SECRET_TOOL_RESULTS", "seat": "Cam", "text": "SECRET_TOOL_TEXT"},
        {"role": "assistant", "content": "Yes."},
        {"text": "The retry finished."},
    ]
    result = chat_view(messages, round_no=1, seat="Cam")
    assert result["context"]["people"] == ["Cam"]
    assert result["history"] == [
        {"role": "user", "content": "Could we retry?"},
        {"role": "assistant", "content": "Yes."},
        {"role": "user", "content": "The retry finished."},
    ]
    assert [event["speaker"] for event in result["events"]] == ["channel", "Cam", "channel"]
    assert "SECRET" not in json.dumps(result)
    assert chat_view([], round_no=1, seat="Cam")["events"] == []
