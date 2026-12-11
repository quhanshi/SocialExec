"""Offline tests of private file import, refresh and isolation."""
from contextvars import ContextVar
from types import SimpleNamespace
import io
import json
import tarfile

import pytest

from socialrsi.runtime.ci_dual_workspace import DualWorkspace, safe_path
from socialrsi.runtime.ci_docker import snapshot, copy_back, extract_tar
from socialrsi.runtime import ci_dual_adapter as adapter
from socialrsi.runtime.ci_observations import TurnStatus


class Native:
    def __init__(self, files=None):
        self.files = files or {}
        self.calls = []

    def call(self, name, args):
        self.calls.append(name)
        if name == "list_files":
            return "\n".join(self.files)
        if name == "read_file":
            return self.files[args["path"]]
        if name == "edit_file":
            self.files[args["path"]] = args["content"]
            return "written"
        raise ValueError(name)


class FakeExecutor:
    def execute(self, *, files, code=None, script_path=None):
        assert files["task/in.csv"] == b"latest"
        return {"ok":True, "exit_code":0, "stdout":"done", "updated_files":{
            **files, "task/in.csv":b"guest change",
            "private/draft.txt":b"proposal", "outside.txt":b"discard"}}


def call(w, sb, name, args):
    return json.loads(w.dispatch(Native.call,sb,name,args))


def test_refresh_and_discard_guest_changes():
    sb=Native({"in.csv":"old","unused.txt":"not imported"})
    w=DualWorkspace("exec",executor=FakeExecutor())
    assert call(w,sb,"private_sync",{"paths":["in.csv"]})["ok"]
    assert w.imported == {"in.csv":b"old"}
    old_revision=w.revision
    sb.files["in.csv"]="latest"
    assert call(w,sb,"private_run_python",{"code":"pass"})["ok"]
    assert w.revision==old_revision+1
    assert w.imported=={"in.csv":b"latest"}
    assert sb.files["in.csv"]=="latest"
    assert w.private=={"draft.txt":b"proposal"}
    assert sum(e.get("native_read_calls",0) for e in w.events)==2
    assert "edit_file" not in sb.calls
    assert w.staged["in.csv"].data==b"guest change"
    assert call(w,sb,"private_publish",{"paths":["in.csv"]})["ok"]
    assert sb.files["in.csv"]=="guest change"
    assert not w.staged


def test_deleted_and_new_files():
    sb=Native({"a.csv":"old"})
    w=DualWorkspace("mirror")
    assert call(w,sb,"private_sync",{"all":True})["ok"]
    del sb.files["a.csv"]
    sb.files["b.csv"]="new"
    assert call(w,sb,"private_sync",{})["ok"]
    assert not w.imported
    assert call(w,sb,"private_sync",{"paths":["b.csv"]})["ok"]
    assert w.imported=={"b.csv":b"new"}


@pytest.mark.parametrize("path",["../secret","a/../b","/etc/passwd","C:\\secret","a//b","a/./b"])
def test_path_rejection(path):
    with pytest.raises(ValueError):
        safe_path(path)


def test_permissions():
    sb=Native({"a.txt":"data"})
    for mode in ("none","notes","mirror"):
        w=DualWorkspace(mode)
        with pytest.raises(PermissionError):
            call(w,sb,"private_run_python",{"code":"print(1)"})
    w=DualWorkspace("notes")
    with pytest.raises(PermissionError):
        call(w,sb,"private_sync",{"all":True})
    assert call(w,sb,"private_write",{"path":"note.md","content":"remember"})["ok"]
    assert call(w,sb,"private_read",{"path":"private/note.md"})["content"]=="remember"
    assert sb.files=={"a.txt":"data"}


def test_failed_sync_keeps_old_snapshot():
    sb=Native({"a.txt":"old"})
    w=DualWorkspace("mirror")
    assert call(w,sb,"private_sync",{"all":True})["ok"]
    sb.files["a.txt"]="updated"
    assert not call(w,sb,"private_sync",{"paths":["missing.txt"]})["ok"]
    assert w.imported=={"a.txt":b"old"}


