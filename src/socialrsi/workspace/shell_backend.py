"""Run a shell command in a fresh Docker or Linux bubblewrap workspace."""

from __future__ import annotations

from dataclasses import dataclass, replace
import io
import json
import math
import re
import secrets
import subprocess
import tarfile
import tempfile
import threading
import time
from typing import BinaryIO

from socialrsi.workspace.errors import DockerSandboxUnavailableError, WorkspaceValidationError
from socialrsi.workspace import linux_sandbox
from socialrsi.workspace.paths import MAX_BYTES, MAX_FILE, MAX_FILES, check_files, safe_path
from socialrsi.workspace.sandbox import BashExecResult, IsolatedDockerSandbox, inject_raw_tar


INPUT_FILES = frozenset({"history.json", "events.jsonl", "context.json", "task.md", "transcript.txt", "trials.json"})
MAX_COMMAND_BYTES = 32 * 1024
_COMMAND_FILE = ".socialexec-command"
# Archive-only namespace. Never expose this staging directory to Bash.
_TMP_DIR = ".socialexec-tmp"
_RESERVED = INPUT_FILES | {"lib", "private", _COMMAND_FILE}
_STDOUT_LIMIT = 64 * 1024
_STDERR_LIMIT = 16 * 1024
_RESULT_LIMIT = 512 * 1024
_ARCHIVE_LIMIT = MAX_BYTES + 2 * 1024 * 1024
_EXPORT_TIMEOUT = 15
_INVALID_SNAPSHOT = 65


def guest_path(path: str) -> str:
    """Use relative /work paths and absolute /tmp paths in hints and audits."""
    return "/tmp/" + path[len(_TMP_DIR) + 1:] if path.startswith(_TMP_DIR + "/") else path


# Run only inside the container. Bash output goes through the guest supervisor,
# which reports the command status separately from the status of docker exec.
_RUN_COMMAND = """
import json, os, selectors, signal, subprocess, sys

command_path, stdout_limit, stderr_limit, tmp_dir, count, *args = sys.argv[1:]
inputs, exporter = args[:int(count)], args[int(count):]
with open(command_path, 'rb') as source:
    frame_prefix = source.read(32).decode('ascii')
    command = source.read().decode('utf-8')
os.unlink(command_path)
# The validated archive arrived under /work. Restore /tmp on its own noexec mount.
if os.path.isdir(tmp_dir):
    import shutil
    for name in os.listdir(tmp_dir):
        shutil.move(os.path.join(tmp_dir, name), '/tmp')
    os.rmdir(tmp_dir)
# Legacy absolute paths refer to the same root, never a second copy of the inputs.
os.symlink('.', '/work/private')
# Generated paths refresh every call. Make accidental edits fail immediately.
for name in inputs:
    os.chmod(name, 0o444)
os.makedirs('_runs', exist_ok=True)
for root in ('lib', '_runs'):
    for folder, _, names in os.walk(root):
        for name in names:
            os.chmod(os.path.join(folder, name), 0o444)
        os.chmod(folder, 0o555)
os.environ['SHELLOPTS'] = 'pipefail'
child = subprocess.Popen(
    ['/bin/bash', '--noprofile', '--norc', '-c', command],
    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
)
buffers = [bytearray(), bytearray()]
limits = [int(stdout_limit), int(stderr_limit)]
truncated = False
with selectors.DefaultSelector() as selector:
    selector.register(child.stdout, selectors.EVENT_READ, 0)
    selector.register(child.stderr, selectors.EVENT_READ, 1)
    reaped = False
    while selector.get_map() or not reaped:
        if not reaped and child.poll() is not None:
            # This private PID namespace contains only this call. Linux skips
            # PID 1 and the caller when broadcasting a signal to PID -1.
            try:
                os.kill(-1, signal.SIGKILL)
            except ProcessLookupError:
                pass
            reaped = True
        if not selector.get_map():
            child.wait()
            continue
        for key, _ in selector.select(timeout=0.05):
            chunk = os.read(key.fd, 32768)
            if not chunk:
                selector.unregister(key.fileobj)
                continue
            index = key.data
            buf, limit = buffers[index], limits[index]
            buf.extend(chunk)
            if len(buf) > limit:
                truncated = True
                marker = b'\\n...[output omitted]...\\n'
                buf[limit//2:len(buf) - limit//2 + len(marker)] = marker

exit_code = child.returncode
decoded = []
for buffer, limit in zip(buffers, limits):
    utf8 = buffer.decode('utf-8', 'replace').encode('utf-8')
    truncated |= len(utf8) > limit
    decoded.append(utf8[:limit].decode('utf-8', 'ignore'))
print(frame_prefix + json.dumps({
    'exit_code': exit_code if exit_code >= 0 else 128 - exit_code,
    'stdout': decoded[0],
    'stderr': decoded[1],
    'truncated': truncated,
}), flush=True)
# A fresh isolated interpreter exports files only after the child has been reaped.
os.chdir('/')
os.execv(sys.executable, [sys.executable, '-I', '-S', '-B', '-c', *exporter])
"""


