"""Phase 13 isolated workspace store and ephemeral Docker-only Python 3 executor."""

from __future__ import annotations

from dataclasses import dataclass, field
import io
import json
import posixpath
import shlex
import subprocess
import tarfile
from typing import Any

from socialrsi.phase3.docker_bash import IsolatedDockerSandbox
from socialrsi.phase13.config import (
    ARM_SPECS,
    FROZEN_BUDGET,
    Phase13Arm,
    Phase13BudgetConfig,
)


class WorkspaceValidationError(ValueError):
    """Raised when a path, extension, or workspace quota violates Phase 13 limits."""


class DockerSandboxUnavailableError(RuntimeError):
    """Raised whenever Docker isolation is requested but daemon/image is unavailable.

    Phase 13 strictly forbids host-side Python execution fallbacks.
    """


def sanitize_workspace_rel_path(rel_path: str, allowed_extensions: tuple[str, ...]) -> str:
    norm = posixpath.normpath((rel_path or "").strip().replace("\\", "/")).lstrip("/")
    if not norm or norm in {".", ".."} or norm.startswith("..") or "/../" in norm:
        raise WorkspaceValidationError(f"Invalid relative path: {rel_path!r}")
    parts = norm.split("/")
    for seg in parts:
        if not seg or seg.startswith(".") or seg == "__pycache__":
            raise WorkspaceValidationError(f"Disallowed hidden or cache path segment in {norm!r}")
    _, ext = posixpath.splitext(norm)
    if ext.lower() not in allowed_extensions:
        raise WorkspaceValidationError(
            f"Disallowed file extension for {norm!r}; allowed={list(allowed_extensions)}"
        )
    if norm == "_p13_inline_run.py":
        raise WorkspaceValidationError("Reserved internal filename `_p13_inline_run.py`")
    return norm


