"""Disjoint stratified splits for Colored Trails boards_50.json."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import random
from typing import Any

from socialrsi.adapters.benchmarks.ct.upstream import load_boards_50, load_upstream_modules
from socialrsi.experiments.resources import ROOT

DEFAULT_SPLITS_PATH = ROOT / "resources" / "benchmarks" / "ct" / "splits_v1.json"


@dataclass(frozen=True)
class CTBoardSpec:
    board_id: str
    board_index: int
    split: str
    win_win: bool
    both_goal: bool
    board: tuple[tuple[int, ...], ...]
    chips1: tuple[int, ...]
    chips2: tuple[int, ...]
    location1: int
    location2: int
    p0_initial_utility: int
    p1_initial_utility: int

    def opening_sha256(self) -> str:
        payload = json.dumps(
            {
                "board_id": self.board_id,
                "board_index": self.board_index,
                "board": self.board,
                "chips1": self.chips1,
                "chips2": self.chips2,
                "location1": self.location1,
                "location2": self.location2,
            },
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def analyze_board_metadata(board_dict: dict[str, Any]) -> tuple[int, int, bool, bool]:
    mods = load_upstream_modules()
    Game_ct = mods["Game_ct"]
    g = Game_ct()
    g.load_setting(
        board_dict["board"],
        board_dict["chips1"],
        board_dict["chips2"],
        board_dict["location1"],
        board_dict["location2"],
    )
    u0 = int(g.utility_function[g.locations[0]][g.chip_sets[0]])
    u1 = int(g.utility_function[g.locations[1]][g.chip_sets[1]])
    win_win = False
    both_goal = False
    for offer in range(len(g.utility_function[0])):
        opp = g.flip_array[offer]
        nu0 = g.utility_function[g.locations[0]][offer]
        nu1 = g.utility_function[g.locations[1]][opp]
        if nu0 > u0 and nu1 > u1:
            win_win = True
        if nu0 >= 800 and nu1 >= 800:
            both_goal = True
    return u0, u1, win_win, both_goal


def build_frozen_splits(out_path: Path = DEFAULT_SPLITS_PATH, *, split_seed: int = 1701) -> dict[str, Any]:
    boards = load_boards_50()
    annotated: list[dict[str, Any]] = []
    for idx, b in enumerate(boards):
        u0, u1, ww, bg = analyze_board_metadata(b)
        if u0 != b["p0_initial_utility"] or u1 != b["p1_initial_utility"]:
            raise ValueError(f"Board {idx} initial utility mismatch: ({u0}, {u1}) vs ({b['p0_initial_utility']}, {b['p1_initial_utility']})")
        annotated.append({
            "board_id": f"ct_b{idx:02d}",
            "board_index": idx,
            "win_win": ww,
            "both_goal": bg,
        })

    # Stratify by (win_win, both_goal) using deterministic seed.
    rng = random.Random(split_seed)
    strata: dict[tuple[bool, bool], list[dict[str, Any]]] = {}
    for row in annotated:
        strata.setdefault((row["win_win"], row["both_goal"]), []).append(row)
    for bucket in strata.values():
        rng.shuffle(bucket)

    # Interleave strata round-robin so every prefix is balanced.
    ordered: list[dict[str, Any]] = []
    keys = sorted(strata.keys(), reverse=True)
    while any(strata[k] for k in keys):
        for k in keys:
            if strata[k]:
                ordered.append(strata[k].pop(0))

    # Disjoint partition: smoke=1, offline_dev=4, screen=6, holdout=39.
    assignments: dict[int, str] = {}
    for pos, row in enumerate(ordered):
        if pos == 0:
            sp = "smoke"
        elif pos < 5:
            sp = "offline_dev"
        elif pos < 11:
            sp = "screen"
        else:
            sp = "holdout"
        assignments[row["board_index"]] = sp

    records = [
        {**row, "split": assignments[row["board_index"]]}
        for row in annotated
    ]
    payload = {
        "split_seed": split_seed,
        "dataset_source": "boards_50.json",
        "counts": {
            "total": len(records),
            "smoke": sum(1 for r in records if r["split"] == "smoke"),
            "offline_dev": sum(1 for r in records if r["split"] == "offline_dev"),
            "screen": sum(1 for r in records if r["split"] == "screen"),
            "holdout": sum(1 for r in records if r["split"] == "holdout"),
            "win_win_total": sum(1 for r in records if r["win_win"]),
            "both_goal_total": sum(1 for r in records if r["both_goal"]),
        },
        "boards": records,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def load_ct_boards(split: str | None = None, *, splits_path: Path = DEFAULT_SPLITS_PATH) -> tuple[CTBoardSpec, ...]:
    if not splits_path.is_file():
        data = build_frozen_splits(splits_path)
    else:
        data = json.loads(splits_path.read_text(encoding="utf-8"))
    raw_boards = load_boards_50()
    meta_by_idx = {r["board_index"]: r for r in data["boards"]}
    specs: list[CTBoardSpec] = []
    for idx, b in enumerate(raw_boards):
        m = meta_by_idx[idx]
        if split is not None and m["split"] != split:
            continue
        specs.append(
            CTBoardSpec(
                board_id=m["board_id"],
                board_index=idx,
                split=m["split"],
                win_win=bool(m["win_win"]),
                both_goal=bool(m["both_goal"]),
                board=tuple(tuple(int(v) for v in row) for row in b["board"]),
                chips1=tuple(int(v) for v in b["chips1"]),
                chips2=tuple(int(v) for v in b["chips2"]),
                location1=int(b["location1"]),
                location2=int(b["location2"]),
                p0_initial_utility=int(b["p0_initial_utility"]),
                p1_initial_utility=int(b["p1_initial_utility"]),
            )
        )
    return tuple(specs)
