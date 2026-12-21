"""Independent isolated Docker Linux Bash and Python sandboxes.

Zero host mounts, no network, non-root, read-only rootfs, bounded tmpfs.
Fail-closed whenever Docker daemon or image is unavailable.
"""
from __future__ import annotations

from dataclasses import dataclass
import io
import json
import posixpath
import shlex
import subprocess
import tarfile
import time
import uuid
from typing import Any

from socialrsi.core.models import WorkspaceLimits
from socialrsi.workspace.errors import DockerSandboxUnavailableError, WorkspaceValidationError
from socialrsi.workspace.paths import (
    BASH_ALLOWED_EXTENSIONS,
    extract_tar,
    sanitize_workspace_rel_path,
    truncate_text,
    validate_container_rel_path,
)

ALLOWED_EXTENSIONS = BASH_ALLOWED_EXTENSIONS
MAX_FILE_BYTES = 64 * 1024
DEFAULT_IMAGE = "socialrsi-bash:py312"
DEFAULT_WORKSPACE_LIMITS = WorkspaceLimits()


@dataclass
class BashExecResult:
    command: str
    stdout: str
    stderr: str
    exit_code: int | None
    timed_out: bool
    truncated: bool
    elapsed_s: float
    sandbox_error: bool = False
    error_message: str | None = None

    def format_for_agent(self) -> str:
        parts = [f"[exit_code={self.exit_code} elapsed={self.elapsed_s:.2f}s timed_out={self.timed_out}]"]
        if self.stdout:
            parts.append(f"STDOUT:\n{self.stdout}")
        if self.stderr:
            parts.append(f"STDERR:\n{self.stderr}")
        if not self.stdout and not self.stderr:
            parts.append("(no output)")
        if self.truncated:
            parts.append("[output truncated to budget]")
        if self.sandbox_error and self.error_message:
            parts.append(f"[SANDBOX ERROR: {self.error_message}]")
        return "\n".join(parts)