# Build the archive from regular file descriptors opened beneath the private
# root. A single hard link into another directory would look regular to tar.
_EXPORT_FILES = """
import os, stat, sys, tarfile

max_files, max_bytes, max_file = map(int, sys.argv[1:4])
invalid_snapshot = int(sys.argv[4])
tmp_dir = sys.argv[5]
reserved = set(sys.argv[6:]) | {tmp_dir}

def folders():
    for mount, prefix in (('/work', '.'), ('/tmp', tmp_dir)):
        root = os.open(mount, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for folder, subdirs, names, fd in os.fwalk('.', dir_fd=root):
                relative = prefix if folder == '.' else os.path.join(prefix, folder[2:])
                yield relative, subdirs, names, fd
        finally:
            os.close(root)

def export():
    count = total = directories = 0
    tree = folders()
    try:
        with tarfile.open(fileobj=sys.stdout.buffer, mode='w|') as archive:
            for folder, subdirs, names, fd in tree:
                if folder == '.':
                    if 'private' in subdirs:
                        if os.readlink('private', dir_fd=fd) != '.':
                            raise ValueError('Invalid private alias')
                        subdirs.remove('private')
                    for generated in ('lib', '_runs'):
                        if generated in subdirs:
                            if not stat.S_ISDIR(os.stat(generated, dir_fd=fd, follow_symlinks=False).st_mode):
                                raise ValueError('Invalid generated directory')
                            subdirs.remove(generated)
                subdirs[:] = [s for s in subdirs if s not in ('__pycache__', '.pytest_cache')]
                directories += len(subdirs)
                if directories > max_files or len(folder) > 514:
                    raise ValueError('Private workspace directory quota exceeded')
                for name in subdirs:
                    mode = os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode
                    if not stat.S_ISDIR(mode) or (folder == '.' and name in reserved):
                        raise ValueError('Invalid directory or link in private workspace')
                    entry = tarfile.TarInfo(os.path.join(folder, name).removeprefix('./'))
                    entry.type = tarfile.DIRTYPE
                    archive.addfile(entry)
                for name in names:
                    path = os.path.join(folder, name).removeprefix('./')
                    if path == tmp_dir:
                        raise ValueError('Reserved workspace path')
                    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        raise ValueError('Links and special files cannot be saved')
                    if path in reserved:
                        continue
                    count += 1
                    total += info.st_size
                    if len(path) > 512 or info.st_size > max_file or total > max_bytes or count > max_files:
                        raise ValueError('Private workspace file quota exceeded')
                    source = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                    with os.fdopen(source, 'rb') as stream:
                        current = os.fstat(source)
                        if current != info or not stat.S_ISREG(current.st_mode) or current.st_nlink != 1:
                            raise ValueError('Private workspace changed during export')
                        entry = tarfile.TarInfo(path)
                        entry.mode = info.st_mode & 0o777
                        entry.size = info.st_size
                        archive.addfile(entry, stream)
                        if os.fstat(source).st_ctime_ns != current.st_ctime_ns:
                            raise ValueError('Private workspace changed during export')
    finally:
        tree.close()

try:
    export()
except BrokenPipeError:
    raise
except (OSError, ValueError) as exc:
    print(str(exc), file=sys.stderr)
    sys.exit(invalid_snapshot)
"""


