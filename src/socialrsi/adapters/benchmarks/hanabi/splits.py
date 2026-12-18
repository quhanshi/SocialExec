"""Disjoint deterministic deck-seed splits for Hanabi Cross-Play."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import random
from typing import Any

from socialrsi.experiments.resources import ROOT

DEFAULT_SPLITS_PATH = ROOT / "resources" / "benchmarks" / "hanabi" / "splits_v1.json"


@dataclass(frozen=True)
class HanabiDeckSpec:
    deck_id: str
    deck_seed: int
    split: str

    def opening_sha256(self) -> str:
        payload = json.dumps({"deck_id": self.deck_id, "deck_seed": self.deck_seed}, sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_frozen_splits(out_path: Path = DEFAULT_SPLITS_PATH, *, split_seed: int = 1701) -> dict[str, Any]:
    rng = random.Random(split_seed)
    pool = rng.sample(range(70000, 90000), 31)
    # smoke=1, offline_dev=4, screen=6, holdout=20
    entries: list[dict[str, Any]] = []
    for idx, s in enumerate(pool):
        if idx == 0:
            sp = "smoke"
        elif idx < 5:
            sp = "offline_dev"
        elif idx < 11:
            sp = "screen"
        else:
            sp = "holdout"
        entries.append({
            "deck_id": f"hanabi_d{idx:02d}",
            "deck_seed": int(s),
            "split": sp,
        })
    payload = {
        "split_seed": split_seed,
        "counts": {
            "total": len(entries),
            "smoke": 1,
            "offline_dev": 4,
            "screen": 6,
            "holdout": 20,
        },
        "decks": entries,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def load_hanabi_decks(split: str | None = None, *, splits_path: Path = DEFAULT_SPLITS_PATH) -> tuple[HanabiDeckSpec, ...]:
    if not splits_path.is_file():
        data = build_frozen_splits(splits_path)
    else:
        data = json.loads(splits_path.read_text(encoding="utf-8"))
    out = []
    for row in data["decks"]:
        if split is not None and row["split"] != split:
            continue
        out.append(HanabiDeckSpec(deck_id=row["deck_id"], deck_seed=int(row["deck_seed"]), split=row["split"]))
    return tuple(out)
