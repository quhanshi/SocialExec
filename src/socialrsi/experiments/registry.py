"""Registry of functional experiment definitions and legacy phase mappings."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from socialrsi.analysis.loader import resolve_legacy_run

ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class ExperimentRecord:
    experiment_id: str
    title: str
    legacy_phases: tuple[int, ...]
    legacy_paths: tuple[str, ...]
    run_ids: tuple[str, ...]
    protocol_version: str
    status: str
    entrypoint: str
    legacy_entrypoint: str
    reports: tuple[str, ...]
    outputs: str
    summary: str
    manifest_path: Path
    raw: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.raw,
            "manifest_path": str(self.manifest_path),
        }


def load_experiment_registry(root: Path = ROOT) -> dict[str, ExperimentRecord]:
    """Scan top-level ``experiments/**/manifest.yaml`` and return indexed ExperimentRecords."""
    exp_root = Path(root) / "experiments"
    records: dict[str, ExperimentRecord] = {}
    if not exp_root.is_dir():
        return records
    for manifest_path in sorted(exp_root.rglob("manifest.yaml")):
        raw = yaml.safe_load(manifest_path.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict) or not raw.get("experiment_id"):
            continue
        eid = str(raw["experiment_id"])
        records[eid] = ExperimentRecord(
            experiment_id=eid,
            title=str(raw.get("title") or eid),
            legacy_phases=tuple(int(p) for p in (raw.get("legacy_phases") or ())),
            legacy_paths=tuple(str(p) for p in (raw.get("legacy_paths") or ())),
            run_ids=tuple(str(r) for r in (raw.get("run_ids") or ())),
            protocol_version=str(raw.get("protocol_version") or ""),
            status=str(raw.get("status") or "archived_readable"),
            entrypoint=str(raw.get("entrypoint") or ""),
            legacy_entrypoint=str(raw.get("legacy_entrypoint") or ""),
            reports=tuple(str(r) for r in (raw.get("reports") or ())),
            outputs=str(raw.get("outputs") or ""),
            summary=str(raw.get("summary") or ""),
            manifest_path=manifest_path,
            raw=raw,
        )
    return records


def list_experiments(root: Path = ROOT) -> list[ExperimentRecord]:
    registry = load_experiment_registry(root)
    return sorted(registry.values(), key=lambda r: (min(r.legacy_phases) if r.legacy_phases else 999, r.experiment_id))


def lookup_experiment(identifier: str, root: Path = ROOT) -> ExperimentRecord:
    """Resolve an experiment by functional ID (e.g. ``workspace/social_interaction``) or legacy phase (e.g. ``phase17``, ``17``)."""
    registry = load_experiment_registry(root)
    clean = str(identifier).strip().replace("\\", "/")
    if clean in registry:
        return registry[clean]
    # Support legacy phase lookup like "phase17", "phase1", or "17"
    norm = clean.lower().removeprefix("phase").strip()
    if norm.isdigit():
        num = int(norm)
        matches = [rec for rec in registry.values() if num in rec.legacy_phases]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            ids = ", ".join(m.experiment_id for m in matches)
            raise ValueError(f"Legacy phase {num} maps to multiple experiments: {ids}")
    raise KeyError(f"Unknown experiment or legacy phase: {identifier!r}")


def resolve_experiment_run(run_id: str, *, root: Path = ROOT, experiment_id: str | None = None) -> Path:
    """Resolve a local run directory read-only, supporting legacy phaseN/runs/ locations."""
    legacy_phase = None
    if experiment_id is not None:
        rec = lookup_experiment(experiment_id, root=root)
        if rec.legacy_phases:
            legacy_phase = f"phase{rec.legacy_phases[-1]}"
    return resolve_legacy_run(root, run_id, legacy_phase=legacy_phase)
