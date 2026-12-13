"""Read-only offline loader for experiment runs, manifests, valid episodes, and journals.

Never mutates historical files, never calls online models, and never requires Docker.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
from typing import Any

from socialrsi.runtime.storage import read_jsonl


class EpisodeConflictError(ValueError):
    """Raised when duplicate valid records exist for the same record_key with conflicting outcomes."""


def transcript_folder(run_dir: Path, arm: str, record_key: str) -> Path:
    return Path(run_dir) / "transcripts" / arm / hashlib.sha256(record_key.encode("utf-8")).hexdigest()[:24]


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


def load_transcript_pair(run_dir: Path, row: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Read (official_transcript, private_trace) for a valid episode record if present on disk."""
    folder = transcript_folder(Path(run_dir), row["arm"], row["record_key"])
    official_path = folder / "official.json"
    private_path = folder / "private.json"
    official = json.loads(official_path.read_text(encoding="utf-8-sig")) if official_path.is_file() else None
    private = json.loads(private_path.read_text(encoding="utf-8-sig")) if private_path.is_file() else None
    return official, private


def resolve_legacy_run(root: Path, run_id: str, *, legacy_phase: str | None = None) -> Path:
    """Resolve an existing local run directory without moving historical data."""
    root = Path(root)
    candidate_direct = Path(run_id)
    if candidate_direct.is_dir():
        return candidate_direct
    phases = [legacy_phase] if legacy_phase else [f"phase{n}" for n in range(17, 1, -1)]
    for phase in phases:
        candidate = root / phase / "runs" / run_id
        if candidate.is_dir():
            return candidate
    raise FileNotFoundError(f"Could not locate historical run directory for {run_id!r} under {root}")
