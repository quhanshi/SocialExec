"""Episode-private file storage, versioning, staging, and usage statistics."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from socialrsi.core.models import WorkspaceLimits
from socialrsi.workspace.errors import WorkspaceValidationError
from socialrsi.workspace.paths import digest, sanitize_workspace_rel_path, truncate_text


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


@dataclass(frozen=True)
class StagedFile:
    data: bytes
    base_sha256: str | None  # None means the target was absent when execution began.
    revision: int


@dataclass(frozen=True)
class CheckReceipt:
    script_sha256: str
    event_scope: tuple
    observations_sha256: str
    file_hashes: dict[str, str]
    file_versions: dict[str, tuple]
    result: dict


@dataclass
class EpisodeWorkspaceStore:
    """In-memory per-episode, per-role isolated workspace store.

    Enforces extension/path safety, quotas, and turn-local vs episode-persistent
    lifecycle without touching host files or leaking data across seats/episodes.
    """

    episode_id: str
    role_name: str
    persist_across_turns: bool = True
    limits: WorkspaceLimits = field(default_factory=WorkspaceLimits)
    files: dict[str, bytes] = field(default_factory=dict)
    file_origin_round: dict[str, int] = field(default_factory=dict)
    current_round: int = 1
    stats: WorkspaceStats = field(default_factory=WorkspaceStats)

    def begin_round(self, round_no: int) -> None:
        self.current_round = int(round_no)

    def end_round(self) -> None:
        if not self.persist_across_turns:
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
            "persist_across_turns": self.persist_across_turns,
            "file_count": len(entries),
            "total_bytes": total_bytes,
            "files": entries,
        }

    def read_file(self, path: str) -> dict[str, Any]:
        self.stats.read_count += 1
        try:
            rel = sanitize_workspace_rel_path(path, self.limits.allowed_extensions)
        except WorkspaceValidationError as exc:
            return {"ok": False, "error": str(exc)}
        if rel not in self.files:
            return {"ok": False, "error": f"File not found: {rel}"}
        origin = self.file_origin_round.get(rel, self.current_round)
        if origin < self.current_round:
            self.stats.reused_files_across_turns += 1
        text = self.files[rel].decode("utf-8", errors="replace")
        clipped, trunc = truncate_text(text, self.limits.max_tool_output_chars)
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
            rel = sanitize_workspace_rel_path(path, self.limits.allowed_extensions)
        except WorkspaceValidationError as exc:
            self.stats.quota_errors += 1
            return {"ok": False, "error": str(exc)}
        data = (content or "").encode("utf-8")
        if len(data) > self.limits.max_file_bytes:
            self.stats.quota_errors += 1
            return {
                "ok": False,
                "error": f"File `{rel}` size {len(data)} exceeds limit {self.limits.max_file_bytes} bytes.",
            }
        new_files = dict(self.files)
        new_files[rel] = data
        if len(new_files) > self.limits.max_workspace_files:
            self.stats.quota_errors += 1
            return {
                "ok": False,
                "error": f"Workspace file count exceeds limit {self.limits.max_workspace_files}.",
            }
        total_bytes = sum(len(v) for v in new_files.values())
        if total_bytes > self.limits.max_workspace_total_bytes:
            self.stats.quota_errors += 1
            return {
                "ok": False,
                "error": f"Workspace total bytes {total_bytes} exceeds limit {self.limits.max_workspace_total_bytes}.",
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

    def snapshot_files(self) -> dict[str, str]:
        return {k: v.decode("utf-8", errors="replace") for k, v in sorted(self.files.items())}

    def snapshot_hashes(self) -> dict[str, dict[str, Any]]:
        return {
            k: {
                "bytes": len(v),
                "sha256": digest(v)[:16],
                "written_round": self.file_origin_round.get(k, self.current_round),
            }
            for k, v in sorted(self.files.items())
        }
