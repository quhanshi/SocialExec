"""Offline Linux backend checks. Use SOCIALRSI_SANDBOX=linux on the target Linux host."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import os
from pathlib import Path
import subprocess
import sys

import pytest

from socialrsi.agents.social_tom.local_baselines import python_session
from socialrsi.core.turn_protocol import ActionSpec
from socialrsi.experiments.socialexec_loop import ledger, plan
from socialrsi.workspace import linux_sandbox as linux
from socialrsi.workspace.action_bridge import DockerCodeActSession
from socialrsi.workspace.shell_backend import ShellBackend


native = pytest.mark.skipif(
    sys.platform != "linux" or os.environ.get(linux.SETTING) != "linux", reason="opt in to Linux workers"
)


@pytest.fixture(autouse=True)
def no_docker(monkeypatch):
    popen = subprocess.Popen

    def guarded(args, *a, **kw):
        if isinstance(args, (list, tuple)) and Path(args[0]).name.lower() in ("docker", "docker.exe"):
            pytest.fail("Linux tests must never invoke Docker")
        return popen(args, *a, **kw)

    monkeypatch.setattr(subprocess, "Popen", guarded)


def test_default_docker_explicit_only_and_invalid_selection(monkeypatch):
    monkeypatch.delenv(linux.SETTING, raising=False)
    with closing(python_session(plan.IMAGE, None)) as worker:
        assert type(worker) is DockerCodeActSession
    monkeypatch.setenv(linux.SETTING, "local-typo")
    with pytest.raises(ValueError, match="SOCIALRSI_SANDBOX"):
        python_session(plan.IMAGE, None)
    monkeypatch.setenv(linux.SETTING, "linux")
    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(RuntimeError, match="Linux sandbox"):
        python_session(plan.IMAGE, None)


def test_worker_fingerprint_prevents_mixed_resume(monkeypatch, tmp_path):
    monkeypatch.setenv(linux.SETTING, "docker")
    docker = plan.fingerprint([])
    monkeypatch.setattr(linux, "enabled", lambda: True)
    monkeypatch.setattr(linux, "identity", lambda: "linux:one")
    first = plan.fingerprint([])
    assert first["images"] == {"backend": "linux", "guest": "linux:one"}
    with closing(ledger.open_db(tmp_path)) as db:
        ledger.pin(db, "design", first)
        with pytest.raises(RuntimeError, match="resume mismatch"):
            ledger.pin(db, "design", docker)
        monkeypatch.setattr(linux, "identity", lambda: "linux:two")
        with pytest.raises(RuntimeError, match="resume mismatch"):
            ledger.pin(db, "design", plan.fingerprint([]))


def test_no_unsandboxed_shell_on_missing_bwrap(monkeypatch):
    monkeypatch.setattr(linux, "enabled", lambda: True)
    monkeypatch.setattr(linux.shutil, "which", lambda _: None)
    before = {"a": b"orig"}
    result, after = ShellBackend().run("echo changed > a", before, {}, {})
    assert result.sandbox_error and "bubblewrap" in result.error_message
    assert after == before


@native
@pytest.mark.parametrize("checked", [False, True])
def test_guest_boundaries_and_persistence(tmp_path, monkeypatch, checked):
    outside = tmp_path / "private.txt"
    outside.write_text("private", encoding="utf-8")
    monkeypatch.setenv("SOCIALRSI_MOCK_CREDENTIAL", "fake-value")
    with closing(python_session(plan.IMAGE, None, files={"seat.py": b"n=40"}, checked=checked)) as worker:
        result = worker.run_code("import seat,os,socket,sys,subprocess\nx=seat.n\nprint(os.getcwd())")
        assert result["ok"], worker.infrastructure_errors
        cwd = Path(result["stdout"].strip())
        assert cwd.is_dir() and cwd != Path.cwd()
        assert worker.run_code("print('SOCIALRSI_MOCK_CREDENTIAL' in os.environ)")["stdout"] == "False\n"
        for attempt in [f"open({str(outside)!r}).read()", f"open({str(outside)!r},'w')",
                        "open('/proc/self/environ','rb')", "socket.socket()", "socket.socketpair()"]:
            info = worker.run_code(attempt)
            assert not info["ok"] and not info["sandbox_error"] and "Error" in info["stderr"]
        assert outside.read_text(encoding="utf-8") == "private"
        assert worker.run_code("print(x+2)")["stdout"] == "42\n"
        if checked:
            child = worker.run_code("print(subprocess.check_output([sys.executable,'-B','-c',"
                                    "'import pytest; print(42)']).decode().strip())")
            assert child["stdout"] == "42\n", child["stderr"]
        else:
            assert not worker.run_code("subprocess.run([sys.executable,'-c','pass'])")["ok"]
    assert not cwd.parent.exists()


@native
def test_action_callback_and_parallel_separation():
    def run(i):
        spec = ActionSpec("confirm", "echo", {"properties": {"n": {}}})
        with closing(python_session(plan.IMAGE, None, action_specs=(spec,),
                                    action_handler=lambda name, data: {"output": data["n"]})) as worker:
            result = worker.run_code(f"import os\nn={i}\nprint(os.getcwd())")
            assert result["ok"]
            assert worker.run_code("print(confirm(n))")["stdout"].strip() == str(i)
            return result["stdout"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert len(set(pool.map(run, range(8)))) == 8


@native
def test_timeout_and_invalid_input_do_not_leak(tmp_path):
    for key in ("../escaped.py", "/absolute.py", "_action_bridge/env_actions.py"):
        with closing(python_session(plan.IMAGE, None, files={key: b"pass"})) as worker:
            with pytest.raises(ValueError):
                worker.run_code("pass")
            assert worker._proc is None
    with closing(python_session(plan.IMAGE, None)) as worker:
        cwd = Path(worker.run_code("import os; print(os.getcwd())")["stdout"].strip())
        assert worker.run_code("while True: pass", timeout_s=0.12)["timed_out"]
        assert worker.run_code("pass")["sandbox_error"]
    assert not cwd.parent.exists()


@native
def test_missing_kernel_support_stops_before_guest(tmp_path, monkeypatch):
    missing = tmp_path / "no-kernel.py"
    missing.write_text("raise RuntimeError('kernel support unavailable')", encoding="utf-8")
    monkeypatch.setattr(linux, "BOOTSTRAP", missing)
    with pytest.raises(RuntimeError, match="kernel support unavailable"):
        linux.check_python()


@native
def test_bash_snapshot_and_isolation(tmp_path, monkeypatch):
    if not linux.shutil.which("bwrap"):
        pytest.skip("optional Bash backend needs bubblewrap")
    parent = tmp_path / "not-in-guest"
    parent.touch()
    monkeypatch.setenv("SOCIALRSI_MOCK_CREDENTIAL", "fake-value")
    script = (f"test ! -e '{parent}' && test -z \"$SOCIALRSI_MOCK_CREDENTIAL\" && "
              "test \"$(id -u)\" = 1000 && test -e /work/context.json && "
              "mkdir empty && echo changed > note && echo tmp > /tmp/marker && python -c 'print(12)'")
    backend = ShellBackend()
    result, files = backend.run(script, {}, {"context.json": b"{}"}, {})
    assert result.exit_code == 0 and result.stdout == "12\n", result
    result, again = backend.run("test -d empty && cat note /tmp/marker", files, {}, {})
    assert result.stdout == "changed\ntmp\n" and again == files
    result, kept = backend.run("ln -s /etc/passwd bad", files, {}, {})
    assert result.snapshot_error and kept == files
    result, kept = ShellBackend(timeout_s=0.2).run("sleep 5", files, {}, {})
    assert result.timed_out and kept == files
