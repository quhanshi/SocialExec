"""The same development and screen conditions for each P65 workspace."""
from __future__ import annotations

import csv
from types import SimpleNamespace

from socialrsi.experiments import ct, rhs, hanabi
from .design import GAMES, HERE, save_snapshot, read

SPLITS = ("offline_dev", "screen")
SIZES = {"offline_dev":{"ct":8, "rhs":8, "hanabi":4}, "screen":{"ct":12, "rhs":12, "hanabi":4}}


def prior():
    with (HERE.parent/"p63/v01/pairs.csv").open(encoding="utf-8-sig") as file:
        return {r["pair"]:r for r in csv.DictReader(file) if r["batch"]!="added_rhs"}


def schedule():
    prev = prior()
    rows = {}
    for split in SPLITS:
        rows[split] = {}
        for game, module in zip(GAMES, (rhs, ct, hanabi), strict=True):
            args = SimpleNamespace(arms=["SocialExec"], split=split, repeats=[0], partner_pool="screen")
            tasks = [e.manifest_entry() for e in module.plan(args) if game=="rhs" or e.pair_key in prev]
            assert len(tasks) == SIZES[split][game] == len({t["pair_key"] for t in tasks})
            for t in tasks:
                assert t["split"] == split and t["benchmark"] == game
                ref = prev.get(t["pair_key"])
                if ref:
                    assert ref["opening"] == t["opening_sha256"] and ref["split"] == split
            rows[split][game] = tasks
    for game in GAMES:
        for field in ("item_id", "opening_sha256", "env_seed"):
            a,b = ({t[field] for t in rows[split][game]} for split in SPLITS)
            assert a.isdisjoint(b)
    return rows


def tasks():
    selected = schedule()
    if read(HERE/"conditions.json") != selected:
        raise RuntimeError("Condition manifest changed")
    return selected


def main():
    destination = HERE/"conditions.json"
    rows = schedule()
    if destination.is_file() and read(destination) != rows:
        raise ValueError("Refuse to replace initial conditions")
    save_snapshot(destination, rows)
    for split, games in rows.items():
        print(split, {g:len(ts) for g, ts in games.items()})


if __name__ == "__main__":
    main()
