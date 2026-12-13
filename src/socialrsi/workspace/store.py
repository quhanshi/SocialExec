"""Episode-private file storage, versioning, staging, and usage statistics.

Shared by both standalone episode workspaces and CI's DualWorkspace so private
file validation, quotas, persistence, and event semantics exist in one place.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import PurePosixPath
from typing import Any

from socialrsi.core.models import WorkspaceLimits
from socialrsi.workspace.errors import WorkspaceValidationError
from socialrsi.workspace.paths import digest, safe_path, sanitize_workspace_rel_path, truncate_text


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

    Enforces extension/path safety, quotas, version hashes, and turn-local vs
    episode-persistent lifecycle without touching host files or leaking data
    across seats or episodes.
    """

    episode_id: str = ""
    role_name: str = ""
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

    def validate_files_map(self, files: dict[str, bytes]) -> None:
        """Validate a complete private file dictionary against path, extension, and byte quotas."""
        if (
            len(files) > self.limits.max_workspace_files
            or sum(map(len, files.values())) > self.limits.max_workspace_total_bytes
        ):
            raise ValueError("Private workspace quota exceeded")
        allowed = tuple(ext.lower() for ext in self.limits.allowed_extensions)
        for path, data in files.items():
            safe_path(path)
            if not isinstance(data, bytes) or len(data) > self.limits.max_file_bytes:
                raise ValueError("Invalid or oversized private file")
            if PurePosixPath(path).suffix.lower() not in allowed or any(p.startswith(".") for p in path.split("/")):
                raise ValueError("Unsupported private file name or extension")

    def write_strict(self, path: str, content: str) -> tuple[str, bytes, str]:
        """Validate and write a UTF-8 private file, returning ``(rel_path, data, sha256)``."""
        rel = safe_path(path)
        if not isinstance(content, str):
            raise ValueError("Expected text content")
        data = content.encode("utf-8")
        updated = {**self.files, rel: data}
        self.validate_files_map(updated)
        self.files = updated
        self.file_origin_round[rel] = self.current_round
        self.stats.write_count += 1
        return rel, data, digest(data)

    def replace_all_strict(self, new_files: dict[str, bytes]) -> list[tuple[str, str | None]]:
        """Atomically validate and replace all private files; return changed ``(path, new_sha_or_none)``."""
        self.validate_files_map(new_files)
        changes: list[tuple[str, str | None]] = []
        new_origins: dict[str, int] = {}
        for path in sorted(self.files.keys() | new_files.keys()):
            if self.files.get(path) != new_files.get(path):
                changes.append((path, digest(new_files[path]) if path in new_files else None))
                if path in new_files:
                    new_origins[path] = self.current_round
            elif path in new_files:
                new_origins[path] = self.file_origin_round.get(path, self.current_round)
        self.files = dict(new_files)
        self.file_origin_round = new_origins
        return changes

    def read_chunk(self, rel_path: str, *, offset: int = 0, max_chars: int = 3000, max_json_len: int = 4200) -> dict[str, Any]:
        """Read a bounded UTF-8 chunk of an existing private file by relative path."""
        if rel_path not in self.files:
            raise ValueError("File does not exist")
        if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
            raise ValueError("Expected nonnegative offset")
        data = self.files[rel_path]
        text = data.decode("utf-8", errors="replace")
        end = min(len(text), offset + max_chars)
        while len(json.dumps(text[offset:end], ensure_ascii=False)) > max_json_len:
            end = offset + (end - offset) // 2
        chunk = text[offset:end]
        self.stats.read_count += 1
        origin = self.file_origin_round.get(rel_path, self.current_round)
        if origin < self.current_round and chunk:
            self.stats.reused_files_across_turns += 1
        return {
            "content": chunk,
            "sha256": digest(data),
            "next_offset": end if end < len(text) else None,
            "chars": len(chunk),
        }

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
