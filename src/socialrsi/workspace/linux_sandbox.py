"""Opt-in Linux backend for SocialExec. No implicit fallback between execution backends."""
from __future__ import annotations

import hashlib
import io
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import site
import subprocess
import sys
import tarfile
import tempfile

from .action_bridge import ACTION_BRIDGE_DIR, DockerCodeActSession
from .paths import check_files, safe_path

SETTING = "SOCIALRSI_SANDBOX"
BOOTSTRAP = Path(__file__).with_name("linux_guest.py")


def backend() -> str:
    selected = os.environ.get(SETTING, "docker")
    if selected not in ("docker", "linux", "wasm"):
        raise ValueError(f"{SETTING} must be docker, linux or wasm, got {selected!r}")
    if selected != "docker" and sys.platform != "linux":
        raise RuntimeError(f"{SETTING}={selected} needs a Linux sandbox. Docker was not attempted.")
    return selected


def enabled() -> bool:
    """Native benchmark environment (Linux or WASM guest, rather than Docker)."""
    return backend() != "docker"


def _digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def identity(*, shell=False) -> str:
    """Content identity for resume. No local paths or secrets go into the manifest."""
    if not enabled():
        raise RuntimeError("Linux backend not selected")
    if backend() == "wasm":
        if shell:
            raise RuntimeError("WASM does not support Bash workspaces")
        from .wasm_sandbox import identity as wasm_identity
        return wasm_identity()
    parts = [platform.machine(), sys.version, _digest(sys.executable),
             _digest(__file__), _digest(BOOTSTRAP), _digest(Path(__file__).with_name("action_bridge.py"))]
    for dist in ("pytest", "pluggy", "iniconfig", "packaging", "pygments"):
        try:
            parts.append((dist, metadata.version(dist)))
        except metadata.PackageNotFoundError:
            parts.append((dist, None))
    if shell:
        parts.extend([_digest(Path(__file__).with_name("shell_backend.py")), _digest(_bwrap()), _digest("/bin/bash")])
    return "linux:" + hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def _bwrap() -> str:
    path = shutil.which("bwrap")
    if not path:
        raise RuntimeError("Bash workspaces need bubblewrap (bwrap) and private namespaces on Linux")
    return path


