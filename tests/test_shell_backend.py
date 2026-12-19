from __future__ import annotations

import io
import sys
import tarfile

import pytest

from socialrsi.workspace import shell_backend
from socialrsi.workspace.sandbox import check_docker_sandbox_ready
from socialrsi.workspace.shell_backend import ShellBackend


def test_host_capture_bounds_both_streams():
    captured = shell_backend._capture(
        [sys.executable, "-c", "import sys; print('x'*1000000); print('y'*1000000, file=sys.stderr)"],
        timeout=5,
        stdout_limit=64,
    )
    assert captured.exit_code == 0
    assert captured.stdout == b"x" * 64
    assert captured.stderr == b"y" * shell_backend._STDERR_LIMIT
    assert captured.truncated


@pytest.mark.parametrize("name", ["../escaped.md", "history.json", "events.jsonl/nested", "a\\b",
                                  "lib/w.py", "private/data", ".socialexec-command"])
def test_invalid_private_path_prevents_docker_execution(monkeypatch, name):
    def unexpected(*args, **kwargs):
        pytest.fail("Docker invoked with invalid workspace input")

    monkeypatch.setattr(shell_backend, "_capture", unexpected)
    before = {name: b"data"}
    result, after = ShellBackend().run("true", before, {}, {})
    assert result.sandbox_error
    assert after == before


@pytest.mark.parametrize(
    ("name", "member_type"),
    [("../escape", tarfile.REGTYPE), ("link", tarfile.SYMTYPE), ("link", tarfile.LNKTYPE)],
)
def test_host_archive_reader_rejects_invalid_members(name, member_type):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as archive:
        info = tarfile.TarInfo(name)
        info.type = member_type
        info.linkname = "previous"
        archive.addfile(info)
    with pytest.raises(ValueError):
        shell_backend._read_archive(buf.getvalue())


def test_host_archive_reader_rejects_interrupted_export():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as archive:
        info = tarfile.TarInfo("note.txt")
        info.size = 3
        archive.addfile(info, io.BytesIO(b"old"))
    with pytest.raises(ValueError, match="Incomplete"):
        shell_backend._read_archive(buf.getvalue()[:1024])


def test_unavailable_docker_leaves_workspace_unchanged(monkeypatch):
    calls = []

    def unavailable(args, **kwargs):
        calls.append(args)
        raise FileNotFoundError("docker executable missing")

    monkeypatch.setattr(shell_backend, "_capture", unavailable)
    before = {"note.md": b"old"}
    result, after = ShellBackend().run("printf compromised > note.md", before, {}, {})
    assert result.sandbox_error
    assert "docker executable missing" in result.error_message
    assert [call[:3] for call in calls] == [["docker", "image", "inspect"]]
    assert after == before


@pytest.fixture(scope="module")
def docker_shell():
    backend = ShellBackend()
    readiness = check_docker_sandbox_ready(backend.image)
    if not readiness["ready"]:
        pytest.skip(readiness["reason"])
    return backend


def test_docker_shell_uses_fresh_inputs_and_keeps_nonzero_edits(docker_shell):
    library = {
        "w/__init__.py": b"value = 17\n",
        "README.md": b"Library instructions\n",
        "examples/sample.py": b"import w; print(w.value)\n",
    }
    files = {"check.py": b"import w; print(w.value)\n", "old.md": b"old"}
    inputs = {"history.json": b'"first"\n', "events.jsonl": b'{}\n', "context.json": b'{}\n'}
    result, updated = docker_shell.run(
        "pwd; python -c 'import w; print(w.value)'; python check.py; "
        "cat /work/lib/README.md history.json /work/events.jsonl /work/context.json; "
        "printf changed > history.json; printf log > _runs/result.log; printf kept > result.log; "
        "rm old.md; touch /tmp/retained; exit 124",
        files,
        inputs,
        library,
    )
    assert not result.sandbox_error, result.error_message
    assert not result.timed_out and result.exit_code == 124
    assert result.stdout == '/work\n17\n17\nLibrary instructions\n"first"\n{}\n{}\n'
    assert result.stderr.count("Permission denied") == 2
    assert {shell_backend.guest_path(k): v for k, v in updated.items()} == {
        "check.py": files["check.py"], "result.log": b"kept", "/tmp/retained": b"",
    }

    result, persisted = docker_shell.run(
        "test -e /tmp/retained && cat history.json result.log; "
        "test -x /bin/bash",
        updated,
        {**inputs, "history.json": b'"second"\n'},
        library,
    )
    assert not result.sandbox_error, result.error_message
    assert result.exit_code == 0 and result.stdout == '"second"\nkept'
    assert persisted == updated