def _truncate_output(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    head = limit // 2
    tail = limit - head
    return text[:head] + "\n...[truncated]...\n" + text[-tail:], True


def check_docker_sandbox_ready(image: str = FROZEN_BUDGET.docker_image) -> dict[str, Any]:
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


@dataclass
class WorkspaceStats:
    write_count: int = 0
    read_count: int = 0
    list_count: int = 0
    exec_count: int = 0
    exec_error_count: int = 0
    reused_files_across_turns: int = 0
    turn_wipes: int = 0
    truncated_outputs: int = 0
    quota_errors: int = 0

    def to_dict(self) -> dict[str, int]:
        return {
            "write_count": self.write_count,
            "read_count": self.read_count,
            "list_count": self.list_count,
            "exec_count": self.exec_count,
            "exec_error_count": self.exec_error_count,
            "reused_files_across_turns": self.reused_files_across_turns,
            "turn_wipes": self.turn_wipes,
            "truncated_outputs": self.truncated_outputs,
            "quota_errors": self.quota_errors,
        }


class DockerPythonExecutor:
    """Ephemeral per-call isolated Docker container executing Python 3 with `-I` and zero host mounts."""

    def __init__(self, budget: Phase13BudgetConfig = FROZEN_BUDGET) -> None:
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
            name_prefix="socialrsi_p13",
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
        if not files and not self._workspace_directories():
            return
        buf = io.BytesIO()
        created_dirs: set[str] = set()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            for directory in self._workspace_directories():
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
                finfo.mode = 0o644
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


@dataclass
class Phase13Workspace:
    """Per-episode, per-role isolated workspace enforcing A/B/C/D permission and persistence boundaries."""

    arm: Phase13Arm
    episode_id: str
    role_name: str
    budget: Phase13BudgetConfig = FROZEN_BUDGET
    executor: DockerPythonExecutor | Any | None = None
    files: dict[str, bytes] = field(default_factory=dict)
    file_origin_round: dict[str, int] = field(default_factory=dict)
    current_round: int = 1
    stats: WorkspaceStats = field(default_factory=WorkspaceStats)

    def __post_init__(self) -> None:
        self.spec = ARM_SPECS[self.arm]
        if self.executor is None and self.spec.can_exec_python:
            self.executor = DockerPythonExecutor(self.budget)

    def begin_round(self, round_no: int) -> None:
        self.current_round = int(round_no)

    def end_round(self) -> None:
        if not self.spec.persist_across_turns:
            if self.files:
                self.files.clear()
                self.file_origin_round.clear()
            self.stats.turn_wipes += 1

    def list_files(self) -> dict[str, Any]:
        self.stats.list_count += 1
        entries = [
            {
                "path": path,
                "bytes": len(data),
                "written_round": self.file_origin_round.get(path, self.current_round),
            }
            for path, data in sorted(self.files.items())
        ]
        total_bytes = sum(len(d) for d in self.files.values())
        return {
            "ok": True,
            "persist_across_turns": self.spec.persist_across_turns,
            "file_count": len(entries),
            "total_bytes": total_bytes,
            "files": entries,
        }

    def read_file(self, path: str) -> dict[str, Any]:
        self.stats.read_count += 1
        try:
            rel = sanitize_workspace_rel_path(path, self.budget.allowed_extensions)
        except WorkspaceValidationError as exc:
            return {"ok": False, "error": str(exc)}
        if rel not in self.files:
            return {"ok": False, "error": f"File not found: {rel}"}
        origin = self.file_origin_round.get(rel, self.current_round)
        if origin < self.current_round:
            self.stats.reused_files_across_turns += 1
        text = self.files[rel].decode("utf-8", errors="replace")
        clipped, trunc = _truncate_output(text, self.budget.max_tool_output_chars)
        if trunc:
            self.stats.truncated_outputs += 1
        return {
            "ok": True,
            "path": rel,
            "bytes": len(self.files[rel]),
            "written_round": origin,
            "reused_from_earlier_round": origin < self.current_round,
            "truncated": trunc,
            "content": clipped,
        }

    def write_file(self, path: str, content: str) -> dict[str, Any]:
        self.stats.write_count += 1
        try:
            rel = sanitize_workspace_rel_path(path, self.budget.allowed_extensions)
        except WorkspaceValidationError as exc:
            self.stats.quota_errors += 1
            return {"ok": False, "error": str(exc)}
        data = (content or "").encode("utf-8")
        if len(data) > self.budget.max_file_bytes:
            self.stats.quota_errors += 1
            return {
                "ok": False,
                "error": f"File `{rel}` size {len(data)} exceeds limit {self.budget.max_file_bytes} bytes.",
            }
        new_files = dict(self.files)
        new_files[rel] = data
        if len(new_files) > self.budget.max_workspace_files:
            self.stats.quota_errors += 1
            return {
                "ok": False,
                "error": f"Workspace file count exceeds limit {self.budget.max_workspace_files}.",
            }
        total_bytes = sum(len(v) for v in new_files.values())
        if total_bytes > self.budget.max_workspace_total_bytes:
            self.stats.quota_errors += 1
            return {
                "ok": False,
                "error": f"Workspace total bytes {total_bytes} exceeds limit {self.budget.max_workspace_total_bytes}.",
            }
        self.files = new_files
        self.file_origin_round[rel] = self.current_round
        return {
            "ok": True,
            "path": rel,
            "bytes": len(data),
            "written_round": self.current_round,
            "file_count": len(self.files),
            "total_bytes": total_bytes,
        }

    def run_python(
        self,
        *,
        code: str | None = None,
        script_path: str | None = None,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        if not self.spec.can_exec_python or self.executor is None:
            raise PermissionError(f"Arm `{self.arm}` does not permit Python execution.")
        self.stats.exec_count += 1
        if script_path:
            try:
                rel = sanitize_workspace_rel_path(script_path, (".py",))
                if rel in self.files and self.file_origin_round.get(rel, self.current_round) < self.current_round:
                    self.stats.reused_files_across_turns += 1
            except WorkspaceValidationError:
                pass
        res = self.executor.execute(
            files=dict(self.files),
            code=code,
            script_path=script_path,
            timeout_s=timeout_s,
        )
        if not res.get("ok"):
            self.stats.exec_error_count += 1
        if res.get("truncated"):
            self.stats.truncated_outputs += 1
        updated = res.pop("updated_files", None)
        if isinstance(updated, dict):
            # Preserve origin round for unchanged files; assign current_round for newly created/modified files
            merged: dict[str, bytes] = {}
            new_origins: dict[str, int] = {}
            for k, v in sorted(updated.items()):
                merged[k] = v
                if k in self.files and self.files[k] == v:
                    new_origins[k] = self.file_origin_round.get(k, self.current_round)
                else:
                    new_origins[k] = self.current_round
            self.files = merged
            self.file_origin_round = new_origins
        return res

    def snapshot_files(self) -> dict[str, str]:
        return {k: v.decode("utf-8", errors="replace") for k, v in sorted(self.files.items())}

    def snapshot_hashes(self) -> dict[str, dict[str, Any]]:
        import hashlib

        return {
            k: {
                "bytes": len(v),
                "sha256": hashlib.sha256(v).hexdigest()[:16],
                "written_round": self.file_origin_round.get(k, self.current_round),
            }
            for k, v in sorted(self.files.items())
        }
