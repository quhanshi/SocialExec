"""Disjoint deterministic seed splits for Repeated Hide & Seek."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import random
from typing import Any

from socialrsi.experiments.resources import ROOT

DEFAULT_SPLITS_PATH = ROOT / "resources" / "benchmarks" / "rhs" / "splits_v1.json"


@dataclass(frozen=True)
class RHSSeedSpec:
    seed_id: str
    env_seed: int
    split: str

    def opening_sha256(self) -> str:
        payload = json.dumps({"seed_id": self.seed_id, "env_seed": self.env_seed}, sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_frozen_splits(out_path: Path = DEFAULT_SPLITS_PATH, *, split_seed: int = 1701) -> dict[str, Any]:
    rng = random.Random(split_seed)
    pool = rng.sample(range(50000, 60000), 16)
    entries: list[dict[str, Any]] = []
    # smoke=1, offline_dev=2, screen=3, holdout=10
    for idx, s in enumerate(pool):
        if idx == 0:
            sp = "smoke"
        elif idx < 3:
            sp = "offline_dev"
        elif idx < 6:
            sp = "screen"
        else:
            sp = "holdout"
        entries.append({"seed_id": f"rhs_s{idx:02d}", "env_seed": int(s), "split": sp})
    payload = {
        "split_seed": split_seed,
        "counts": {"total": len(entries), "smoke": 1, "offline_dev": 2, "screen": 3, "holdout": 10},
        "seeds": entries,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def load_rhs_seeds(split: str | None = None, *, splits_path: Path = DEFAULT_SPLITS_PATH) -> tuple[RHSSeedSpec, ...]:
    if not splits_path.is_file():
        data = build_frozen_splits(splits_path)
    else:
        data = json.loads(splits_path.read_text(encoding="utf-8"))
    return tuple(
        RHSSeedSpec(seed_id=r["seed_id"], env_seed=int(r["env_seed"]), split=r["split"])
        for r in data["seeds"]
        if split is None or r["split"] == split
    )