class PrivateDirectory:
    """Stage validated bytes in a fresh tree. File names never come from a shell command."""

    def __init__(self):
        self._temp = tempfile.TemporaryDirectory(prefix="socialexec-")
        root = Path(self._temp.name).absolute()
        self.work = root / "work"
        self.tmp = root / "tmp"
        self.pgid = None
        self.work.mkdir(mode=0o700)
        self.tmp.mkdir(mode=0o700)

    def stage(self, files, directories=(), executables=()):
        check_files(files)
        for name in directories:
            (self.work / safe_path(name)).mkdir(parents=True, exist_ok=True)
        for name, data in files.items():
            file = self.work / safe_path(name)
            file.parent.mkdir(parents=True, exist_ok=True)
            with file.open("xb") as stream:
                stream.write(data)
            file.chmod(0o700 if name in executables else 0o600)

    def cleanup(self):
        if self.pgid is not None:
            try:
                os.killpg(self.pgid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            self.pgid = None
        self._temp.cleanup()
        return True


class LinuxCodeActSession(DockerCodeActSession):
    """Same REPL frames, action callbacks, limits and lifecycle with a separate Linux child."""

    mode = "repl"

    def _launch(self):
        if backend() != "linux":
            raise RuntimeError("Linux backend not selected")
        sandbox = PrivateDirectory()
        try:
            if any(safe_path(p).split("/")[0] == ACTION_BRIDGE_DIR for p in self.initial_files):
                raise ValueError("Reserved action bridge path")
            sandbox.stage(self._payload(work=str(sandbox.work), tmp=str(sandbox.tmp)))
            args = [sys.executable, "-I", "-S", "-B", "-u", str(BOOTSTRAP),
                    str(sandbox.work / ACTION_BRIDGE_DIR / "_worker.py"),
                    self.mode, *site.getsitepackages()]
            # Never pass the experiment environment, credentials, or inherited file descriptors.
            env = {"PATH": os.defpath, "LANG": "C.UTF-8", "HOME": str(sandbox.tmp),
                   "TMPDIR": str(sandbox.tmp), "PYTHONNOUSERSITE": "1",
                   "PYTHONDONTWRITEBYTECODE": "1", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
                   "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}
            proc = subprocess.Popen(args, cwd=sandbox.work, env=env, close_fds=True, start_new_session=True,
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, encoding="utf-8", errors="replace", bufsize=1)
            sandbox.pgid = proc.pid
            return sandbox, proc
        except BaseException:
            sandbox.cleanup()
            raise


class CheckedSession(LinuxCodeActSession):
    """Only the controlled policy workflow can spawn the isolated pytest child."""

    mode = "checked"


def check_python(*, checked=True) -> None:
    """Exercise the actual worker and optional pytest child before any paid requests."""
    if backend() == "wasm":
        from .wasm_sandbox import check_python as check_wasm
        return check_wasm(checked=checked)
    cls = CheckedSession if checked else LinuxCodeActSession
    session = cls(action_specs=(), action_handler=lambda *_: {})
    try:
        code = "print('ready')"
        if checked:
            code = ("import subprocess,sys\n"
                    "subprocess.run([sys.executable, '-B', '-c', 'import pytest'], check=True)\n" + code)
        result = session.run_code(code, timeout_s=9)
        if not result["ok"] or result["stdout"].strip() != "ready":
            detail = " ".join(session.infrastructure_errors) or result["stderr"]
            raise RuntimeError("Linux workspace startup failed. Check Landlock ABI >= 3, libseccomp.so.2 "
                               f"and the Python environment. {detail[-850:]}")
    finally:
        session.close()


def check_shell() -> None:
    """Fail before inference if the outer sandbox does not permit nested namespaces."""
    if backend() == "wasm":
        raise RuntimeError("WASM does not support Bash workspaces")
    from .shell_backend import ShellBackend
    result, saved = ShellBackend().run("printf ok > probe", {}, {}, {})
    if result.sandbox_error or result.exit_code != 0 or saved.get("probe") != b"ok":
        reason = result.error_message or result.stderr or result.snapshot_error
        raise RuntimeError(f"Linux Bash workspace needs working bubblewrap namespaces. {reason}")


def shell_command(stream, files, directories, executables):
    """Start the existing /work shell supervisor only inside a private PID namespace."""
    if backend() != "linux":
        raise RuntimeError("Only the Linux backend supports Bash workspaces")
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for name in directories:
            item = tarfile.TarInfo(safe_path(name))
            item.type = tarfile.DIRTYPE
            item.mode = 0o700
            archive.addfile(item)
        for name, data in files.items():
            item = tarfile.TarInfo(safe_path(name))
            item.size = len(data)
            item.mode = 0o700 if name in executables else 0o600
            archive.addfile(item, io.BytesIO(data))
    stream.seek(0)
    cmd = [_bwrap(), "--unshare-user", "--unshare-pid", "--unshare-net", "--unshare-ipc",
           "--unshare-uts", "--new-session", "--die-with-parent", "--clearenv",
           "--uid", "1000", "--gid", "1000", "--cap-drop", "ALL",
           "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/work", "--tmpfs", "/tmp"]
    for path in ("/usr/bin", "/usr/lib", "/usr/lib64", "/lib", "/lib64"):
        if Path(path).exists():
            cmd.extend(["--ro-bind", path, path])
    # Expose the bare Python runtime and system tools. Never bind a project, home or virtualenv.
    runtime = Path(sys.base_prefix)
    cmd.extend(["--symlink", "/usr/bin", "/bin",
                "--ro-bind", str(Path(sys.executable).resolve()), "/opt/python/bin/python3.12",
                "--ro-bind", str(runtime / "lib"), "/opt/python/lib",
                "--symlink", "/opt/python/bin/python3.12", "/usr/local/bin/python",
                "--symlink", "/opt/python/bin/python3.12", "/usr/local/bin/python3",
                "--setenv", "PATH", "/usr/local/bin:/usr/bin:/bin",
                "--setenv", "LANG", "C.UTF-8", "--setenv", "HOME", "/tmp",
                "--setenv", "PYTHONDONTWRITEBYTECODE", "1",
                "--setenv", "PYTHONPATH", "/work/lib:/work",
                "--file", str(stream.fileno()), "/tmp/.initial.tar",
                "--chdir", "/work", "--", "/usr/local/bin/python", "-I", "-S", "-B", "-c"])
    return cmd


SHELL_INIT = """
import os, resource, tarfile
if os.getuid() != 1000 or os.getpid() != 2:
    raise RuntimeError("Private bubblewrap user and PID namespaces required")
for which, maximum in ((resource.RLIMIT_FSIZE, 16 << 20), (resource.RLIMIT_AS, 512 << 20),
                       (resource.RLIMIT_CORE, 0), (resource.RLIMIT_CPU, 30), (resource.RLIMIT_NOFILE, 128)):
    hard = resource.getrlimit(which)[1]
    n = maximum if hard == resource.RLIM_INFINITY else min(hard, maximum)
    resource.setrlimit(which, (n, n))
with tarfile.open('/tmp/.initial.tar') as seed:
    os.unlink('/tmp/.initial.tar')
    seed.extractall(filter="data")
"""
