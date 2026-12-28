"""Versioned resource resolver for active experiments with dedicated legacy fallback mapping.

Active experiments resolve SKILL texts, role configs, and Docker build contexts
by logical resource ID and content fingerprint rather than hardcoding ``phaseN/``
paths. Dedicated legacy fallback paths remain supported for historical fixtures.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any

from socialrsi.archive import repo_path

ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class ResourceSpec:
    resource_id: str
    canonical_rel: str
    legacy_rel: str | None = None
    expected_sha256: str | None = None


RESOURCE_SPECS: dict[str, ResourceSpec] = {
    "universal_skill_v1": ResourceSpec(
        resource_id="universal_skill_v1",
        canonical_rel="resources/skills/universal_v1.md",
        legacy_rel="phase10/SKILL_UNIVERSAL.md",
        expected_sha256="abfc00b09cf4036e0c5018e63a7a89dd8a0bb2d32f6dd5eed06262276df2ca2c",
    ),
    "ci_roles_v2": ResourceSpec(
        resource_id="ci_roles_v2",
        canonical_rel="resources/roles/ci_default_v2.json",
    ),
    "ci_roles_v1": ResourceSpec(
        resource_id="ci_roles_v1",
        canonical_rel="resources/roles/ci_default_v1.json",
        legacy_rel="phase14/data/phase14_manifest.json",
    ),
    "ci_sandbox_dockerfile_v1": ResourceSpec(
        resource_id="ci_sandbox_dockerfile_v1",
        canonical_rel="resources/docker/ci_sandbox_v1/Dockerfile",
        legacy_rel="phase17/docker/Dockerfile",
    ),
}

_LEGACY_DEFAULT_RUNS_ROOT = {
    "workspace/social_interaction": "phase17/runs",
}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def resolve_resource_path(resource_id: str, *, root: Path = ROOT, verify_hash: bool = False) -> Path:
    """Resolve a versioned resource path, preferring ``resources/`` over legacy ``phaseN/``."""
    if resource_id not in RESOURCE_SPECS:
        raise KeyError(f"Unknown resource_id: {resource_id!r}")
    spec = RESOURCE_SPECS[resource_id]
    root_path = Path(root)
    canonical = root_path / spec.canonical_rel
    legacy = repo_path(root_path, spec.legacy_rel) if spec.legacy_rel else None
    if canonical.is_file():
        chosen = canonical
    elif legacy and legacy.is_file():
        chosen = legacy
    else:
        raise FileNotFoundError(
            f"Resource {resource_id!r} not found at {canonical}" + (f" or legacy fallback {legacy}" if legacy else "")
        )
    if verify_hash and spec.expected_sha256 is not None:
        actual = sha256_file(chosen)
        if actual != spec.expected_sha256:
            raise ValueError(
                f"Resource {resource_id!r} fingerprint mismatch at {chosen}: expected {spec.expected_sha256}, got {actual}"
            )
    return chosen


def load_universal_skill(root: Path = ROOT, *, resource_id: str = "universal_skill_v1") -> tuple[str, Path, str]:
    path = resolve_resource_path(resource_id, root=root)
    text = path.read_text(encoding="utf-8-sig").strip()
    return text, path, sha256_file(path)


def load_role_config(root: Path = ROOT, *, resource_id: str = "ci_roles_v2") -> tuple[dict[str, Any], Path, str]:
    path = resolve_resource_path(resource_id, root=root)
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    roles = {
        "partner_config": raw["partner_config"],
        "judge_config": raw["judge_config"],
    }
    return roles, path, sha256_file(path)


def resolve_docker_context(root: Path = ROOT, *, resource_id: str = "ci_sandbox_dockerfile_v1") -> Path:
    return resolve_resource_path(resource_id, root=root).parent


def resolve_default_runs_root(root: Path = ROOT, *, experiment_id: str = "workspace/social_interaction") -> Path:
    rel = _LEGACY_DEFAULT_RUNS_ROOT.get(experiment_id, f"runs/{experiment_id.replace('/', '_')}")
    return repo_path(root, rel).resolve()
