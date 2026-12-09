"""Independent isolated Docker Linux Bash executor (zero host mounts, no network, non-root)."""

from __future__ import annotations

import io
import json
import posixpath
import subprocess
import tarfile
import time
import uuid
from dataclasses import dataclass
from typing import Any

ALLOWED_EXTENSIONS = frozenset({".py", ".md", ".json", ".txt", ".sh"})
MAX_FILE_BYTES = 64 * 1024
DEFAULT_IMAGE = "socialrsi-bash:py312"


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


def _validate_rel_path(rel_path: str, *, enforce_ext: bool = True) -> str:
    norm = posixpath.normpath(rel_path.replace("\\", "/")).lstrip("/")
    if not norm or norm == "." or norm.startswith("..") or "/../" in norm:
        raise ValueError(f"Unsafe container relative path: {rel_path!r}")
    if enforce_ext:
        _, ext = posixpath.splitext(norm)
        if ext.lower() not in ALLOWED_EXTENSIONS:
            raise ValueError(f"Disallowed file extension for {norm!r}; allowed={sorted(ALLOWED_EXTENSIONS)}")
    return norm


def _truncate_text(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    head = limit // 2
    tail = limit - head
    return text[:head] + "\n...[truncated]...\n" + text[-tail:], True


class IsolatedDockerSandbox:
    """Lifecycle manager for one isolated non-root, network-none Linux container per episode."""

    def __init__(
        self,
        *,
        image: str = DEFAULT_IMAGE,
        name_prefix: str = "socialrsi_p3",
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
                rel = _validate_rel_path(raw_rel, enforce_ext=True)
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
            raise RuntimeError(f"Failed to inject files into {self.container_name}: {proc.stderr.decode('utf-8', 'replace')}")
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
        # Use GNU coreutils `timeout -k 1s` inside the Linux container so timed-out subtrees die cleanly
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
            stdout, tr1 = _truncate_text(raw_out, out_lim)
            stderr, tr2 = _truncate_text(raw_err, out_lim // 2)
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
            # Clean up inner user processes other than PID 1 (`sleep infinity`)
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
        rel_sub = _validate_rel_path(subdir, enforce_ext=False)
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
                    clean_name = _validate_rel_path(m.name, enforce_ext=True)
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