def test_tmp_scripts_survive_calls_and_turns_only_for_their_workspace(docker_shell):
    from socialrsi.workspace.shell import ShellWorkspace

    def start(seat):
        ws = ShellWorkspace(episode="test", seat=seat, backend=docker_shell)
        ws.begin_turn(context={"seat": seat, "round": 1}, history=[], events=[])
        return ws

    ws = start("P0")
    cmd = ("mkdir -p /tmp/sub/empty; echo 'print(42)' >/tmp/sub/test.py; "
           "echo tmp >/tmp/result; echo work >result")
    assert ws.dispatch("bash", {"command": cmd}).startswith("exit=0")
    assert set(ws.audit[-1]["changed"]) == {"/tmp/sub/test.py", "/tmp/result", "result"}
    cmd = "test -d /tmp/sub/empty && python /tmp/sub/test.py && cat /tmp/result result"
    assert ws.dispatch("bash", {"command": cmd}) == "exit=0\n42\ntmp\nwork"
    ws.begin_turn(context={"seat": "P0", "round": 2}, history=[], events=[])
    assert "/tmp/sub/test.py" in ws.turn_hint()
    assert ".socialexec-tmp" not in ws.turn_hint()
    cmd = "python /tmp/sub/test.py && rm /tmp/result"
    assert ws.dispatch("bash", {"command": cmd}) == "exit=0\n42"
    assert ws.audit[-1]["deleted"] == ["/tmp/result"]
    assert ws.dispatch("bash", {"command": "test ! -e /tmp/result"}).startswith("exit=0")
    other = start("P1")
    assert other.dispatch("bash", {"command": "test ! -e /tmp/sub/test.py"}).startswith("exit=0")


def test_docker_python_supports_local_module_and_explicit_library_priority(docker_shell):
    result, _ = docker_shell.run(
        """python -c 'import w; print(w.value)' && python -P -c 'import w; print(w.value)'""",
        {"w.py": b"value = 'local'\n"},
        {},
        {"w/__init__.py": b"value = 'library'\n"},
    )
    assert result.exit_code == 0 and result.stdout == "local\nlibrary\n"


def test_work_root_and_legacy_alias_share_one_snapshot(docker_shell):
    first, files = docker_shell.run(
        "printf one > /work/log.txt; printf two >> /work/private/log.txt; "
        "printf scratch > lib/tmp; cat log.txt; exit 1", {}, {}, {})
    assert first.stdout == "onetwo" and first.exit_code == 1
    assert "Permission denied" in first.stderr
    assert files == {"log.txt": b"onetwo"}
    second, updated = docker_shell.run(
        "test ! -e lib/tmp && cat /work/log.txt && cat /work/private/log.txt", files, {}, {})
    assert second.stdout == "onetwoonetwo" and second.exit_code == 0 and updated == files


def test_docker_shell_clips_output_and_keeps_valid_files(docker_shell):
    result, updated = docker_shell.run(
        "python -c 'import sys; print(\"x\"*1000000 + \"END\"); print(\"y\"*1000000, file=sys.stderr)'; "
        "printf yes > output.txt",
        {}, {}, {},
    )
    assert not result.sandbox_error, result.error_message
    assert result.exit_code == 0 and result.truncated
    assert len(result.stdout) == shell_backend._STDOUT_LIMIT
    assert result.stdout.endswith("END\n") and "output omitted" in result.stdout
    assert len(result.stderr) == shell_backend._STDERR_LIMIT
    assert updated == {"output.txt": b"yes"}