def check_docker_sandbox_ready(image: str = DEFAULT_IMAGE) -> dict[str, Any]:
    """Check whether Docker Linux daemon and the pinned sandbox image are ready without side effects."""
    try:
        info = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except FileNotFoundError as exc:
        return {
            "ready": False,
            "docker_available": False,
            "image_present": False,
            "image": image,
            "reason": f"docker CLI not found: {exc}",
        }
    except subprocess.TimeoutExpired:
        return {
            "ready": False,
            "docker_available": False,
            "image_present": False,
            "image": image,
            "reason": "docker info timed out",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ready": False,
            "docker_available": False,
            "image_present": False,
            "image": image,
            "reason": repr(exc),
        }

    if info.returncode != 0:
        return {
            "ready": False,
            "docker_available": False,
            "image_present": False,
            "image": image,
            "reason": (info.stderr or info.stdout or "docker daemon unavailable").strip(),
        }

    try:
        imgs = subprocess.run(
            ["docker", "image", "inspect", image, "--format", "{{.Id}}"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except Exception as exc:  # noqa: BLE001
        return {
            "ready": False,
            "docker_available": True,
            "server_version": info.stdout.strip(),
            "image_present": False,
            "image": image,
            "reason": repr(exc),
        }

    img_id = (imgs.stdout or "").strip()
    if imgs.returncode != 0 or not img_id:
        return {
            "ready": False,
            "docker_available": True,
            "server_version": info.stdout.strip(),
            "image_present": False,
            "image": image,
            "reason": f"Docker image `{image}` not found locally.",
        }

    return {
        "ready": True,
        "docker_available": True,
        "server_version": info.stdout.strip(),
        "image_present": True,
        "image": image,
        "image_id": img_id.splitlines()[0],
        "reason": "ready",
    }


def inject_raw_tar(
    sandbox: "IsolatedDockerSandbox",
    files: dict[str, bytes],
    *,
    directories: tuple[str, ...] = (),
    executables: frozenset[str] = frozenset(),
) -> None:
    """Inject arbitrary regular files and initial directories into /work via tar stream."""
    if not files and not directories:
        return
    buf = io.BytesIO()
    created_dirs: set[str] = set()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for directory in directories:
            info = tarfile.TarInfo(directory)
            info.type = tarfile.DIRTYPE
            info.mode = 0o755
            info.uid = info.gid = 1000
            tf.addfile(info)
            created_dirs.add(directory)
        for rel, data in sorted(files.items()):
            parent = posixpath.dirname(rel)
            if parent and parent != "." and parent not in created_dirs:
                acc = ""
                for seg in parent.split("/"):
                    acc = f"{acc}/{seg}" if acc else seg
                    if acc not in created_dirs:
                        dinfo = tarfile.TarInfo(acc)
                        dinfo.type = tarfile.DIRTYPE
                        dinfo.mode = 0o755
                        dinfo.uid = 1000
                        dinfo.gid = 1000
                        tf.addfile(dinfo)
                        created_dirs.add(acc)
            finfo = tarfile.TarInfo(rel)
            finfo.type = tarfile.REGTYPE
            finfo.mode = 0o755 if rel in executables else 0o644
            finfo.uid = 1000
            finfo.gid = 1000
            finfo.size = len(data)
            tf.addfile(finfo, io.BytesIO(bytes(data)))
    proc = subprocess.run(
        ["docker", "exec", "-i", "-u", "1000:1000", sandbox.container_name, "tar", "-xf", "-", "-C", "/work"],
        input=buf.getvalue(),
        capture_output=True,
        timeout=15,
    )
    if proc.returncode != 0:
        raise DockerSandboxUnavailableError(
            f"Failed to inject files into {sandbox.container_name}: {proc.stderr.decode('utf-8', 'replace')}"
        )


class IsolatedDockerSandbox:
    """Lifecycle manager for one isolated non-root, network-none Linux container per episode."""

    def __init__(
        self,
        *,
        image: str = DEFAULT_IMAGE,
        name_prefix: str = "socialexec_sb",
        cpus: str = "1.0",
        memory: str = "512m",
        pids_limit: int = 64,
        work_tmpfs_mb: int = 64,
        tmp_tmpfs_mb: int = 32,
        default_timeout_s: float = 15.0,
        max_output_chars: int = 8192,
    ) -> None:
        self.image = image
        self.container_name = f"{name_prefix}_{uuid.uuid4().hex[:12]}"
        self.cpus = cpus
        self.memory = memory
        self.pids_limit = pids_limit
        self.work_tmpfs_mb = work_tmpfs_mb
        self.tmp_tmpfs_mb = tmp_tmpfs_mb
        self.default_timeout_s = default_timeout_s
        self.max_output_chars = max_output_chars
        self.container_id: str | None = None
        self.start_config: dict[str, Any] | None = None
        self.sandbox_failures: int = 0

    def start(self) -> dict[str, Any]:
        if self.container_id is not None:
            return self.start_config or {}
        cmd = [
            "docker",
            "run",
            *(["--pull=never"] if self.image.startswith("sha256:") else []),
            "-d",
            "--name",
            self.container_name,
            "--network",
            "none",
            "--user",
            "1000:1000",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--cpus",
            str(self.cpus),
            "--memory",
            self.memory,
            "--memory-swap",
            self.memory,
            "--pids-limit",
            str(self.pids_limit),
            "--read-only",
            "--tmpfs",
            f"/work:rw,exec,nosuid,size={self.work_tmpfs_mb}m,uid=1000,gid=1000",
            "--tmpfs",
            f"/tmp:rw,noexec,nosuid,size={self.tmp_tmpfs_mb}m,uid=1000,gid=1000",
            "-w",
            "/work",
            self.image,
            "sleep",
            "infinity",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if proc.returncode != 0:
            self.sandbox_failures += 1
            raise RuntimeError(f"Failed to start isolated container {self.container_name}: {proc.stderr.strip()}")
        self.container_id = proc.stdout.strip()
        self.start_config = self.inspect_security_posture()
        return self.start_config

    def inspect_security_posture(self) -> dict[str, Any]:
        if not self.container_id:
            raise RuntimeError("Container not started")
        proc = subprocess.run(
            ["docker", "inspect", self.container_name],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"docker inspect failed: {proc.stderr.strip()}")
        info = json.loads(proc.stdout)[0]
        hc = info.get("HostConfig") or {}
        cfg = info.get("Config") or {}
        return {
            "container_name": self.container_name,
            "container_id": self.container_id[:12],
            "image": cfg.get("Image"),
            "image_id": info.get("Image"),
            "user": cfg.get("User"),
            "network_mode": hc.get("NetworkMode"),
            "cap_drop": hc.get("CapDrop"),
            "security_opt": hc.get("SecurityOpt"),
            "readonly_rootfs": hc.get("ReadonlyRootfs"),
            "binds": hc.get("Binds") or [],
            "mounts": info.get("Mounts") or [],
            "tmpfs": hc.get("Tmpfs") or {},
            "memory_bytes": hc.get("Memory"),
            "nano_cpus": hc.get("NanoCpus"),
            "pids_limit": hc.get("PidsLimit"),
        }

    def is_running(self) -> bool:
        if not self.container_id:
            return False
        proc = subprocess.run(
            ["docker", "inspect", "-f", "{{.State.Running}}", self.container_name],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return proc.returncode == 0 and proc.stdout.strip().lower() == "true"

    def inject_files(self, files: dict[str, bytes]) -> list[str]:
        """Inject regular files under /work via tar stream (no host mounts)."""
        if not files:
            return []
        if not self.container_id:
            self.start()

        buf = io.BytesIO()
        written: list[str] = []
        created_dirs: set[str] = set()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            for raw_rel, data in sorted(files.items()):
                rel = validate_container_rel_path(raw_rel, enforce_ext=True)
                if not isinstance(data, (bytes, bytearray)):
                    raise TypeError(f"Expected bytes for {rel}, got {type(data).__name__}")
                if len(data) > MAX_FILE_BYTES:
                    raise ValueError(f"File {rel} exceeds {MAX_FILE_BYTES} bytes ({len(data)})")
                parent = posixpath.dirname(rel)
                if parent and parent != "." and parent not in created_dirs:
                    acc = ""
                    for seg in parent.split("/"):
                        acc = f"{acc}/{seg}" if acc else seg
                        if acc not in created_dirs:
                            dinfo = tarfile.TarInfo(acc)
                            dinfo.type = tarfile.DIRTYPE
                            dinfo.mode = 0o755
                            dinfo.uid = 1000
                            dinfo.gid = 1000
                            tf.addfile(dinfo)
                            created_dirs.add(acc)
                finfo = tarfile.TarInfo(rel)
                finfo.type = tarfile.REGTYPE
                finfo.mode = 0o644
                finfo.uid = 1000
                finfo.gid = 1000
                finfo.size = len(data)
                tf.addfile(finfo, io.BytesIO(bytes(data)))
                written.append(rel)

        proc = subprocess.run(
            ["docker", "exec", "-i", "-u", "1000:1000", self.container_name, "tar", "-xf", "-", "-C", "/work"],
            input=buf.getvalue(),
            capture_output=True,
            timeout=15,
        )
        if proc.returncode != 0:
            self.sandbox_failures += 1
            raise RuntimeError(
                f"Failed to inject files into {self.container_name}: {proc.stderr.decode('utf-8', 'replace')}"
            )
        return written

    def exec_bash(
        self,
        command: str,
        *,
        timeout_s: float | None = None,
        max_output_chars: int | None = None,
    ) -> BashExecResult:
        if not self.container_id:
            self.start()
        t_lim = float(timeout_s if timeout_s is not None else self.default_timeout_s)
        out_lim = int(max_output_chars if max_output_chars is not None else self.max_output_chars)
        t0 = time.perf_counter()
        cmd = [
            "docker",
            "exec",
            "-u",
            "1000:1000",
            "-w",
            "/work",
            self.container_name,
            "timeout",
            "-k",
            "1s",
            f"{t_lim:.1f}s",
            "bash",
            "-lc",
            command,
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=t_lim + 5.0,
            )
            elapsed = time.perf_counter() - t0
            timed_out = proc.returncode in (124, 137)
            raw_out = proc.stdout or ""
            raw_err = proc.stderr or ""
            if timed_out and "timed out" not in raw_err.lower():
                raw_err = (raw_err + f"\nCommand exceeded {t_lim:.1f}s timeout and was terminated.").strip()
            stdout, tr1 = truncate_text(raw_out, out_lim)
            stderr, tr2 = truncate_text(raw_err, out_lim // 2)
            if timed_out and not self.is_running():
                self.sandbox_failures += 1
                return BashExecResult(
                    command=command,
                    stdout=stdout,
                    stderr=stderr,
                    exit_code=proc.returncode,
                    timed_out=True,
                    truncated=tr1 or tr2,
                    elapsed_s=elapsed,
                    sandbox_error=True,
                    error_message="Container exited after timeout",
                )
            return BashExecResult(
                command=command,
                stdout=stdout,
                stderr=stderr,
                exit_code=proc.returncode,
                timed_out=timed_out,
                truncated=tr1 or tr2,
                elapsed_s=elapsed,
            )
        except subprocess.TimeoutExpired:
            elapsed = time.perf_counter() - t0
            self.sandbox_failures += 1
            subprocess.run(
                ["docker", "exec", "-u", "1000:1000", self.container_name, "bash", "-lc", "pkill -9 -u 1000 bash || true"],
                capture_output=True,
                timeout=5,
            )
            return BashExecResult(
                command=command,
                stdout="",
                stderr=f"Outer wait exceeded {t_lim + 5.0:.1f}s timeout.",
                exit_code=None,
                timed_out=True,
                truncated=False,
                elapsed_s=elapsed,
                sandbox_error=not self.is_running(),
                error_message="Outer docker exec timeout",
            )
        except Exception as exc:  # noqa: BLE001
            self.sandbox_failures += 1
            return BashExecResult(
                command=command,
                stdout="",
                stderr=repr(exc),
                exit_code=None,
                timed_out=False,
                truncated=False,
                elapsed_s=time.perf_counter() - t0,
                sandbox_error=True,
                error_message=repr(exc),
            )

    def extract_whitelisted_files(self, subdir: str = "inherited") -> dict[str, bytes]:
        """Extract regular whitelisted text/code files under /work/<subdir> cleanly."""
        if not self.container_id:
            return {}
        rel_sub = validate_container_rel_path(subdir, enforce_ext=False)
        chk = subprocess.run(
            ["docker", "exec", "-u", "1000:1000", "-w", "/work", self.container_name, "test", "-d", rel_sub],
            capture_output=True,
            timeout=10,
        )
        if chk.returncode != 0:
            return {}
        proc = subprocess.run(
            ["docker", "exec", "-u", "1000:1000", "-w", "/work", self.container_name, "tar", "-cf", "-", rel_sub],
            capture_output=True,
            timeout=15,
        )
        if proc.returncode != 0:
            return {}
        extracted: dict[str, bytes] = {}
        with tarfile.open(fileobj=io.BytesIO(proc.stdout), mode="r:") as tf:
            for m in tf.getmembers():
                if m.issym() or m.islnk() or not m.isreg():
                    continue
                if m.size > MAX_FILE_BYTES:
                    continue
                try:
                    clean_name = validate_container_rel_path(m.name, enforce_ext=True)
                except ValueError:
                    continue
                f = tf.extractfile(m)
                if f is not None:
                    extracted[clean_name] = f.read()
        return extracted

    def cleanup(self) -> bool:
        """Force-remove container and confirm it no longer exists."""
        if not self.container_id and not self.container_name:
            return True
        subprocess.run(
            ["docker", "rm", "-f", self.container_name],
            capture_output=True,
            text=True,
            timeout=20,
        )
        chk = subprocess.run(
            ["docker", "ps", "-a", "-q", "--filter", f"name=^{self.container_name}$"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.container_id = None
        return chk.returncode == 0 and chk.stdout.strip() == ""

    def __enter__(self) -> "IsolatedDockerSandbox":
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.cleanup()


class DockerPythonExecutor:
    """Ephemeral per-call isolated Docker container executing Python 3 with `-I` and zero host mounts."""

    def __init__(self, budget: Any = DEFAULT_WORKSPACE_LIMITS) -> None:
        self.budget = budget

    def _check_ready(self) -> dict[str, Any]:
        return check_docker_sandbox_ready(self.budget.docker_image)

    def _extraction_policy(self, path: str) -> str:
        """Standard workspace data by default; subclasses can skip/archive reserved files."""
        return "workspace"

    def execute(
        self,
        *,
        files: dict[str, bytes],
        code: str | None = None,
        script_path: str | None = None,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        status = self._check_ready()
        if not status.get("ready"):
            raise DockerSandboxUnavailableError(
                f"Refusing host execution because Docker sandbox is not ready: {status.get('reason')}"
            )

        if (code is None and not script_path) or (code is not None and script_path):
            raise WorkspaceValidationError("Provide exactly one of `code` or `script_path`.")

        t_lim = min(float(timeout_s or self.budget.python_timeout_s), float(self.budget.python_timeout_s))
        inject_payload = dict(files)
        target_rel = script_path
        if code is not None:
            raw_code = code.encode("utf-8")
            if len(raw_code) > self.budget.max_file_bytes:
                raise WorkspaceValidationError(f"Inline code exceeds max_file_bytes ({self.budget.max_file_bytes})")
            target_rel = "_p13_inline_run.py"
            inject_payload[target_rel] = raw_code
        else:
            target_rel = sanitize_workspace_rel_path(str(script_path), (".py",))
            if target_rel not in inject_payload:
                raise FileNotFoundError(f"Script not found in workspace: {target_rel}")

        sandbox = IsolatedDockerSandbox(
            image=self.budget.docker_image,
            name_prefix="socialexec_py",
            cpus="1.0",
            memory="512m",
            pids_limit=64,
            work_tmpfs_mb=64,
            tmp_tmpfs_mb=32,
            default_timeout_s=t_lim,
            max_output_chars=self.budget.max_tool_output_chars,
        )
        posture: dict[str, Any] | None = None
        try:
            posture = sandbox.start()
            self._inject_raw_tar(sandbox, inject_payload)
            cmd = self._python_command(target_rel)
            exec_res = sandbox.exec_bash(cmd, timeout_s=t_lim, max_output_chars=self.budget.max_tool_output_chars)
            extracted = self._extract_work_tar(sandbox)
            return {
                "ok": exec_res.exit_code == 0 and not exec_res.timed_out and not exec_res.sandbox_error,
                "exit_code": exec_res.exit_code,
                "timed_out": exec_res.timed_out,
                "truncated": exec_res.truncated,
                "elapsed_s": round(exec_res.elapsed_s, 4),
                "stdout": exec_res.stdout,
                "stderr": exec_res.stderr,
                "sandbox_error": exec_res.sandbox_error,
                "error_message": exec_res.error_message,
                "security_posture": posture,
                "updated_files": extracted,
            }
        finally:
            cleaned = sandbox.cleanup()
            if not cleaned:
                raise DockerSandboxUnavailableError(
                    f"Failed to verify removal of ephemeral container {sandbox.container_name}"
                )

    def _python_command(self, target_rel: str) -> str:
        return f"python3 -I -B {shlex.quote('./' + target_rel)}"

    def _workspace_directories(self) -> tuple[str, ...]:
        return ()

    def _inject_raw_tar(self, sandbox: IsolatedDockerSandbox, files: dict[str, bytes]) -> None:
        inject_raw_tar(sandbox, files, directories=self._workspace_directories())

    def _extract_work_tar(self, sandbox: IsolatedDockerSandbox) -> dict[str, bytes]:
        proc = subprocess.run(
            ["docker", "exec", "-u", "1000:1000", "-w", "/work", sandbox.container_name, "tar", "-cf", "-", "."],
            capture_output=True,
            timeout=15,
        )
        if proc.returncode != 0:
            return {}
        out: dict[str, bytes] = {}
        total_bytes = 0
        workspace_count = 0
        with tarfile.open(fileobj=io.BytesIO(proc.stdout), mode="r:") as tf:
            for m in tf.getmembers():
                if m.issym() or m.islnk() or not m.isreg():
                    continue
                if m.size > self.budget.max_file_bytes:
                    continue
                raw_name = m.name[2:] if m.name.startswith("./") else m.name
                try:
                    clean = sanitize_workspace_rel_path(raw_name, self.budget.allowed_extensions)
                except WorkspaceValidationError:
                    continue
                policy = self._extraction_policy(clean)
                if policy == "skip":
                    continue
                if policy == "workspace" and workspace_count >= self.budget.max_workspace_files:
                    continue
                f = tf.extractfile(m)
                if f is None:
                    continue
                data = f.read()
                if len(data) > self.budget.max_file_bytes:
                    continue
                if policy == "workspace":
                    if total_bytes + len(data) > self.budget.max_workspace_total_bytes:
                        continue
                    total_bytes += len(data)
                    workspace_count += 1
                out[clean] = data
        return out


class PrivatePythonExecutor(DockerPythonExecutor):
    """Extract bounded regular files with separate task/ and private/ directories."""

    def execute(
        self,
        *,
        files: dict[str, bytes],
        code: str | None = None,
        script_path: str | None = None,
        timeout_s: float | None = None,
        consult_handler: Any = None,
        consult_timeout_s: float = 120.0,
        cancel_event: Any = None,
        extra_readonly_files: dict[str, bytes] | None = None,
    ) -> dict[str, Any]:
        if consult_handler is not None:
            from socialrsi.workspace.python_consult_bridge import execute_bridged_python

            return execute_bridged_python(
                files=files,
                consult_handler=consult_handler,
                budget=self.budget,
                code=code,
                script_path=script_path,
                timeout_s=timeout_s,
                consult_timeout_s=consult_timeout_s,
                cancel_event=cancel_event,
                extra_readonly_files=extra_readonly_files,
            )
        return super().execute(files=files, code=code, script_path=script_path, timeout_s=timeout_s)

    def _workspace_directories(self) -> tuple[str, ...]:
        return ("task", "private")

    def _python_command(self, target_rel: str) -> str:
        # Retain isolated Python and its standard-library precedence. Only
        # add the guest workspace paths; never add a host path or credentials.
        bootstrap = (
            "import sys, runpy; sys.path.extend(['/work/task', '/work/private', '/work']); "
            "sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')"
        )
        return f"python3 -I -B -c {shlex.quote(bootstrap)} {shlex.quote('./' + target_rel)}"

    def _extract_work_tar(self, sandbox: IsolatedDockerSandbox) -> dict[str, bytes]:
        # The shared archive reader rejects traversal, duplicates and oversized
        # files instead of silently dropping them (which could corrupt a draft).
        proc = subprocess.run(
            ["docker", "exec", "-u", "1000:1000", "-w", "/work", sandbox.container_name, "tar", "-cf", "-", "."],
            capture_output=True,
            timeout=15,
            check=True,
        )
        try:
            files = extract_tar(proc.stdout)
        except ValueError as exc:
            raise WorkspaceValidationError(str(exc)) from exc
        return {k: v for k, v in files.items() if k.startswith(("private/", "task/"))}