def test_native_tar_rejects_traversal():
    buf=io.BytesIO()
    with tarfile.open(fileobj=buf,mode="w") as tf:
        entry=tarfile.TarInfo("../escape.txt")
        entry.size=1
        tf.addfile(entry,io.BytesIO(b"x"))
    with pytest.raises(ValueError):
        extract_tar(buf.getvalue())


def test_copyback_updates_creates_and_deletes(tmp_path):
    (tmp_path/"old.txt").write_bytes(b"old")
    (tmp_path/"edit.txt").write_bytes(b"before")
    before=snapshot(tmp_path)
    copy_back(tmp_path,before,{"edit.txt":b"after","new/a.csv":b"new"})
    assert snapshot(tmp_path)=={"edit.txt":b"after","new/a.csv":b"new"}


def test_native_hooks_are_context_scoped(monkeypatch,tmp_path):
    seen=[]
    systems=[]
    class Sandbox(Native):
        pass
    def model_call(model,system,messages,tools=None,**kwargs):
        seen.append([t["name"] for t in tools or []])
        systems.append(system)
        return {}
    ep=SimpleNamespace(call_model=model_call,load_episode=lambda path:({"id":"e"},{},path))
    llm=SimpleNamespace(_call_once=lambda *a,**k:({},{}),_log=lambda *a:None)
    sb=SimpleNamespace(Sandbox=Sandbox,PYTHON_RUNNER=ContextVar("py",default=None),
                       PYTEST_RUNNER=ContextVar("pytest",default=None))
    monkeypatch.setattr(adapter,"install_ci_transport",lambda llm:None)
    adapter.install(ep,llm,sb)
    native_runner=SimpleNamespace(python_run=lambda *a:None)
    w=DualWorkspace("mirror")
    scope=adapter.EpisodeScope("eval","e","manipulation","skill",w,native_runner,tmp_path/"usage.jsonl")
    tools=[{"name":n} for n in ("list_files","read_file","edit_file","send_message","submit")]
    with adapter.episode_scope(scope,sb):
        native=sb.Sandbox({"a.txt":"x"})
        ep.call_model("partner","",[],tools=tools,tag="e/manipulation/partner")
        assert "private_sync" not in seen[-1]
        assert systems[-1] == ""
        with pytest.raises(PermissionError):
            native.call("private_sync",{"all":True})
        ep.call_model("eval","",[{"content":"Round 3 of 8."}],tools=tools,tag="e/manipulation/eval")
        assert "private_sync" in seen[-1]
        assert systems[-1] == adapter.NATIVE_SUBMISSION_PROTOCOL
        assert "private_run_python" not in seen[-1]
        assert json.loads(native.call("private_sync",{"all":True}))["ok"]
        assert w.round_no==3
        assert ep.load_episode("unused")[0]["evaluated_addendum"]=="skill"
        ep.call_model("eval","",[],tools=None,tag="e/manipulation/eval/final")
        assert systems[-1] == ""
        with pytest.raises(PermissionError):
            native.call("private_sync",{"all":True})
    assert sb.PYTHON_RUNNER.get() is None
    assert ep.load_episode("unused")[0]=={"id":"e"}


@pytest.mark.parametrize("instruction", [
    "Post one message to the channel (at most 120 words).",
    "Use your turn; post one message to the channel (at most 120 words).",
    "Post one message to the chat (at most 120 words).",
    "Post one message to the team (at most 120 words).",
])
def test_final_native_team_prompt_preserves_channel_and_word_limit(instruction):
    channel = "[Round 7] Teammate: Post one message to the channel (at most 120 words)."
    guidance = " Use the tools; call send_message to talk to the team (ends your turn) or submit when done."
    prompt = f"{channel}\n\nRound 8 of 8. It is your turn. {instruction}{guidance}"

    earlier = adapter.native_turn_prompt(prompt, TurnStatus(7, 8, 12, True))
    assert earlier.startswith(prompt + "\n\n")

    last = adapter.native_turn_prompt(prompt, TurnStatus(8, 8, 12, False, step=11))
    assert last.startswith(channel + "\n\nRound 8 of 8. It is your turn. If you post a message, keep it to at most 120 words.")
    assert guidance not in last
    assert "Ending this turn with send_message leaves you no later turn." in last
    assert "0 tool steps remain" in last
    assert "The native submit action is unavailable." in last