def test_docker_shell_handles_full_command_size_and_stops_background_processes(docker_shell):
    suffix = "\nsleep 60 &\nprintf done > result.txt"
    command = "#" + "x" * (shell_backend.MAX_COMMAND_BYTES - len(suffix) - 1) + suffix
    result, updated = docker_shell.run(command, {}, {}, {})
    assert not result.sandbox_error, result.error_message
    assert result.exit_code == 0
    assert updated == {"result.txt": b"done"}


@pytest.mark.parametrize(
    "command",
    [
        "ln -s /etc/passwd symlink.txt",
        "ln -s /etc/passwd /tmp/symlink.txt",
        "truncate -s 3M /tmp/oversize.txt",
        "unlink private && ln -s /tmp private",
        "printf unsafe > /work/outside.txt; ln /work/outside.txt hardlink.txt",
        "mkfifo pipe",
        "truncate -s 3M oversize.txt",
    ],
)
def test_docker_shell_rejects_unsafe_private_snapshots(docker_shell, command):
    before = {"note.md": b"old"}
    result, after = docker_shell.run(f"printf changed > note.md; echo reached; {command}", before, {}, {})
    assert result.exit_code == 0
    assert result.stdout == "reached\n"
    assert result.snapshot_error
    assert not result.sandbox_error
    assert after == before


def test_docker_shell_timeout_discards_changes(docker_shell):
    before = {"note.md": b"old"}
    backend = ShellBackend(image=docker_shell.image, timeout_s=1.5)
    result, after = backend.run("printf changed > note.md; sleep 30", before, {}, {})
    assert result.timed_out, result.error_message
    assert not result.sandbox_error
    assert result.exit_code is None
    assert after == before


