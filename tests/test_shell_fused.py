"""Bounded host-side framing and atomic commit tests. No daemon is involved."""
import io
import json
import subprocess
import sys
import tarfile

import pytest
from socialrsi.workspace import shell_backend as shell

KEY = b"0" * 32
IMAGE = "sha256:" + "1" * 64
REPORT = json.dumps(dict(exit_code=7, stdout="one\ntwo", stderr="diagnosis", truncated=False)).encode() + b"\n"


def capture(body, timeout=10, limit=32):
    script = "import sys,time; out=sys.stdout.buffer; err=sys.stderr.buffer; " + body
    return shell._capture([sys.executable, "-I", "-S", "-B", "-c", script],
                          timeout=timeout, stdout_limit=limit, marker=KEY)


def test_json_newline_and_arbitrary_archive_bytes():
    data = b"\x00\xff\r\nabc"
    r = capture(f"out.write({KEY + REPORT + data!r}); err.write(b'export failure'); sys.exit(65)")
    assert r.command_json == REPORT
    assert r.stdout == data and r.stderr == b"export failure" and r.exit_code == 65
    assert not r.truncated


def test_result_limit_and_archive_limit_are_independent(monkeypatch):
    monkeypatch.setattr(shell, "_RESULT_LIMIT", len(REPORT))
    r = capture(f"out.write({KEY + REPORT!r} + b'a'*100000); err.write(b'x'*100000)")
    assert r.command_json == REPORT and r.truncated and r.stdout == b"a" * 32
    assert r.stderr == b"x" * shell._STDERR_LIMIT
    monkeypatch.setattr(shell, "_RESULT_LIMIT", len(REPORT)-1)
    with pytest.raises(shell.DockerSandboxUnavailableError):
        capture(f"out.write({KEY + REPORT!r})")


@pytest.mark.parametrize("data", [b"", b"wrong\n", b"1"*32+REPORT, KEY+REPORT.rstrip(b"\n")])
def test_empty_partial_or_wrong_frame_is_not_a_status(data):
    with pytest.raises(shell.DockerSandboxUnavailableError):
        capture(f"out.write({data!r})")


def test_missing_frame_preserves_startup_diagnostic():
    with pytest.raises(shell.DockerSandboxUnavailableError, match="fixture unavailable"):
        capture("err.write(b'fixture unavailable'); sys.exit(1)")


def test_command_timeout_precedes_complete_report():
    with pytest.raises(subprocess.TimeoutExpired):
        capture(f"out.write({KEY!r}); out.flush(); time.sleep(6)", timeout=0.3)


def test_export_deadline_starts_at_report_not_command_deadline(monkeypatch):
    monkeypatch.setattr(shell, "_EXPORT_TIMEOUT", 0.15)
    r = capture(f"out.write({KEY + REPORT!r}); out.flush(); time.sleep(6)", timeout=10)
    assert r.command_json == REPORT and r.exit_code != 0 and b"timed out" in r.stderr


def tar_blob():
    dest = io.BytesIO()
    with tarfile.open(fileobj=dest, mode="w") as archive:
        header = tarfile.TarInfo("new")
        header.size = 3
        header.mode = 0o755
        archive.addfile(header, io.BytesIO(b"new"))
    return dest.getvalue()


@pytest.mark.parametrize("scenario", [
    "ok", "bad_report", "invalid_snapshot", "export_error", "archive_overflow",
    "partial_archive", "cleanup_failure", "command_timeout", "export_timeout",
])
def test_result_and_rollback(monkeypatch, scenario):
    class Sandbox:
        def __init__(self, *, image, name_prefix):
            assert image == IMAGE
            self.container_name = "fixture"

        def start(self):
            return dict(image_id=IMAGE, network_mode="none", user="1000:1000", readonly_rootfs=True,
                        cap_drop=["ALL"], security_opt=["no-new-privileges:true"])

        def cleanup(self):
            seen.append("cleanup")
            return scenario != "cleanup_failure"

    def inject(sandbox, data, **kwargs):
        seen.append("inject")
        command_file = data[shell._COMMAND_FILE]
        assert command_file[32:] == b"exit 7"
        keys.append(command_file[:32])

    def docker(args, *, timeout, stdout_limit, marker):
        seen.append("exec")
        assert timeout == 20 and stdout_limit == shell._ARCHIVE_LIMIT
        assert shell._RUN_COMMAND in args and shell._EXPORT_FILES in args
        assert marker == keys[0] and marker.decode() not in " ".join(args)
        if scenario == "command_timeout":
            raise subprocess.TimeoutExpired(args, timeout)
        code = {"invalid_snapshot":65, "export_error":1, "export_timeout":-1}.get(scenario, 0)
        data = tar_blob()
        if scenario == "partial_archive":
            data = data[:1024]
        return shell._Captured(code, data, b"export diagnostic", scenario == "archive_overflow",
                               b"{}" if scenario == "bad_report" else REPORT)

    seen, keys = [], []
    monkeypatch.setattr(shell, "IsolatedDockerSandbox", Sandbox)
    monkeypatch.setattr(shell, "inject_raw_tar", inject)
    monkeypatch.setattr(shell, "_capture", docker)
    before = shell.ShellFiles({"old":b"old"})
    before.directories.add("empty")
    before.executables.add("old")
    result, after = shell.ShellBackend(IMAGE).run("exit 7", before, {"history.json":b"{}"}, {})
    assert seen == ["inject", "exec", "cleanup"]
    if scenario != "ok":
        assert after == before and after.directories == before.directories
        assert after.executables == before.executables
    else:
        assert after == {"new":b"new"} and after.executables == {"new"}
    if scenario not in ("bad_report", "command_timeout"):
        assert result.exit_code == 7 and result.stdout == "one\ntwo" and result.stderr == "diagnosis"
    assert bool(result.snapshot_error) == (scenario in ("invalid_snapshot", "partial_archive"))
    assert result.timed_out == (scenario == "command_timeout")
    assert bool(result.sandbox_error) == (scenario in (
        "bad_report", "export_error", "archive_overflow", "cleanup_failure", "export_timeout"))
