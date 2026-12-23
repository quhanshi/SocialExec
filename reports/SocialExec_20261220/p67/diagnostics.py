"""Secondary descriptive checks. The preregistered decision statistic is in paired.py."""
from __future__ import annotations

from collections import defaultdict
from statistics import fmean

from reports.SocialExec_20261220.p66.core import save_table
from .analysis import exported, feature
from .design import HERE, canonical


def summarize_play(entries, cases):
    lookup = {c["task"]["pair_key"]: c for c in cases}
    observed = {e["pair"] for e in entries if e["arm"] == "text"}
    by_partner = defaultdict(list)
    for episode in entries:
        k = episode["pair"]
        case = lookup[k]
        t, wave = case["task"], case["wave"]
        g = t["benchmark"]
        if g not in ("hanabi", "rhs"):
            continue
        panels = []
        if case["panel"] == "archive":
            panels.append("archive")
        elif episode["arm"] != "text":
            panels.append("grid")
        if k in observed:
            panels.append("all_paid")
            if wave == "core":
                panels.append("core")
        for panel in panels:
            by_partner[g, panel, t["other_roles"], episode["arm"]].append(episode)
    trajectories, hanabi = [], []
    for (game, panel, peer, arm), group in sorted(by_partner.items()):
        base = dict(panel=panel, other=peer, arm=arm, n=len(group),
                    distinct_moves=len({canonical(e["moves"]) for e in group}),
                    mean=fmean(e["score"] for e in group))
        if game == "rhs":
            for i in range(0, 50, 10):
                payoffs = [sum(m["payoff"] for m in e["info"][i:i+10]) for e in group]
                assert all(len(e["info"]) == 50 for e in group)
                trajectories.append(dict(**base, first=i+1, last=i+10, total_payoff=sum(payoffs),
                                         mean_payoff=fmean(payoffs),
                                         round_wins=sum((10+y)//2 for y in payoffs), rounds=len(payoffs)*10))
        else:
            measures = [feature(game, e) for e in group]
            for field in ("steps", "hints", "discards", "critical", "plays", "misfires", "exhausted",
                          "own_plays_scored", "partner_plays_scored"):
                base[field] = sum(r[field] for r in measures) if all(r[field] is not None for r in measures) else None
            hanabi.append(base)
    return trajectories, hanabi


def main():
    rhs, teams = summarize_play(*exported())
    save_table(HERE / "rhs_blocks.csv", rhs)
    save_table(HERE / "hanabi_teams.csv", teams)


if __name__ == "__main__":
    main()