def test_docker_seat_repair_and_reuse_on_new_evidence(docker_shell, monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from experiments.workspace.bash.build_handoff import stage
    from socialrsi.workspace.shell import ShellWorkspace

    ws = ShellWorkspace(episode="portable", seat="You", backend=docker_shell)
    ws.begin_turn(**stage("01", 1))

    def bash(command):
        return ws.dispatch("bash", {"command": command})

    output = bash("""cat > check.py <<'PY'
from w import *
print(entered(people.mina, rooms.main_hall, after=2), len(pending()))
PY
python check.py""")
    assert "Ambiguous" in output
    repaired = bash("""grep -q Ambiguous _runs/last.err &&
sed -i "s/rooms.main_hall/rooms['Main Hall']/" check.py &&
python -c 'from w import *; expect_entry(people.mina, rooms["Main Hall"])' &&
python check.py""")
    assert repaired == "exit=0\nFalse 1"
    ws.begin_turn(**stage("01", 2))
    assert bash("python check.py") == "exit=0\nTrue 0"
    assert ws.audit[-1]["changed"] == {}


def test_docker_new_message_requires_review_without_rewriting_script(docker_shell):
    from socialrsi.workspace.shell import ShellWorkspace
    from socialrsi.workspace.shell_views import chat_view

    ws = ShellWorkspace(episode="review", seat="Alex", backend=docker_shell)
    rows = [{"seat": "Lee", "text": "已签字"}]
    ws.begin_turn(**chat_view(rows, round_no=1, seat="Alex"))
    result = ws.dispatch("bash", {"command": """cat > check.py <<'PY'
from w import *
print(confirmed('signed'), [m['id'] for m in unreviewed()])
PY
python -c 'from w import mark; mark(1, signed=True)' && python check.py"""})
    assert result == "exit=0\nTrue []"
    original = ws.files["check.py"]
    rows.append({"seat": "Lee", "text": "撤回签字，待复查"})
    ws.begin_turn(**chat_view(rows, round_no=2, seat="Alex"))
    assert ws.dispatch("bash", {"command": "python check.py"}) == "exit=0\nFalse [2]"
    result = ws.dispatch("bash", {"command": """python -c 'from w import mark; mark(2, signed=None)' && python check.py"""})
    assert result == "exit=0\nFalse []"
    assert ws.files["check.py"] == original


def test_docker_previous_inline_reader_uses_latest_records(docker_shell):
    from socialrsi.workspace.shell import ShellWorkspace
    from socialrsi.workspace.shell_views import chat_view

    ws = ShellWorkspace(episode="previous", seat="Alex", backend=docker_shell)
    rows = [{"seat": "Lee", "text": "first"}]
    ws.begin_turn(**chat_view(rows, round_no=1, seat="Alex"))
    cmd = "python -c 'from w import messages; print(messages[-1][\"text\"])'"
    assert ws.dispatch("bash", {"command": cmd}) == "exit=0\nfirst"
    rows.append({"seat": "Lee", "text": "second"})
    ws.begin_turn(**chat_view(rows, round_no=2, seat="Alex"))
    assert ws.dispatch("bash", {"command": "bash _runs/previous.sh"}) == "exit=0\nsecond"
    assert ws.files == {}


def test_normal_python_files_imports_caches_and_state_survive(docker_shell):
    from socialrsi.workspace.shell import ShellWorkspace
    from socialrsi.workspace.shell_views import chat_view
    ws = ShellWorkspace(episode="normal", seat="A", backend=docker_shell)
    ws.begin_turn(**chat_view([dict(seat="B", text="ready")], round_no=1, seat="A"))
    def bash(command):
        return ws.dispatch("bash", {"command": command})
    assert bash("""mkdir -p empty src/.pytest_cache
echo cache > src/.pytest_cache/tmp
echo 'x=42' > src/helper.py
echo 'import helper; print(helper.x)' > src/main.py
printf '#!/bin/bash\\npython src/main.py\\n' > go.sh
chmod +x go.sh
python -c 'from w import mark; mark(1, ready=True)'
python -m py_compile src/main.py""") == "exit=0"
    assert not any("cache" in path for path in ws.files)
    assert bash("""test -d empty && ./go.sh && cd src &&
python -c 'from w import confirmed; print(confirmed("ready"))'""") == "exit=0\n42\nTrue"
    assert bash("chmod -x go.sh; rmdir empty") == "exit=0"
    assert bash("test ! -x go.sh && test ! -d empty") == "exit=0"


def test_pipe_failure_not_advertised_as_previous_success(docker_shell):
    from socialrsi.workspace.shell import ShellWorkspace
    from socialrsi.workspace.shell_views import chat_view
    ws = ShellWorkspace(episode="pipe", seat="A", backend=docker_shell)
    ws.begin_turn(**chat_view([], round_no=1, seat="A"))
    cmd = "python -c 'raise KeyError(123)' 2>&1 | tail -3"
    output = ws.dispatch("bash", {"command": cmd})
    assert output.startswith("exit=1") and "KeyError" in output
    ws.begin_turn(**chat_view([], round_no=2, seat="A"))
    assert "_runs/previous.sh" not in ws.turn_hint()
    assert "Permission denied" in ws.dispatch("bash", {"command": "echo change > _runs/last.sh"})


def test_plain_bash_has_identical_records_but_no_preinstalled_w(docker_shell):
    from socialrsi.workspace.shell import ShellWorkspace
    from socialrsi.workspace.shell_views import chat_view

    rows = [{"seat": "Lee", "text": "received"}]
    view = chat_view(rows, round_no=1, seat="Alex")
    seen = []
    for enabled in (False, True):
        ws = ShellWorkspace(episode="arms", seat="Alex", backend=docker_shell, with_library=enabled)
        ws.begin_turn(**view)
        result = ws.dispatch("bash", {"command": """python - <<'PY'
import importlib.util, json
print(bool(importlib.util.find_spec('w')),json.loads(open("events.jsonl").read())["text"])
PY"""})
        assert result == f"exit=0\n{enabled} received"
        assert bool(ws.manifest()["library_sha256"]) is enabled
        seen.append(ws.audit[0]["input_sha256"])
    assert seen[0] == seen[1]