class ShellFiles(dict):
    """A seat's regular files, including empty directories and executable bits."""

    def __init__(self, files=()):
        super().__init__(files)
        self.directories = set(getattr(files, "directories", ()))
        self.executables = set(getattr(files, "executables", ()))


@dataclass
class ShellExecResult(BashExecResult):
    """Include a workspace validation error independently of command status."""

    snapshot_error: str | None = None


@dataclass(frozen=True)
class _Captured:
    exit_code: int
    stdout: bytes
    stderr: bytes
    truncated: bool
    command_json: bytes | None = None


def _capture(args: list[str], *, timeout: float, stdout_limit: int, marker: bytes | None = None,
             seed_fd: int | None = None) -> _Captured:
    """Drain both streams concurrently while bounding allocations."""
    failures: list[OSError] = []
    outputs = [bytearray(), bytearray()]
    overflow = [False, False]
    command_json = None
    ready = threading.Event()
    export_timeout = False

    def read(stream: BinaryIO, index: int, limit: int) -> None:
        nonlocal command_json
        try:
            if index == 0 and marker is not None:
                line = stream.readline(len(marker) + _RESULT_LIMIT)
                if line.startswith(marker) and line.endswith(b"\n"):
                    command_json = line[len(marker):]
                ready.set()
            while chunk := stream.read1(32768):
                remaining = limit - len(outputs[index])
                outputs[index].extend(chunk[:remaining])
                overflow[index] |= len(chunk) > remaining
        except OSError as exc:
            failures.append(exc)
            ready.set()

    options = {} if seed_fd is None else {"pass_fds": (seed_fd,), "env": {}}
    with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          **options) as proc:
        assert proc.stdout is not None and proc.stderr is not None
        readers = [
            threading.Thread(target=read, args=(proc.stdout, 0, stdout_limit)),
            threading.Thread(target=read, args=(proc.stderr, 1, _STDERR_LIMIT)),
        ]
        for thread in readers:
            thread.start()
        try:
            if marker is None:
                exit_code = proc.wait(timeout=timeout)
            else:
                if not ready.wait(timeout):
                    raise subprocess.TimeoutExpired(args, timeout)
                if command_json is None:
                    proc.kill()
                    exit_code = -1
                else:
                    try:
                        exit_code = proc.wait(timeout=_EXPORT_TIMEOUT)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        export_timeout = True
                        exit_code = -1
        except subprocess.TimeoutExpired:
            proc.kill()
            raise
        finally:
            for thread in readers:
                thread.join()
    if failures:
        raise DockerSandboxUnavailableError("Could not read the Docker process output") from failures[0]
    if marker is not None and command_json is None:
        detail = outputs[1].decode("utf-8", "replace").strip()
        raise DockerSandboxUnavailableError(f"Workspace command execution failed: {detail or 'invalid command frame'}")
    stderr = b"Workspace export timed out" if export_timeout else bytes(outputs[1])
    return _Captured(exit_code, bytes(outputs[0]), stderr, any(overflow), command_json)


def _validate_files(files: dict[str, bytes]) -> None:
    for folder in getattr(files, "directories", ()):
        if (safe_path(folder) != folder or folder in files or folder.split("/")[0] in _RESERVED):
            raise WorkspaceValidationError("Invalid workspace directory")
    for path, data in files.items():
        if safe_path(path) != path:
            raise WorkspaceValidationError("Private workspace paths must use '/' separators")
        if not isinstance(data, bytes):
            raise WorkspaceValidationError("Workspace data must be bytes")
        parent, _, _ = path.rpartition("/")
        while parent:
            if parent in files:
                raise WorkspaceValidationError("Conflicting workspace file and directory paths")
            parent, _, _ = parent.rpartition("/")
    check_files(files)