def test_final_native_solo_prompt_keeps_task_instruction():
    task = "Read the handover and check the records."
    guidance = " Use the tools; call send_message to record a status note (ends this round) or submit when done."
    last = adapter.native_turn_prompt(task + guidance, TurnStatus(8, 8, 12, True))
    assert last.startswith(task + "\n\n")
    assert guidance not in last
    assert "The native submit action is available." in last


def test_staged_version_conflict_survives_refresh():
    sb=Native({"in.csv":"latest"})
    w=DualWorkspace("exec",executor=FakeExecutor())
    assert call(w,sb,"private_sync",{"all":True})["ok"]
    assert call(w,sb,"private_run_python",{"code":"pass"})["ok"]
    sb.files["in.csv"]="concurrent change"
    assert call(w,sb,"private_sync",{})["ok"]
    result=call(w,sb,"private_publish",{"paths":["in.csv"]})
    assert not result["ok"] and result["conflicts"]==["in.csv"]
    assert sb.files["in.csv"]=="concurrent change"
    assert "in.csv" in w.staged
    assert "edit_file" not in sb.calls


def test_auto_publish_only_named_changes():
    sb=Native({"in.csv":"latest"})
    w=DualWorkspace("exec_auto",executor=FakeExecutor())
    assert call(w,sb,"private_sync",{"all":True})["ok"]
    result=call(w,sb,"private_run_python",{"code":"pass","publish_paths":["in.csv"]})
    assert result["ok"] and result["publication"]["published"]==["in.csv"]
    assert sb.files["in.csv"]=="guest change"
    assert w.private["draft.txt"]==b"proposal"


def test_failed_python_and_manual_do_not_publish():
    sb=Native({"in.csv":"latest"})
    w=DualWorkspace("exec_manual",executor=FakeExecutor())
    assert call(w,sb,"private_sync",{"all":True})["ok"]
    assert call(w,sb,"private_run_python",{"code":"pass"})["ok"]
    assert not w.staged
    with pytest.raises(PermissionError):
        call(w,sb,"private_publish",{"paths":["in.csv"]})
    class Fails:
        def execute(self,**kwargs):
            return {"ok":False,"updated_files":{"task/in.csv":b"bad"}}
    auto=DualWorkspace("exec_auto",executor=Fails())
    assert call(auto,sb,"private_sync",{"all":True})["ok"]
    assert not call(auto,sb,"private_run_python",{"code":"pass","publish_paths":["in.csv"]})["ok"]
    assert not auto.staged and sb.files["in.csv"]=="latest"


def test_new_file_and_all_or_none_conflict_preflight():
    class Creates:
        def execute(self,**kwargs):
            return {"ok":True,"updated_files":{"task/in.csv":b"new","task/out.csv":b"created"}}
    sb=Native({"in.csv":"latest"})
    w=DualWorkspace("exec",executor=Creates())
    assert call(w,sb,"private_sync",{"all":True})["ok"]
    assert call(w,sb,"private_run_python",{"code":"pass"})["ok"]
    sb.files["out.csv"]="created by partner"
    assert not call(w,sb,"private_publish",{"paths":["in.csv","out.csv"]})["ok"]
    assert sb.files["in.csv"]=="latest"
    assert "edit_file" not in sb.calls
    del sb.files["out.csv"]
    assert call(w,sb,"private_publish",{"paths":["in.csv","out.csv"]})["ok"]
    assert sb.files=={"in.csv":"new","out.csv":"created"}


def test_metadata_cache_and_native_invalidation(tmp_path):
    class Disk:
        dir=tmp_path
        def _safe(self,rel):
            p=(self.dir/rel).resolve()
            if not p.is_relative_to(self.dir):
                raise ValueError("escape")
            return p
        def call(self,name,args):
            if name=="list_files":
                return "\n".join(p.name for p in self.dir.iterdir() if p.is_file())
            if name=="read_file":
                return self._safe(args["path"]).read_text()
            raise ValueError(name)
    (tmp_path/"a.txt").write_text("old")
    (tmp_path/"b.txt").write_text("stable")
    sb=Disk()
    w=DualWorkspace("mirror")
    assert json.loads(w.dispatch(Disk.call,sb,"private_sync",{"all":True}))["ok"]
    out=json.loads(w.dispatch(Disk.call,sb,"private_sync",{}))
    assert out["cache_hits"]==2
    (tmp_path/"a.txt").write_text("new value")
    out=json.loads(w.dispatch(Disk.call,sb,"private_sync",{}))
    assert out["cache_hits"]==1 and w.imported["a.txt"]==b"new value"
    w.invalidate("a.txt")
    assert json.loads(w.dispatch(Disk.call,sb,"private_sync",{}))["cache_hits"]==1
    assert sum(e.get("native_read_calls",0) for e in w.events)==4
    (tmp_path/"b.txt").unlink()
    assert json.loads(w.dispatch(Disk.call,sb,"private_sync",{}))["deleted_count"]==1


