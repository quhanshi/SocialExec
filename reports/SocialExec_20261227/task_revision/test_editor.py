"""Scripted replies only. Model code is treated as text outside the isolated guest."""
from contextlib import closing
import json
import os

import pytest

from reports.SocialExec_20261227.task_revision import editor, revise
from socialrsi.workspace.policy_file import FileError

SOURCE = """class Rules(Program):
    def suggest(self, c, rows):
        return self.fallback(c, rows)

    def fallback(self, c, rows):
        return rows[0]['action']

    def selftest(self):
        assert self.fallback(None, [{'action': 1}, {'action': 2}]) == 1
"""
GOAL = "任务目标\n按目标检查选择逻辑"
EDIT = {"file": "rules.py", "edits": [{"old_string": "rows[0]", "new_string": "rows[0 if rows else -1]"}]}


def checked(text):
    assert text.count("def selftest(") == 1
    assert text.endswith(SOURCE[SOURCE.index("    def selftest"):])
    return "ok"


def test_feedback_uses_previous_version_then_successfully_applies():
    draft = editor.RulesEditor(SOURCE, GOAL, check=checked)
    before = draft.file.version

    def ask(step, msgs):
        user = msgs[1]["content"]
        assert GOAL in user and "def selftest" not in user
        assert before in user
        if step == 1:
            return '{"edits":[{"old_string":"rows","new_string":"x"}]}', "stop"
        if step == 2:
            assert "ambiguous" in user
            return '{"tool":"Read","start_line":4,"end_line":6}', "stop"
        assert "def fallback" in user and "def suggest" not in user
        return json.dumps(EDIT), "stop"

    result = draft.revise(ask)
    assert result["status"] == "candidate"
    assert result["source"] == SOURCE.replace("rows[0]", "rows[0 if rows else -1]")
    assert len(result["log"]) == 3


def test_initial_write_and_revision_are_compatible_but_tests_remain_locked():
    author = editor.RulesEditor.create("example", check=checked)
    msgs = author.messages(3)
    assert "Write" in msgs[0]["content"] and "example" in msgs[1]["content"]
    assert author.step(json.dumps(dict(tool="Write", content=SOURCE)))
    assert author.full(author.file.source) == SOURCE
    draft = editor.RulesEditor(SOURCE, GOAL, check=checked)
    with pytest.raises(FileError, match="read-only"):
        draft.step(json.dumps(dict(tool="Write", content=SOURCE.replace("== 1", "== 2"))))
    for illegal in ("import os\n", "def other(): pass\n", "class Wrong: pass\n"):
        with pytest.raises(FileError):
            draft.step(json.dumps(dict(tool="Write", content=illegal)))
    assert draft.file.previous is None
    assert draft.step(json.dumps({"code": draft.file.source.replace("rows[0]", "rows[-1]")}))
    assert draft.step('{"tool":"Revert"}')
    assert draft.full(draft.file.source) == SOURCE


def test_check_rejection_truncation_and_unfinished_drafts_are_not_candidates():
    def reject(text):
        raise FileError("selftest failed")

    broken = editor.RulesEditor(SOURCE, GOAL, check=reject)
    with pytest.raises(FileError, match="selftest failed"):
        broken.step(json.dumps(EDIT))
    assert broken.file.source == broken.original and broken.file.previous is None
    draft = editor.RulesEditor(SOURCE, GOAL, check=checked)
    with pytest.raises(FileError, match="incomplete"):
        draft.step(json.dumps(EDIT), "length")
    assert draft.file.source == draft.original
    result = draft.revise(lambda i, m: (json.dumps(dict(EDIT, more=True)), "stop"), steps=1)
    assert result["status"] == "incomplete" and result["source"] == SOURCE
    assert draft.file.source == draft.original and draft.file.previous is None


def test_oversized_prompt_keeps_goal_and_allows_a_smaller_read():
    source = SOURCE.replace("    def suggest", "    #" + "\\" * 15100 + "\n    def suggest")
    draft = editor.RulesEditor(source, GOAL, check=checked)
    user = draft.messages(3)[1]["content"]
    assert GOAL in user and "smaller line range" in user and draft.file.version in user
    assert not draft.step('{"tool":"Read","start_line":3,"end_line":4}')
    assert "def suggest" in draft.messages(2)[1]["content"]


def test_meter_receipts_and_resume_are_per_reply(tmp_path):
    class Script:
        def ask(self, name, step, trial, msgs):
            assert step <= 3 and trial == revise.TRIAL
            raw = json.dumps(EDIT if step != 2 else {"tool": "Run"})
            payload = revise.gateway.wire(msgs, trial)
            db.execute("INSERT INTO req(scenario,turn,trial,sig,body,state,answer,finish) "
                       "VALUES(?,?,?,?,?,'ok',?,?)", (name, step, trial, revise.sha(payload), payload, raw,
                                                      "length" if step == 1 else "stop"))
            return raw

    with closing(revise.ledger.open_db(tmp_path)) as db:
        result = revise.submit(db, Script(), "test", editor.RulesEditor(SOURCE, GOAL, check=checked))
        assert result["status"] == "candidate" and len(result["log"]) == 3
        assert result["log"][1]["result"] == "ok"
        replay = type("Replay", (), {"ask": staticmethod(revise.ledger.offline(db))})
        assert revise.submit(db, replay, "test", editor.RulesEditor(SOURCE, GOAL, check=checked)) == result


@pytest.mark.skipif(os.environ.get("LOOP_DOCKER_TESTS") != "1", reason="isolated guest required")
def test_real_guest_failed_selftest_does_not_commit():
    initial = editor.RulesEditor.create()
    assert initial.step(json.dumps(dict(tool="Write", content=SOURCE)))
    assert initial.file.source == SOURCE
    draft = editor.RulesEditor(SOURCE, GOAL)
    assert not draft.step('{"tool":"Run"}')
    assert draft.feedback["result"] == "ok"
    with pytest.raises(FileError, match="AssertionError"):
        draft.step('{"edits":[{"old_string":"rows[0]","new_string":"rows[-1]"}]}')
    with pytest.raises(FileError, match="cannot load Rules"):
        draft.step('{"edits":[{"old_string":"def fallback(self, c, rows)","new_string":"def fallback(self, c, rows=unknown)"}]}')
    assert draft.file.previous is None
    assert draft.step(json.dumps(EDIT))
    assert draft.step('{"tool":"Revert"}')
    assert draft.full(draft.file.source) == SOURCE