def _read_archive(blob: bytes) -> dict[str, bytes]:
    """Validate the bounded tar stream atomically without unpacking to disk."""
    if len(blob) > _ARCHIVE_LIMIT:
        raise WorkspaceValidationError("Private workspace archive exceeds its size quota")
    files = ShellFiles()
    total = 0
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:") as archive:
        for member in archive:
            path = member.name
            if path == _TMP_DIR or path.split("/")[0] in _RESERVED:
                raise WorkspaceValidationError("Invalid member of private workspace archive")
            if safe_path(path) != path or path in files or path in files.directories:
                raise WorkspaceValidationError("Unsafe or duplicate private workspace path")
            if member.isdir() and len(files.directories) < MAX_FILES:
                files.directories.add(path)
                continue
            if not member.isreg() or member.issparse():
                raise WorkspaceValidationError("Invalid member of private workspace archive")
            if member.mode & 0o100:
                files.executables.add(path)
            total += member.size
            if not 0 <= member.size <= MAX_FILE or len(files) >= MAX_FILES or total > MAX_BYTES:
                raise WorkspaceValidationError("Private workspace file quota exceeded")
            stream = archive.extractfile(member)
            if stream is None:
                raise WorkspaceValidationError("Missing content in private workspace archive")
            files[path] = stream.read()
        padding = len(blob) - archive.offset
        if padding < 1024 or padding % 512 or blob.count(b"\x00", archive.offset) != padding:
            raise WorkspaceValidationError("Incomplete or malformed private workspace archive")
    _validate_files(files)
    return files


def _require_success(captured: _Captured, description: str) -> None:
    if captured.exit_code or captured.truncated:
        detail = captured.stderr.decode("utf-8", "replace").strip()
        raise DockerSandboxUnavailableError(f"{description}: {detail or 'incomplete Docker output'}")


