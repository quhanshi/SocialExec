"""Deterministic stratified 2-agent Standard splits for EnactToM."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import random
from typing import Any

from socialrsi.adapters.benchmarks.enact.catalog import EnactTaskRecord, load_standard_catalog
from socialrsi.experiments.resources import ROOT

DEFAULT_SPLITS_PATH = ROOT / "resources" / "benchmarks" / "enact" / "splits_v1.json"


@dataclass(frozen=True)
class EnactSplitEntry:
    task_id: str
    category: str
    scene_id: str
    evaluated_seat: str
    tom_level: int | None
    split: str
    opening_sha256: str


def build_frozen_splits(out_path: Path = DEFAULT_SPLITS_PATH, *, split_seed: int = 2605) -> dict[str, Any]:
    """Stratify 2-agent Standard tasks cleanly across smoke, offline_dev, screen, and holdout."""
    tasks = load_standard_catalog(two_agent_only=True)
    coop = sorted([t for t in tasks if t.category == "cooperative"], key=lambda t: t.task_id)
    mixed = sorted([t for t in tasks if t.category == "mixed"], key=lambda t: t.task_id)
    rng = random.Random(split_seed)
    rng.shuffle(coop)
    rng.shuffle(mixed)

    if len(coop) < 5 or len(mixed) < 5:
        raise RuntimeError(f"Insufficient 2-agent Standard tasks in EnactToM catalog: coop={len(coop)}, mixed={len(mixed)}")

    # Allocations (each strictly disjoint, balanced coop/mixed on small splits):
    # smoke=2 (1+1), offline_dev=4 (2+2), screen=4 (2+2), holdout=remaining
    selected: list[tuple[EnactTaskRecord, str]] = []
    selected.extend((t, "smoke") for t in [coop[0], mixed[0]])
    selected.extend((t, "offline_dev") for t in coop[1:3] + mixed[1:3])
    selected.extend((t, "screen") for t in coop[3:5] + mixed[3:5])
    selected.extend((t, "holdout") for t in coop[5:] + mixed[5:])

    entries = [
        {
            "task_id": t.task_id,
            "category": t.category,
            "scene_id": t.scene_id,
            "evaluated_seat": t.evaluated_seat,
            "tom_level": t.tom_level,
            "split": sp,
            "opening_sha256": t.opening_sha256(),
        }
        for t, sp in selected
    ]
    counts: dict[str, int] = {"total": len(entries)}
    for sp in ("smoke", "offline_dev", "screen", "holdout"):
        counts[sp] = sum(1 for e in entries if e["split"] == sp)

    payload = {
        "split_seed": split_seed,
        "counts": counts,
        "tasks": entries,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def load_enact_splits(split: str | None = None, *, splits_path: Path = DEFAULT_SPLITS_PATH) -> tuple[EnactSplitEntry, ...]:
    if not splits_path.is_file():
        data = build_frozen_splits(splits_path)
    else:
        data = json.loads(splits_path.read_text(encoding="utf-8"))
    return tuple(
        EnactSplitEntry(
            task_id=r["task_id"],
            category=r["category"],
            scene_id=r["scene_id"],
            evaluated_seat=r["evaluated_seat"],
            tom_level=r.get("tom_level"),
            split=r["split"],
            opening_sha256=r["opening_sha256"],
        )
        for r in data["tasks"]
        if split is None or r["split"] == split
    )


__all__ = [
    "DEFAULT_SPLITS_PATH",
    "EnactSplitEntry",
    "build_frozen_splits",
    "load_enact_splits",
]
