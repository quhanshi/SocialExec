"""Offline CRAFT control using only the shortlist already shown to the Builder."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import random
from statistics import mean

from socialrsi.adapters.benchmarks.craft import CraftAdapter, load_craft_structures
from socialrsi.adapters.benchmarks.craft.splits import CraftStructureSpec


def run_control(spec: CraftStructureSpec, policy: str, seed: int = 0) -> dict:
    rng = random.Random(seed)
    select = {"first": lambda xs: xs[0], "last": lambda xs: xs[-1], "random": rng.choice}[policy]
    adapter = CraftAdapter()
    state = adapter.initialize(spec, seed=spec.structure_index * 100)
    state.mute_directors = True
    empty = 0
    while not adapter.is_terminal(state):
        actor = adapter.current_actor(state)
        if actor == "Builder":
            view = adapter.seat_view(state, actor).extra_visible
            assert not view["current_round_discussion"]
            candidates = view["oracle_moves"]
            if candidates:
                raw = json.dumps(select(candidates))
            else:
                empty += 1
                raw = "CLARIFY:No candidate available."
        else:
            raw = "<message>Withheld.</message>"
        action, err, _ = adapter.parse_action(state, actor, raw)
        if action is None:
            raise ValueError(err)
        adapter.execute_action(state, action)

    # Inspect target data only after playing. No decision has access to these flags.
    assert not any(turn["delivered_messages"] for turn in state.turn_records)
    invisible = state.game_state.invisible_cells
    blocked = sum(a in invisible or b in invisible for spans in spec.spans.values() for a, b in spans)
    score = adapter.score(state)
    return {
        "item": spec.structure_id, "policy": policy, "seed": seed, "score": score["primary_score"],
        "rounds": len(state.turn_records), "empty": empty, "failed": state.failed_moves,
        "correct": score["auxiliary_metrics"]["blocks_placed_correctly"],
        "target": score["auxiliary_metrics"]["blocks_total_target"],
        "target_spans_in_invisible_cells": blocked,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("smoke", "offline_dev", "screen", "holdout"), default="screen")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = []
    for spec in load_craft_structures(split=args.split):
        for policy in ("first", "last", "random"):
            trials = [run_control(spec, policy, i) for i in range(10 if policy == "random" else 1)]
            rows.extend(trials)
            print(spec.structure_id, policy, len(trials), "mean score", round(mean(t["score"] for t in trials), 4),
                  "mean empty rounds", mean(t["empty"] for t in trials),
                  "blocked target spans", trials[0]["target_spans_in_invisible_cells"])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
