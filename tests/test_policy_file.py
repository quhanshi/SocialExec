"""File edits are data. No policy is executed on the host."""
import json
import os

import pytest

from socialrsi.workspace.policy_file import FileError, PolicyFile
from socialrsi.experiments.socialexec_skill import file_tools as live


def edit(old, new):
    return dict(old_string=old, new_string=new)


def test_exact_edits_read_versions_and_revert():
    file = PolicyFile("a = 1\r\nb = 2\r\n")
    before = file.apply({"tool": "Read"})
    assert before["content"] == "a = 1\nb = 2\n"
    cmd = dict(file="rules.py", version=before["version"], edits=[edit("a = 1", "a = 7"), edit("7", "9")])
    after = file.apply(json.dumps(cmd))
    assert file.apply(dict(tool="Read", start_line=1, end_line=1))["content"] == "a = 9\n"
    with pytest.raises(FileError, match="stale"):
        file.apply(cmd)
    assert file.apply({"tool": "Run"}, run=len)["result"] == len(file.source)
    assert file.version == after["version"]
    assert file.apply({"tool": "Revert"})["version"] == before["version"]
    assert file.apply({"tool": "Revert"})["version"] == after["version"]


@pytest.mark.parametrize("bad", [
    {"edits": [edit("'aaa'", "1"), edit("'aaa'", "2")]},  # second change has no match
    {"edits": [edit("aa", "c")]},  # overlapping matches
    {"edits": [edit("", "z")]},
    {"edits": [edit("zzz", "")]},
    {"edits": [{"old_string": "a", "new_string": 1}]},
    {"edits": [edit("a = ", "a = (")]},
    {"edits": [], "move": "run"},
    {"tool": "Write", "content": "a = 1\0"},
    {"tool": "Write", "content": "é" * 12},
    {"tool": "Write", "content": ""},
    {"tool": "Write", "file": "../rules.py", "content": "b=1"},
    {"tool": "Read", "start_line": True},
    {"tool": "Read", "file": "llm.toml"},
    {"tool": "Run", "command": "unknown"},
    '{"tool":"Write","content":"a=1","content":"b=2"}',
    '{"tool":"Write","content":"a=1"',
    '["x"]',
])
def test_bad_edits_leave_both_slots_intact(bad):
    file = PolicyFile("a = 1", limit=20)
    file.apply({"code": "a = 'aaa'"})
    initial = file.source, file.previous, file.version
    with pytest.raises(FileError):
        file.apply(bad)
    assert (file.source, file.previous, file.version) == initial


def test_permission_error_after_first_change_rolls_back_entire_batch():
    def validate(body):
        if "forbidden" in body:
            raise FileError("denied")

    file = PolicyFile("v = 1", validate=validate)
    with pytest.raises(FileError, match="edit 2"):
        file.apply(dict(edits=[edit("1", "2"), edit("3", "4")]))
    with pytest.raises(FileError, match="denied"):
        file.apply(dict(edits=[edit("1", "2"), edit("v", "forbidden")]))
    assert file.source == "v = 1" and file.previous is None
    with pytest.raises(FileError, match="no previous"):
        file.apply({"tool": "Revert"})


def test_live_edits_target_latest_draft_and_never_authorize():
    old = "def decide(x): return None"
    draft = "def decide(x): return {'p':0.5}"
    view = dict(active_rule=old, previous_rule="base", draft_code=draft)
    def request(cmd, trial=0):
        def ask(s, t, i, messages, eligible):
            assert json.loads(messages[1]["content"])["file_version"] == live.current(view).version
            return json.dumps(cmd)

        msgs = [dict(role="system", content="instructions"), dict(role="user", content=json.dumps(view))]
        return json.loads(live.with_files(ask)("s", 1, trial, msgs, False))

    assert request(dict(edits=[edit("0.5", "0.8")])) == dict(edit="test", code=draft.replace("0.5", "0.8"))
    assert request(dict(tool="Revert")) == dict(edit="test", code=old)
    assert request(dict(tool="Run")) == dict(edit="test", code=draft)
    assert json.loads(request(dict(tool="Read"))["file_feedback"])["content"] == draft
    for cmd in (dict(tool="Write", content=old, edit="install", auto=True, move="run"),
                dict(edits=[edit("None", "1")]), dict(tool="Write", content="#" * 2401)):
        assert set(request(cmd)) == {"file_feedback"}
    assert "file_feedback" in request(dict(tool="Run"), trial=2)
    decision = dict(edit="install", tested="ticket", move="run", auto=False)
    assert request(decision, trial=2) == decision


def test_live_editor_cannot_unfreeze_base_or_send_actions_on_failure():
    ws = object.__new__(live.Workspace)  # Local feedback must not need a sandbox session.
    for raw in ('{"tool":"Run"}', '{"tool":"Read","file":"llm.toml"}',
                '{"tool":"Edit","edits":[],"move":"run","auto":true}',
                '{"edit":"install","edit":"keep"}', '{"tool":"Run","bad":NaN}'):
        msgs = [dict(role="system", content="guide"),
                dict(role="user", content='{"active_rule":"base","previous_rule":null}')]
        cmd = live.with_files(lambda *args: raw)("scenario", 1, 0, msgs, False)
        assert set(ws.send("answer", json.loads(cmd))) == {"rejected"}


@pytest.mark.skipif(os.environ.get("LOOP_DOCKER_TESTS") != "1", reason="isolated guest required")
def test_live_guest_checks_the_expanded_draft_before_authorization():
    # Synthetic seat input only. No game, advance(), outcome, secret, network or model call.
    from socialrsi.experiments.socialexec_skill.history import batch, runtime
    job = next(batch.panel(1, "rhs"))[1]
    seat = job.data.evaluated_seat
    obs = dict(state=dict(role=seat, seat=seat, people=2, round=1, round_no=1, max_rounds=50,
                          cumulative_payoff=0, round_history=[]), history=[])
    code = 'def decide(x): return {"move":{"action":0},"p":0.5}'
    with live.Workspace(job.data) as ws:
        review = ws.send("begin", obs)
        ws.verify(review)
        tickets = []

        def ask(s, turn, i, msgs, eligible):
            assert not ws.active and ws.previous is None
            if i == 0:
                return json.dumps(dict(tool="Write", content=code))
            view = json.loads(msgs[1]["content"])
            tickets.append(view["pytest"]["ticket"])
            if i == 1:
                return json.dumps(dict(edits=[edit("0.5", "0.8")]))
            assert view["draft_code"] == code.replace("0.5", "0.8")
            return json.dumps(dict(edit="install", tested=tickets[-1], move="run", auto=False))

        result, attempts = runtime.decide(job, ws, obs, review, live.with_files(ask))
        assert len(attempts) == 3 and len(set(tickets)) == 2
        assert result["changed"] and ws.active == code.replace("0.5", "0.8")