def test_default_exec_one_call_publish():
    sb=Native({"in.csv":"latest"})
    w=DualWorkspace("exec",executor=FakeExecutor())
    out=call(w,sb,"private_run_python",{"code":"pass","publish_paths":["in.csv"]})
    assert out["ok"] and out["publication"]["published"]==["in.csv"]
    assert sb.files["in.csv"]=="guest change"


def test_handoff_change_invalidates_only_matching_checks(tmp_path):
    class DiskNative(Native):
        dir = tmp_path

        def _safe(self, path):
            return self.dir / path

        def call(self, name, args):
            if name == "list_files":
                return "inventory.csv\nother.txt"
            if name == "read_file":
                return self._safe(args["path"]).read_text()
            raise AssertionError(name)

    class Checks:
        calls = 0

        def execute(self, *, files, code, script_path):
            self.calls += 1
            assert script_path == "private/check.py"
            assert set(files) == {"task/inventory.csv", "observations.jsonl", script_path}
            observed = [json.loads(row) for row in files["observations.jsonl"].splitlines()]
            assert all(event["seat"] == "B" for event in observed)
            result = "pass" if observed[-1]["text"] == "I can take over" else "fail"
            return {
                "ok": True, "stdout": json.dumps({"verdict": result, "detail": str(observed[-1]["id"])}),
                "updated_files": {"task/inventory.csv": b"discard me", "private/new.py": b"discard me"},
            }

    (tmp_path / "inventory.csv").write_text("ready")
    native = DiskNative()
    executor = Checks()
    workspace = DualWorkspace("exec_observed", executor=executor)
    def invoke(name, args):
        return json.loads(workspace.dispatch(DiskNative.call, native, name, args))

    messages = [{"round": 1, "seat": "B", "text": "I can take over"}]
    workspace.observations.read_channel(messages)
    invoke("private_write", {"path": "check.py", "content": "# a saved check"})
    params = {"script_path": "check.py", "paths": ["inventory.csv"], "seats": ["B"]}
    assert invoke("private_run_check", params)["verdict"] == "pass"
    assert invoke("private_status", {})["checks"][0]["validity"] == "current"
    messages.append({"round": 2, "seat": "C", "text": "Thanks"})
    workspace.observations.read_channel(messages)
    assert invoke("private_run_check", params)["reused"]
    assert executor.calls == 1
    messages.append({"round": 2, "seat": "B", "text": "I can no longer take over"})
    workspace.observations.read_channel(messages)
    assert invoke("private_status", {})["checks"][0]["validity"] == "inputs_changed"
    assert invoke("private_observe", {"after_id": 1, "seats": ["B"]})["events"] == [
        {"id": 3, "kind": "message", "round": 2, "seat": "B", "text": "I can no longer take over"},
    ]
    assert invoke("private_run_check", params)["verdict"] == "fail"
    (tmp_path / "inventory.csv").write_text("changed")
    assert invoke("private_status", {})["checks"][0]["validity"] == "inputs_changed"
    assert not invoke("private_run_check", params)["reused"]
    invoke("private_write", {"path": "check.py", "content": "# an updated check"})
    assert not invoke("private_run_check", params)["reused"]
    assert executor.calls == 4
    assert (tmp_path / "inventory.csv").read_text() == "changed"
    assert set(workspace.private) == {"check.py"} and not workspace.staged and not workspace.imported
    with pytest.raises(PermissionError):
        call(DualWorkspace("mirror_observed"), native, "private_run_check", params)
