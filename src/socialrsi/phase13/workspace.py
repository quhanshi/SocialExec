"""Phase 13 isolated workspace wrapper over socialrsi.workspace primitives.

Retains historical Phase 13 arm/budget bindings while delegating Docker execution,
path sanitization, and validation errors to ``socialrsi.workspace``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import subprocess
from typing import Any

from socialrsi.phase13.config import (
    ARM_SPECS,
    FROZEN_BUDGET,
    Phase13Arm,
    Phase13BudgetConfig,
)
from socialrsi.workspace.errors import (
    DockerSandboxUnavailableError,
    WorkspaceValidationError,
)
from socialrsi.workspace.paths import (
    digest as _digest,
    sanitize_workspace_rel_path,
    truncate_text as _truncate_output,
)
from socialrsi.workspace.sandbox import (
    DockerPythonExecutor as _BaseDockerPythonExecutor,
    IsolatedDockerSandbox,
    check_docker_sandbox_ready as _check_docker_sandbox_ready,
)
from socialrsi.workspace.store import WorkspaceStats


def check_docker_sandbox_ready(image: str = FROZEN_BUDGET.docker_image) -> dict[str, Any]:
    """Check Docker readiness using the Phase 13 default image."""
    return _check_docker_sandbox_ready(image)


class DockerPythonExecutor(_BaseDockerPythonExecutor):
    """Phase 13 compatibility executor bound to FROZEN_BUDGET by default."""

    def __init__(self, budget: Phase13BudgetConfig = FROZEN_BUDGET) -> None:
        super().__init__(budget)

    def _check_ready(self) -> dict[str, Any]:
        # Route through module-level function so legacy monkeypatches on
        # ``socialrsi.phase13.workspace.check_docker_sandbox_ready`` remain effective.
        return check_docker_sandbox_ready(self.budget.docker_image)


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
        return {
            k: {
                "bytes": len(v),
                "sha256": _digest(v)[:16],
                "written_round": self.file_origin_round.get(k, self.current_round),
            }
            for k, v in sorted(self.files.items())
        }


__all__ = [
    "DockerPythonExecutor",
    "DockerSandboxUnavailableError",
    "IsolatedDockerSandbox",
    "Phase13Workspace",
    "WorkspaceStats",
    "WorkspaceValidationError",
    "check_docker_sandbox_ready",
    "sanitize_workspace_rel_path",
    "subprocess",
]
