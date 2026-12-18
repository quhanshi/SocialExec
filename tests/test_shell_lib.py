import importlib.util
import json
import runpy
import sys
from itertools import repeat
from pathlib import Path

import pytest

from socialrsi.workspace.shell import guest_files

SHELL_LIB = Path(__file__).resolve().parents[1] / "src/socialrsi/workspace/shell_lib"


def _entry(event_id, room, ok):
    return {
        "id": event_id,
        "kind": "action",
        "action": "enter_room",
        "args": {"person": "Olivia", "room": room},
        "ok": ok,
        "receipt": "Success: Olivia entered a room",
    }


@pytest.fixture
def guest(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    context = {
        "round": 4,
        "people": ["Olivia", "Jo Li", "Jo-Li"],
        "rooms": ["Main Hall", "Study"],
        "objects": ["Red Key"],
        "containers": ["Drawer"],
    }
    history = [{"role": "user", "content": "Where did Olivia enter?"}]
    events = [
        {"id": 1, "kind": "message", "speaker": "Olivia", "text": "Hi\u2028there"},
        _entry(2, "Main Hall", True),
        _entry(3, "Study", False),
        _entry(4, "Main Hall", None),
    ]
    (tmp_path / "context.json").write_text(json.dumps(context), encoding="utf-8")
    (tmp_path / "history.json").write_text(json.dumps(history), encoding="utf-8")
    (tmp_path / "events.jsonl").write_text(
        "\n".join(json.dumps(event, ensure_ascii=False) for event in events) + "\n",
        encoding="utf-8",
    )
    package = tmp_path / "lib/w/__init__.py"
    for name, blob in guest_files().items():
        path = tmp_path / "lib" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(blob)
    spec = importlib.util.spec_from_file_location("w", package)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "w", module)
    spec.loader.exec_module(module)
    return module


def test_visible_records_and_star_import(guest):
    exports = {}
    exec("from w import *", exports)
    assert exports["context"]["round"] == 4
    assert exports["history"] == [{"role": "user", "content": "Where did Olivia enter?"}]
    assert exports["messages"][0]["text"] == "Hi\u2028there"
    assert [row["id"] for row in exports["events"]] == [1, 2, 3, 4]
    assert [row["id"] for row in exports["actions"]] == [2, 3, 4]
    assert "Path" not in exports


def test_catalog_handles_suggestions_and_collisions(guest):
    assert guest.people.olivia == guest.Ref("person", "Olivia")
    assert guest.rooms.main_hall == guest.rooms["Main Hall"]
    assert guest.objects.red_key.kind == "object"
    assert guest.containers.drawer.kind == "container"
    assert guest.people["Jo Li"] != guest.people["Jo-Li"]
    with pytest.raises(AttributeError, match="main_hall"):
        guest.rooms.hal
    with pytest.raises(AttributeError, match="Ambiguous.*Jo Li.*Jo-Li"):
        guest.people.jo_li
    with pytest.raises(KeyError, match="Main Hall"):
        guest.rooms["Main Hal"]


def test_entered_requires_a_matching_success_after_the_event_id(guest):
    assert guest.entered(guest.people.olivia, guest.rooms.main_hall, after=1)
    assert not guest.entered(guest.people.olivia, guest.rooms.main_hall, after=2)
    assert not guest.entered(guest.people.olivia, guest.rooms.study)
    assert not guest.entered(guest.people["Jo Li"], guest.rooms.main_hall)
    with pytest.raises(TypeError, match="person handle"):
        guest.entered("Olivia", guest.rooms.main_hall)
    with pytest.raises(TypeError, match="room handle"):
        guest.entered(guest.people.olivia, guest.containers.drawer)


def test_receipts_preserve_ids_and_inputs(guest):
    pair = guest.people.olivia, guest.rooms.main_hall
    guest.actions.append(_entry(8, "Main Hall", True))
    hits = guest.matching_entries(*pair, after=2)
    assert hits == [guest.actions[-1]]
    hits[0]["args"]["room"] = "Other"
    assert guest.entered(*pair, after=2)


def test_annotations_link_original_messages_and_reject_non_message_ids(guest):
    assert guest.unreviewed() == guest.messages
    for bad in (True, 0, "1", 2, 99):
        with pytest.raises(ValueError, match="visible message"):
            guest.mark(bad, ready=True)
    for bad in (1, "no", []):
        with pytest.raises(ValueError, match="unknown"):
            guest.mark(1, ready=bad)
    guest.messages[0]["text"] = "what if"
    guest.mark(1, ready=True, signed=True)
    assert guest.evidence()["ready"]["text"] == "Hi\u2028there"
    assert guest.confirmed("ready", "signed")
    guest.mark(1, ready=None)
    assert not guest.confirmed("ready") and "signed" not in guest.evidence()
    guest.mark(1)
    assert not guest.unreviewed() and not guest.evidence()


