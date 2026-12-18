"""Run the seat API through a scripted model, never contact a provider."""
import json

import pytest

from socialrsi.agents.tool_loop import run_private_chat_turn
from socialrsi.workspace.errors import SandboxInfrastructureError
from socialrsi.workspace.shell import BASH_TOOL, ShellWorkspace
from socialrsi.workspace.shell_backend import ShellExecResult
from socialrsi.workspace.shell_views import chat_view


class Backend:
    def __init__(self):
        self.seen = []
        self.options = {}

    def run(self, command, files, inputs, lib):
        self.seen.append((files, inputs, lib))
        attrs = dict(command=command, stdout="ok", stderr="", exit_code=0, elapsed_s=1,
                     truncated=False, timed_out=False)
        attrs.update(self.options)
        return ShellExecResult(**attrs), {**files, "check.py": command.encode(), "_runs/last.err": b"fake"}


def view(turn=1, seat="A"):
    rows = [{"seat": "B", "text": "before"}, {"seat": "B", "round": 2, "text": "after"}]
    return chat_view(rows, round_no=turn, seat=seat)


def test_only_visible_inputs_and_per_seat_files():
    backend = Backend()
    ws = ShellWorkspace(episode="one", seat="A", backend=backend)
    with pytest.raises(RuntimeError):
        ws.dispatch("bash", {"command": "ls"})
    ws.begin_turn(**view())
    backend.options.update(stderr="w" * 1000 + "KeyError", exit_code=1)
    result = ws.dispatch("bash", {"command": "try"})
    assert "Preview" in result and "KeyError" in result and "48 stderr chars" in result and len(result) < 1100
    assert ws.files == {"check.py": b"try"}
    assert b"after" not in backend.seen[0][1]["events.jsonl"]
    with pytest.raises(ValueError):
        ws.begin_turn(**view())
    with pytest.raises(ValueError):
        ws.begin_turn(**view(2, "B"))
    ws.begin_turn(**view(2))
    backend.options.clear()
    assert ws.dispatch("bash", {"command": "retry"}) == "exit=0\nok"
    prior, inputs, lib = backend.seen[1]
    assert b"after" in inputs["events.jsonl"] and "w/__init__.py" in lib
    assert prior["_runs/last.sh"] == b"try" and len(prior["_runs/last.err"]) == 1008
    assert ws.audit[0]["input_sha256"] != ws.audit[1]["input_sha256"]
    assert ws.audit[1]["call"] == 1
    for episode, seat in [("one", "B"), ("two", "A")]:
        other = ShellWorkspace(episode=episode, seat=seat, backend=backend)
        other.begin_turn(**view(1, seat))
        other.dispatch("bash", {"command": "ls"})
        assert backend.seen[-1][0] == {}


def test_rejections_and_rollbacks():
    backend = Backend()
    ws = ShellWorkspace(episode="one", seat="A", backend=backend, max_calls=5)
    for key in ("context", "history", "events"):
        bad = view()
        row = bad[key] if key == "context" else bad[key][0]
        row["private"] = "hidden"
        with pytest.raises(ValueError):
            ws.begin_turn(**bad)
    ws.begin_turn(**view())
    assert "Expected" in ws.dispatch("bash", {"command": "ok", "env": {}})
    assert not backend.seen
    ws.dispatch("bash", {"command": "saved"})
    for options in (dict(snapshot_error="invalid file"), dict(timed_out=True, exit_code=None)):
        backend.options = options
        assert "discarded" in ws.dispatch("bash", {"command": "replace"})
        assert ws.files == {"check.py": b"saved"}
    backend.options = dict(sandbox_error=True, error_message="unavailable")
    with pytest.raises(SandboxInfrastructureError, match="unavailable"):
        ws.dispatch("bash", {"command": "replace"})
    assert "limit reached" in ws.dispatch("bash", {"command": "again"})
    assert ws.files == {"check.py": b"saved"} and len(backend.seen) == 4


def test_scripted_private_turn():
    ws = ShellWorkspace(episode="one", seat="A", backend=Backend())
    ws.begin_turn(**view())
    replies = iter([{"tool_calls": [{"id": "1", "name": "bash", "input": {"command": "ls"}}]},
                    {"text": "public answer"}])

    def scripted(*args, tools, **kwargs):
        assert tools == [BASH_TOOL]
        return {**next(replies), "usage": {"input_tokens": 10, "output_tokens": 4}}

    turn = run_private_chat_turn(
        call_model=scripted, model="offline", system="s", messages=view()["history"],
        tools=[BASH_TOOL], allowed_tool_names={"bash"}, dispatch_tool=ws.dispatch,
    )
    assert turn.response["text"] == "public answer"
    assert turn.tool_events[0]["output"] == "exit=0\nok"
    assert json.loads(json.dumps(ws.manifest()))["library_sha256"]["w/components.py"]


def test_history_survives_log_rotation_and_never_auto_runs():
    class Recorder:
        def run(self, command, files, inputs, library):
            calls.append((command, dict(files), inputs))
            code = int(command.endswith("# bad"))
            return ShellExecResult(command, "", "", code, False, False, 1), files

    calls = []
    ws = ShellWorkspace(episode="one", seat="A", backend=Recorder())
    ws.begin_turn(**chat_view([{"seat": "B", "text": "B +5"}], round_no=1, seat="A"))
    assert 'split() = ["B","+5"]' in ws.turn_hint() and "after" not in ws.turn_hint()
    reader = "python -c 'print(open(\"events.jsonl\").read())'"
    for cmd in (reader, reader + " # bad", "python -c 'print(123)'", "ls", "pwd"):
        ws.dispatch("bash", {"command": cmd})
    ws.begin_turn(**view(2))
    assert "_runs/previous.sh" in ws.turn_hint() and len(calls) == 5
    ws.dispatch("bash", {"command": "bash _runs/previous.sh"})
    assert calls[-1][1]["_runs/previous.sh"] == b"pwd"
    assert reader.encode() in calls[-1][1]["_runs/history.txt"]
    assert b"after" in calls[-1][2]["events.jsonl"]
    assert "_runs/previous.sh" not in ws.files


def test_deepseek_text_closing_keeps_receipts_without_tool_messages():
    seen = []
    def model(name, system, history, *, tools, **opts):
        seen.append(history)
        usage = {"input_tokens": 40, "output_tokens": 9, "reasoning_tokens": 3}
        if tools:
            return {"tool_calls": [{"id": "1", "name": "bash", "input": {"command": "python solve.py"}}],
                    "usage": usage, "reasoning_content": "hidden"}
        assert [m["role"] for m in history] == ["user"]
        text = history[-1]["content"]
        assert "python solve.py" in text and "answer=42" in text and "hidden" not in text
        assert text.endswith("submit JSON")
        return {"text": "42", "usage": usage, "text_diagnostics": {"raw_chars": 2, "clean_chars": 2}}

    turn = run_private_chat_turn(
        call_model=model, model="deepseek-test", system="s", messages=[dict(role="user", content="question")],
        tools=[BASH_TOOL], allowed_tool_names={"bash"}, dispatch_tool=lambda *_: "answer=42",
        max_private_steps=1, closing_prompt="submit JSON")
    assert len(seen) == 2 and turn.response["text"] == "42"
    assert turn.call_records[-1]["text_diagnostics"]["clean_chars"] == 2
    assert turn.budget["input_tokens"] == 80 and turn.budget["output_tokens"] == 18
    assert turn.budget["reasoning_tokens"] == 6 and turn.budget["total_tokens"] == 98
