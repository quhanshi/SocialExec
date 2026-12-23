"""Prioritize the registered text matches and independently re-score exported native moves."""
from __future__ import annotations

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import json

from .design import HERE, canonical, read
from .local import game_record, lock
from .world import records, replay


def prepare(workers):
    seal = lock()
    tasks = [(row, "p66", seal["images"]["guest"], canonical(seal)) for row in records()
             if row["task"]["benchmark"] in ("rhs", "hanabi") and (row["wave"] or row["panel"] == "archive")]
    tasks.sort(key=lambda x: (x[0]["wave"] != "core", x[0]["wave"] is None))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for i, _ in enumerate(pool.map(game_record, tasks), 1):
            if i % 10 == 0 or i == len(tasks):
                print("Registered pairs", i, "/", len(tasks), flush=True)


def verify(exports, workers):
    conditions = {r["task"]["pair_key"]: r["task"] for r in records()}

    def check(row):
        task = conditions[row["pair"]]
        fresh = replay(task, row["arm"], row["moves"], row["score"], row["end"])
        assert all(row[k] == v for k, v in fresh.items())
        return len(fresh["moves"])

    with ThreadPoolExecutor(max_workers=workers) as pool:
        counts = list(pool.map(check, exports))
    print(len(counts), "outcomes,", sum(counts), "moves independently verified", flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, choices=range(1, 7), default=3)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    if args.prepare:
        prepare(args.workers)
        return
    episodes = [json.loads(s) for s in (HERE / "episodes.jsonl").read_text(encoding="utf-8").splitlines()]
    if not args.all:
        matched = {t["pair"] for t in episodes if t["arm"] in ("text", "archive")}
        episodes = [t for t in episodes if t["pair"] in matched and t["arm"] in ("p66", "text", "archive")]
        assert len(episodes) == len(matched) * 2
    verify(episodes, args.workers)


if __name__ == "__main__":
    main()
