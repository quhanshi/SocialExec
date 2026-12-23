"""Offline full-game diagnostic on additional synthetic seeds, outside benchmark splits.

Rules access only role, private random bits and previously observed binary actions.
All arms in each pair share exogenous seeds. Policy choices can change later opponent
actions. Conditional win probabilities are recorded by the scorer after acting.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from statistics import fmean

from socialrsi.adapters.benchmarks.rhs.tomsup_bridge import TomSupSession

METHODS = ("coin", "always_0", "alternate", "copy_opp", "switch_opp", "best_lag", "tested_lag",
           "conditional", "gated", "recency")
ROLES = ("seeker", "hider")
OPPONENTS = ("WSLS", "ToM2", "ToM1")


def lag_test(own, other, window=0):
    """Forecast using a past bit or its complement. Compare on past targets only."""
    options = []
    for seq in (own, other):
        for lag in (1, 2, 3):
            if len(seq) <= lag:
                continue
            first = max(lag, len(seq) - window) if window else lag
            hits = sum(seq[t - lag] == other[t] for t in range(first, len(seq)))
            n = len(seq) - first
            prediction = seq[-lag] ^ int(2 * hits < n)
            options.append(((max(hits, n - hits) + 1) / (n + 2), n, prediction))
    return max(options, key=lambda x: (x[0], x[1]), default=(.5, 0, 0))


def conditional_forecast(own, other):
    # Empirical next-symbol counts following the last public action pair.
    targets = [other[t] for t in range(1, len(own))
               if (own[t - 1], other[t - 1]) == (own[-1], other[-1])]
    return (sum(targets) + 1) / (len(targets) + 2), len(targets)


def decide(method, role, own, other, coin):
    if method == "always_0":
        return 0
    if not own or method == "coin":
        return coin
    if method == "alternate":
        return 1 - own[-1]
    if method == "copy_opp":
        return other[-1]
    if method == "switch_opp":
        return 1 - other[-1]
    flip = int(role == "hider")
    if method in ("best_lag", "tested_lag", "recency"):
        hit, n, pred = lag_test(own, other, 8 if method == "recency" else 0)
        if n == 0 or (method == "tested_lag" and (n < 4 or hit < .75)):
            return coin
        return pred ^ flip
    q, n = conditional_forecast(own, other)
    if q == .5 or (method == "gated" and (n < 3 or abs(q - .5) < .2)):
        return coin
    return int(q > .5) ^ flip


def roll(session, seed, role, opponent, policy):
    own, other, q_win, wins = [], [], [], []
    coins = random.Random(9917 + seed * 37 + int(role == "hider"))
    session.reset(opponent_name=opponent, opp_agent_index=int(role == "seeker"), seed=seed)
    for _ in range(50):
        choice = decide(policy, role, own, other, coins.randrange(2))
        result = session.step_round(choice)
        theirs = result["opp_choice"]
        win = int((choice == theirs) == (role == "seeker"))
        if 2 * win - 1 != result["eval_payoff"]:
            raise ValueError("Score mismatch")
        own.append(choice)
        other.append(theirs)
        wins.append(win)
        p = result["q_truth"]
        q_win.append(p if choice == int(role == "seeker") else 1 - p)
    return dict(seed=seed, seat=role, opponent=opponent, rule=policy, score=2 * sum(wins) - 50,
                wins=sum(wins), win_rate=fmean(wins), p_win=fmean(q_win), late_p_win=fmean(q_win[25:]),
                early_p_win=fmean(q_win[:25]), switch_rate=sum(a != b for a,b in zip(own,own[1:])) / 49)


def batch(jobs):
    rows = []
    with closing(TomSupSession()) as session:
        session.start()
        for seed, role, opponent in jobs:
            for policy in METHODS:
                rows.append(roll(session, seed, role, opponent, policy))
    return rows


def write(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def summarize(rows):
    by = defaultdict(list)
    for row in rows:
        by[row["opponent"], row["rule"]].append(row)
    summaries = []
    for (opp, rule), group in sorted(by.items()):
        control = {(r["seat"], r["seed"]): r for r in by[opp, "coin"]}
        if set(control) != {(r["seat"], r["seed"]) for r in group}:
            raise ValueError("Incomplete pairs")
        deltas = defaultdict(list)
        for g in group:
            a = control[g["seat"], g["seed"]]
            deltas[g["seed"]].append(g["score"] - a["score"])
        rng = random.Random(1701)
        diffs = list(map(fmean, deltas.values()))
        boot = sorted(fmean(rng.choices(diffs, k=len(diffs))) for _ in range(2000))
        summaries.append(dict(opponent=opp, rule=rule, seeds=len(diffs), games=len(group),
                              **{k: round(fmean(x[k] for x in group), 5)
                                 for k in ("score", "win_rate", "p_win", "early_p_win", "late_p_win", "switch_rate")},
                              score_delta=round(fmean(diffs), 4), lower=round(boot[50], 4), upper=round(boot[1949], 4)))
    return summaries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seeds", type=int, default=64)
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    seedlist = list(range(831277, 831277 + args.seeds))
    split = json.loads(Path("resources/benchmarks/rhs/splits_v1.json").read_bytes())
    assert not set(seedlist).intersection(s["env_seed"] for s in split["seeds"])
    jobs = [(s, seat, opp) for s in seedlist for seat in ROLES for opp in OPPONENTS]
    args.out.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        parts = pool.map(batch, [jobs[i::args.workers] for i in range(args.workers)])
        rows = [r for part in parts for r in part]
    rows.sort(key=lambda r: (r["seed"], r["seat"], r["opponent"], r["rule"]))
    write(args.out / "rhs_rules.csv", rows)
    write(args.out / "rhs_rules_summary.csv", summarize(rows))
    print(len(rows), "complete offline games")


if __name__ == "__main__":
    main()
