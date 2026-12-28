"""Read-only offline loader for experiment runs, manifests, valid episodes, and journals.

Never mutates historical files, never calls online models, and never requires Docker.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
from typing import Any

from socialrsi.archive import repo_path
from socialrsi.runtime.storage import read_jsonl


class EpisodeConflictError(ValueError):
    """Raised when duplicate valid records exist for the same record_key with conflicting outcomes."""


class BatchValidationError(ValueError):
    """Raised when cross-batch manifests, keys, arms, seeds, or fingerprints fail strict validation."""


def transcript_folder(run_dir: Path, arm: str, record_key: str) -> Path:
    return Path(run_dir) / "transcripts" / arm / hashlib.sha256(record_key.encode("utf-8")).hexdigest()[:24]


def resolve_episode_artifact(
    run_dir: Path,
    row: dict[str, Any],
    field: str,
    fallback_filename: str,
    *,
    repo_root: Path | None = None,
) -> Path:
    """Resolve an episode artifact path, supporting run-anchored, legacy repo-relative, and hash lookup."""
    run_root = Path(run_dir).resolve()
    raw = row.get(field)
    if isinstance(raw, str) and raw.strip():
        rel = Path(raw.replace("\\", "/"))
        if row.get("path_anchor") == "run_dir":
            candidate = (run_root / rel).resolve()
            if not candidate.is_relative_to(run_root):
                raise ValueError(f"Episode artifact escapes run_dir: {raw!r}")
            return candidate
        # Portable fallback: check relative to run_dir first even if anchor absent
        if not rel.is_absolute():
            candidate = (run_root / rel).resolve()
            if candidate.is_relative_to(run_root) and candidate.is_file():
                return candidate
            if repo_root is not None:
                legacy = repo_path(Path(repo_root).resolve(), rel).resolve()
                if legacy.is_file():
                    return legacy
    return transcript_folder(run_root, str(row["arm"]), str(row["record_key"])) / fallback_filename


def load_manifest(run_dir: Path) -> dict[str, Any] | None:
    manifest_path = Path(run_dir) / "frozen_manifest.json"
    if not manifest_path.is_file():
        return None
    return json.loads(manifest_path.read_text(encoding="utf-8-sig"))


def _records_conflict(first: dict[str, Any], second: dict[str, Any]) -> bool:
    for key in ("pass", "ended", "model", "reasoning_effort", "path", "arm", "version", "seed", "gate_path"):
        if first.get(key) != second.get(key):
            return True
    first_score = (first.get("score_raw") or {}).get("outcome")
    second_score = (second.get("score_raw") or {}).get("outcome")
    if first_score != second_score:
        return True
    return False


@dataclass(frozen=True)
class EpisodeLoadReport:
    """Result of scanning episodes.jsonl without modifying any historical file."""

    valid: dict[str, dict[str, Any]]
    error_rows: list[dict[str, Any]] = field(default_factory=list)
    total_rows: int = 0
    duplicate_identical_valid: int = 0


def load_episode_report(run_dir: Path, *, strict_conflicts: bool = True) -> EpisodeLoadReport:
    """Load valid episodes separately from infrastructure/attempt error rows.

    - Rows with ``error is not None`` are recorded under ``error_rows`` and never
      counted as valid task outcomes.
    - Valid reruns (``error is None``, even when ``pass is False``) are preserved.
    - Duplicate valid rows for the same ``record_key`` with conflicting outcomes
      raise ``EpisodeConflictError`` when ``strict_conflicts=True``.
    """
    episodes_path = Path(run_dir) / "episodes.jsonl"
    valid: dict[str, dict[str, Any]] = {}
    error_rows: list[dict[str, Any]] = []
    total_rows = 0
    duplicate_identical = 0

    for row in read_jsonl(episodes_path):
        total_rows += 1
        if row.get("error") is not None:
            error_rows.append(row)
            continue
        key = row.get("record_key")
        if not key:
            raise ValueError(f"Valid episode row missing record_key in {episodes_path}")
        key = str(key)
        if key in valid:
            if strict_conflicts and _records_conflict(valid[key], row):
                raise EpisodeConflictError(
                    f"Conflicting valid episode records for record_key={key!r} in {episodes_path}"
                )
            duplicate_identical += 1
        valid[key] = row

    return EpisodeLoadReport(
        valid=valid,
        error_rows=error_rows,
        total_rows=total_rows,
        duplicate_identical_valid=duplicate_identical,
    )


def load_valid_episodes(run_dir: Path, *, strict_conflicts: bool = True) -> dict[str, dict[str, Any]]:
    """Return mapping of ``record_key -> valid episode record`` with conflict checking."""
    return load_episode_report(run_dir, strict_conflicts=strict_conflicts).valid


def load_transcript_pair(
    run_dir: Path,
    row: dict[str, Any],
    *,
    repo_root: Path | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Read (official_transcript, private_trace) for a valid episode record if present on disk."""
    official_path = resolve_episode_artifact(run_dir, row, "transcript_path", "official.json", repo_root=repo_root)
    private_path = resolve_episode_artifact(run_dir, row, "private_trace_path", "private.json", repo_root=repo_root)
    official = json.loads(official_path.read_text(encoding="utf-8-sig")) if official_path.is_file() else None
    private = json.loads(private_path.read_text(encoding="utf-8-sig")) if private_path.is_file() else None
    return official, private


def resolve_legacy_run(root: Path, run_id: str, *, legacy_phase: str | None = None) -> Path:
    """Resolve an existing local run directory without moving historical data."""
    root = Path(root)
    candidate_direct = Path(run_id)
    if candidate_direct.is_dir():
        return candidate_direct
    relocated = repo_path(root, candidate_direct)
    if relocated != root / candidate_direct and relocated.is_dir():
        return relocated
    phases = [legacy_phase] if legacy_phase else [f"phase{n}" for n in range(17, 1, -1)]
    for phase in phases:
        candidate = repo_path(root, phase) / "runs" / run_id
        if candidate.is_dir():
            return candidate
    raise FileNotFoundError(f"Could not locate historical run directory for {run_id!r} under {root}")
