"""Pinned Collaborative Intelligence (CI) checkout verification and scenario loader."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from typing import Any

import yaml

from socialrsi.adapters.benchmarks.ci.catalog import PIN

ROOT = Path(__file__).resolve().parents[5]


def ci_root(root: Path = ROOT) -> Path:
    return Path(root) / "external" / "collaborative-intelligence"


def ensure_ci_on_path(root: Path = ROOT) -> Path:
    path = ci_root(root)
    ci_src = path / "src"
    if str(ci_src) not in sys.path:
        sys.path.insert(0, str(ci_src))
    return path


def verify_checkout(root: Path = ROOT, *, pin: str = PIN) -> Path:
    path = ci_root(root)
    try:
        head = subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip()
        if head != pin:
            raise ValueError(f"CI checkout must be pinned to {pin}, found {head}")
        if subprocess.check_output(
            ["git", "-C", str(path), "status", "--porcelain", "--untracked-files=no"], text=True
        ).strip():
            raise ValueError("CI checkout has tracked modifications")
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("Restore the pinned official CI git checkout") from exc
    return path


def source_dir(root: Path, path: str) -> Path:
    base = (ci_root(root) / "benchmark" / "scenarios").resolve()
    dest = (ci_root(root) / path).resolve()
    if not dest.is_relative_to(base) or not (dest / "episode.yaml").is_file():
        raise FileNotFoundError(f"Missing or invalid official scenario: {path}")
    return dest


def load_source(root: Path, path: str) -> tuple[dict[str, Any], dict[str, Any]]:
    folder = source_dir(root, path)
    ep = yaml.safe_load((folder / "episode.yaml").read_text(encoding="utf-8-sig"))
    if ep.get("environment") not in ("sandbox", "chat"):
        raise ValueError(f"Unsupported CI environment: {path}")
    rec = (folder / ep.get("record", "record.json")).resolve()
    if not rec.is_relative_to(folder):
        raise ValueError("Record escapes scenario folder")
    return ep, json.loads(rec.read_text(encoding="utf-8-sig"))


def load_utf8_episode(episode_path: str | Path) -> tuple[dict[str, Any], dict[str, Any], Path]:
    path = Path(episode_path)
    path = path / "episode.yaml" if path.is_dir() else path
    episode = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    record = json.loads((path.parent / episode.get("record", "record.json")).read_text(encoding="utf-8-sig"))
    return episode, record, path.parent


def load_ci(root: Path = ROOT):
    path = verify_checkout(root)
    sys.path.insert(0, str(path / "src"))
    from collab_intel.harness import episode, judges, llm, sandbox

    if not Path(episode.__file__).resolve().is_relative_to(path.resolve()):
        raise RuntimeError("Imported CI is not the pinned checkout")
    return episode, llm, sandbox, judges
