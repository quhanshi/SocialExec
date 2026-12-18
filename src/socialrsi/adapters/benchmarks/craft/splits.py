"""Disjoint stratified splits for CRAFT structures_dataset_20.json (7 simple, 8 medium, 5 complex)."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import random
from typing import Any

from socialrsi.adapters.benchmarks.craft.upstream import load_structures_20
from socialrsi.experiments.resources import ROOT

DEFAULT_SPLITS_PATH = ROOT / "resources" / "benchmarks" / "craft" / "splits_v1.json"


@dataclass(frozen=True)
class CraftStructureSpec:
    structure_id: str
    structure_index: int
    complexity: str
    split: str
    structure: dict[str, list[str]]
    spans: dict[int, list[tuple[str, str]]]
    director_views: dict[str, Any]
    metadata: dict[str, Any]

    def opening_sha256(self) -> str:
        payload = json.dumps(
            {
                "structure_id": self.structure_id,
                "structure_index": self.structure_index,
                "complexity": self.complexity,
                "structure": self.structure,
                "spans": {str(k): v for k, v in self.spans.items()},
            },
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_frozen_splits(out_path: Path = DEFAULT_SPLITS_PATH, *, split_seed: int = 1701) -> dict[str, Any]:
    items = load_structures_20()
    by_comp: dict[str, list[int]] = {"simple": [], "medium": [], "complex": []}
    for idx, item in enumerate(items):
        comp = str(item["complexity"])
        if comp not in by_comp:
            raise ValueError(f"Unexpected complexity {comp!r}")
        by_comp[comp].append(idx)

    if (len(by_comp["simple"]), len(by_comp["medium"]), len(by_comp["complex"])) != (7, 8, 5):
        raise ValueError(f"Unexpected dataset complexity distribution: { {k: len(v) for k, v in by_comp.items()} }")

    rng = random.Random(split_seed)
    for bucket in by_comp.values():
        rng.shuffle(bucket)

    assignments: dict[int, str] = {}
    # smoke: 1 (medium[0])
    assignments[by_comp["medium"][0]] = "smoke"
    # offline_dev: 1 of each (simple[0], medium[1], complex[0])
    assignments[by_comp["simple"][0]] = "offline_dev"
    assignments[by_comp["medium"][1]] = "offline_dev"
    assignments[by_comp["complex"][0]] = "offline_dev"
    # screen: 1 of each (simple[1], medium[2], complex[1]) -> 3 structures x 3 seats = 9 paired units
    assignments[by_comp["simple"][1]] = "screen"
    assignments[by_comp["medium"][2]] = "screen"
    assignments[by_comp["complex"][1]] = "screen"
    # holdout: remaining 13
    for idx in range(len(items)):
        assignments.setdefault(idx, "holdout")

    records = [
        {
            "structure_id": items[idx]["id"],
            "structure_index": idx,
            "complexity": items[idx]["complexity"],
            "split": assignments[idx],
        }
        for idx in range(len(items))
    ]
    payload = {
        "split_seed": split_seed,
        "dataset_source": "structures_dataset_20.json",
        "counts": {
            "total": len(records),
            "complexity": {"simple": 7, "medium": 8, "complex": 5},
            "smoke": sum(1 for r in records if r["split"] == "smoke"),
            "offline_dev": sum(1 for r in records if r["split"] == "offline_dev"),
            "screen": sum(1 for r in records if r["split"] == "screen"),
            "holdout": sum(1 for r in records if r["split"] == "holdout"),
        },
        "structures": records,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def load_craft_structures(split: str | None = None, *, splits_path: Path = DEFAULT_SPLITS_PATH) -> tuple[CraftStructureSpec, ...]:
    if not splits_path.is_file():
        data = build_frozen_splits(splits_path)
    else:
        data = json.loads(splits_path.read_text(encoding="utf-8"))
    items = load_structures_20()
    meta_by_idx = {r["structure_index"]: r for r in data["structures"]}
    specs: list[CraftStructureSpec] = []
    for idx, item in enumerate(items):
        m = meta_by_idx[idx]
        if split is not None and m["split"] != split:
            continue
        spans = {int(k): [(str(a), str(b)) for a, b in v] for k, v in (item.get("spans") or {}).items()}
        specs.append(
            CraftStructureSpec(
                structure_id=item["id"],
                structure_index=idx,
                complexity=item["complexity"],
                split=m["split"],
                structure={str(k): list(v) for k, v in item["structure"].items()},
                spans=spans,
                director_views=item["director_views"],
                metadata=dict(item.get("metadata") or {}),
            )
        )
    return tuple(specs)