class ShellBackend:
    def __init__(self, image: str = "socialexec-ci:py312", timeout_s: float = 20) -> None:
        if not math.isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError("The shell timeout must be positive and finite")
        self.image = image
        self.timeout_s = timeout_s
        # Frozen experiment manifests already carry the local content ID.
        self._image_id = image if re.fullmatch(r"sha256:[0-9a-f]{64}", image) else None
        self._image_lock = threading.Lock()

    def _local_image_id(self) -> str:
        """Pin the first local image for this backend. Never cache a container."""
        with self._image_lock:
            if self._image_id is None:
                image = _capture(
                    ["docker", "image", "inspect", "--format", "{{.Id}}", "--", self.image],
                    timeout=10,
                    stdout_limit=256,
                )
                _require_success(image, "Could not find the local shell image")
                image_id = image.stdout.decode("ascii").strip()
                if re.fullmatch(r"sha256:[0-9a-f]{64}", image_id) is None:
                    raise DockerSandboxUnavailableError("Docker did not return a valid local image ID")
                self._image_id = image_id
            return self._image_id

    def run(
        self,
        command: str,
        files: dict[str, bytes],
        inputs: dict[str, bytes],
        library: dict[str, bytes],
    ) -> tuple[ShellExecResult, dict[str, bytes]]:
        start = time.monotonic()
        sandbox = None
        updated = files
        result = ShellExecResult(
            command=command, stdout="", stderr="", exit_code=None,
            timed_out=False, truncated=False, elapsed_s=0,
        )
        try:
            if not isinstance(command, str) or "\x00" in command:
                raise WorkspaceValidationError("Invalid Bash command")
            command_data = command.encode("utf-8")
            if len(command_data) > MAX_COMMAND_BYTES:
                raise WorkspaceValidationError("Bash command exceeds 32 KiB")
            for group in (files, inputs, library):
                _validate_files(group)
            if (_TMP_DIR in files or _RESERVED.intersection(path.split("/")[0] for path in files)
                    or inputs.keys() - INPUT_FILES):
                raise WorkspaceValidationError("Invalid use of a reserved shell input path")

            # The supervisor reads and unlinks this file before launching Bash.
            # Keep the one-use frame marker out of its argv and environment.
            marker = secrets.token_hex(16).encode("ascii")
            payload = {**inputs, _COMMAND_FILE: marker + command_data, **files,
                       **{f"lib/{path}": data for path, data in library.items()}}
            directories = ("lib", *sorted(getattr(files, "directories", ())))
            executables = frozenset(getattr(files, "executables", ()))
            args = [f"/work/{_COMMAND_FILE}", str(_STDOUT_LIMIT), str(_STDERR_LIMIT),
                    _TMP_DIR, str(len(inputs)), *sorted(inputs), _EXPORT_FILES, str(MAX_FILES),
                    str(MAX_BYTES), str(MAX_FILE), str(_INVALID_SNAPSHOT), _TMP_DIR, *sorted(_RESERVED)]
            linux = linux_sandbox.enabled()
            if not linux:
                image_id = self._local_image_id()
                sandbox = IsolatedDockerSandbox(image=image_id, name_prefix="socialexec_shell")
                posture = sandbox.start()
                if (
                    posture.get("image_id") != image_id
                    or posture.get("network_mode") != "none"
                    or posture.get("user") != "1000:1000"
                    or not posture.get("readonly_rootfs")
                    or posture.get("binds")
                    or posture.get("mounts")
                    or "ALL" not in (posture.get("cap_drop") or [])
                    or "no-new-privileges:true" not in (posture.get("security_opt") or [])
                ):
                    raise DockerSandboxUnavailableError("Docker shell isolation could not be verified")
                inject_raw_tar(sandbox, payload, directories=directories, executables=executables)
            try:
                if linux:
                    with tempfile.TemporaryFile() as stream:
                        cmd = linux_sandbox.shell_command(stream, payload, directories, executables)
                        archive = _capture([*cmd, linux_sandbox.SHELL_INIT + _RUN_COMMAND, *args],
                                           timeout=self.timeout_s, stdout_limit=_ARCHIVE_LIMIT,
                                           marker=marker, seed_fd=stream.fileno())
                else:
                    cmd = [
                        "docker", "exec", "-u", "1000:1000", "-w", "/work",
                        "-e", "PYTHONPATH=/work/lib:/work",
                        "-e", "PYTHONDONTWRITEBYTECODE=1",
                        sandbox.container_name, "/usr/local/bin/python", "-I", "-S", "-B", "-c",
                        _RUN_COMMAND, *args,
                    ]
                    archive = _capture(cmd, timeout=self.timeout_s, stdout_limit=_ARCHIVE_LIMIT, marker=marker)
            except subprocess.TimeoutExpired:
                result.timed_out = True
                result.stderr = f"Command exceeded {self.timeout_s:g}s timeout and was terminated."
            else:
                payload = json.loads(archive.command_json or b"")
                if (
                    not isinstance(payload, dict)
                    or type(payload.get("exit_code")) is not int
                    or not 0 <= payload["exit_code"] <= 255
                    or not isinstance(payload.get("stdout"), str)
                    or not isinstance(payload.get("stderr"), str)
                    or type(payload.get("truncated")) is not bool
                    or len(payload["stdout"].encode("utf-8")) > _STDOUT_LIMIT
                    or len(payload["stderr"].encode("utf-8")) > _STDERR_LIMIT
                ):
                    raise DockerSandboxUnavailableError("Docker returned invalid shell output")
                result = replace(
                    result, exit_code=payload["exit_code"], stdout=payload["stdout"],
                    stderr=payload["stderr"], truncated=payload["truncated"],
                )
                if archive.exit_code == _INVALID_SNAPSHOT and not archive.truncated:
                    result.snapshot_error = archive.stderr.decode("utf-8", "replace").strip() or "Invalid snapshot"
                else:
                    _require_success(archive, "Could not save the private workspace")
                    try:
                        updated = _read_archive(archive.stdout)
                    except ValueError as exc:
                        result.snapshot_error = str(exc)[:_STDERR_LIMIT]
        except (OSError, RuntimeError, ValueError, tarfile.TarError, subprocess.SubprocessError) as exc:
            result.sandbox_error = True
            result.error_message = str(exc)[:_STDERR_LIMIT]
        finally:
            if sandbox is not None:
                try:
                    cleaned = sandbox.cleanup()
                except (OSError, RuntimeError, subprocess.SubprocessError):
                    cleaned = False
                if not cleaned:
                    result.sandbox_error = True
                    result.error_message = "Could not verify removal of the ephemeral shell container"
        result.elapsed_s = time.monotonic() - start
        if result.sandbox_error or result.timed_out or result.snapshot_error:
            return result, ShellFiles(files)
        return result, updated