def test_new_message_blocks_confirmation_and_source_change_invalidates_marks(guest):
    from w._evidence import Evidence

    source = dict(id=1, speaker="Lee", text="ok")
    first = Evidence([source], "self")
    first.mark(1, ready=True)
    assert first.confirmed("ready")
    later = Evidence([source, dict(id=2, speaker="Lee", text="withdrawn")], "self")
    assert not later.confirmed("ready") and later.unreviewed()[0]["id"] == 2
    later.mark(2, ready=False)
    later.mark(1, ready=True)
    assert later.evidence()["ready"]["id"] == 2 and not later.confirmed("ready")
    for changed in [dict(source, speaker="Other"), dict(source, text="no")]:
        with pytest.raises(ValueError, match="Source changed"):
            Evidence([changed], "self").confirmed("ready")


def test_search_action_path_and_budget(guest):
    def expand(n):
        return [("add", n+1), ("double", n*2)]

    def plan(goal, depth=3, budget=20):
        return guest.bounded_search(2, expand, lambda n: n == goal, max_depth=depth,
                                    max_states=budget, key=int, return_actions=True)

    assert plan(5) == ("double", "add")
    assert plan(2, 0) == ()
    assert plan(5, 1) is None and plan(5, budget=2) is None
    assert guest.bounded_search(0, lambda n: [("x", n+1)], bool, max_depth=1, max_states=2) == (0, ("x", 1))


def test_replay_and_sensitivity_use_caller_transitions(guest):
    def decide(items):
        records = items.values() if isinstance(items, dict) else items
        return guest.replay("", records, lambda state, item: state + item[0])

    evidence = [["a"], ["b"]]
    assert guest.sensitivity(evidence, decide, {0: ["x"]}) == {
        "baseline": "ab", "without": ["b", "a"], "replaced": {0: "xb"},
    }
    assert guest.sensitivity({"one": ["a"], "two": ["b"]}, decide) == {
        "baseline": "ab", "without": {"one": "b", "two": "a"}, "replaced": {},
    }

    def mutate(items):
        return [record.pop() for record in items]

    replacement = ["x"]
    assert guest.sensitivity(evidence, mutate, {0: replacement})["replaced"] == {0: ["x", "b"]}
    assert evidence == [["a"], ["b"]]
    assert replacement == ["x"]


def test_file_plans_use_only_later_matching_receipts(guest):
    pair = guest.people.olivia, guest.rooms.main_hall
    guest.expect_entry(*pair)
    guest.expect_entry(*pair)
    guest.actions.extend([_entry(5, "Main Hall", False), _entry(6, "Study", True)])
    assert guest.pending() == [{"person": "Olivia", "room": "Main Hall", "after": 4}]
    guest.drop_entry(*pair)
    assert guest.pending() == []
    guest.expect_entry(*pair)
    guest.actions.append(_entry(7, "Main Hall", True))
    assert guest.pending() == []


def test_shared_hypothetical_reply_and_unknown(guest):
    assert guest.overlap(go=["done", "ok"], stop=["done", "failed"]) == {
        "same_reply": "done", "choices": ["go", "stop"],
    }
    assert guest.overlap(go=["done"], stop=None)["unknown"] == ["stop"]


def test_bounded_search_depth_shortest_path_and_state_budget(guest):
    graph = {0: [1, 2], 1: [3], 2: [4], 3: [4], 4: []}

    def search(depth):
        return guest.bounded_search(0, graph.__getitem__, lambda n: n == 4, max_depth=depth, max_states=10)

    assert search(2) == (0, 2, 4)
    assert search(1) is None
    assert guest.bounded_search({}, list, lambda state: state == {}, max_depth=0, max_states=1) == ({},)
    seen = []

    def repeat_state(state):
        for successor in repeat(state):
            seen.append(successor)
            yield successor

    assert guest.bounded_search(0, repeat_state, bool, max_depth=3, max_states=4, key=int) is None
    assert seen == [0, 0, 0]


def test_examples_run(guest, capsys):
    runpy.run_path(str(SHELL_LIB / "examples/receipts.py"))
    assert "('Olivia', 'Main Hall')" in capsys.readouterr().out
    runpy.run_path(str(SHELL_LIB / "examples/what_if.py"))
    output = capsys.readouterr().out
    assert "'baseline': True" in output
    assert "(0, 1, 3)" in output
