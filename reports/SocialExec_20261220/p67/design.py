"""Lock new environments and fixed strategies before observing a new score."""
from __future__ import annotations

from collections import Counter
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from reports.SocialExec_20261220.p66.core import (
    HERE as P66, ROOT, PRIOR, canonical, digest, frozen, read, sha256_file, table, work,
)
from socialrsi.experiments import ct, rhs, hanabi
from socialrsi.experiments.social_review import LIMITS, MODEL

HERE = Path(__file__).resolve().parent
RUN = ROOT / "runs/socialexec_p67"
GAMES = ("ct", "rhs", "hanabi")
MODULES = dict(ct=ct, rhs=rhs, hanabi=hanabi)
SEATS = {"ct": ("P0", "P1"), "rhs": ("seeker", "hider"), "hanabi": ("P0", "P1")}
OTHERS = {
    "ct": ("ToM0", "ToM1", "ToM2"),
    "rhs": ("WSLS", "ToM2", "ToM1"),
    "hanabi": ("iggi", "piers", "internal", "outer", "van_den_bergh", "rank_first_holdout"),
}
SIZES = dict(ct=20, rhs=5, hanabi=10)
NATIVE = dict(ct=39, rhs=10, hanabi=20)
STRATEGIES = {"ct": "ct-c5", "rhs": "rhs-r4", "hanabi": "hanabi-h22"}
WAVES = {
    "core": (36, "0"),
    "rhs5": (2, "0.36"),
    "ct16": (8, "0.28"),
    "partners": (2, "0.62"),
    "ct20": (8, "0.28"),
    "decks": (4, "1.15"),
}
BUDGET = "3"
RESERVE = "0.06"
ARCHIVES = {
    "ct/ct_as01234_screen_p4": 12,
    "socialexec_p62/rhs_cross": 6,
    "hanabi/hanabi_as01234_screen_p4": 24,
    "hanabi/hanabi_rules_v1_d05_p0_ac_20261220": 3,
}


def pool(game, split="holdout"):
    others = OTHERS[game]
    if game == "hanabi" and split == "screen":
        others = others[:4] + ("hle_simple", "conservative_safe")
    opts = {"partners" if game == "hanabi" else "opponents": others}
    args = SimpleNamespace(split=split, arms=["A"], model=MODEL, effort="low",
                           repeats=list(range(4)) if game == "rhs" and split == "holdout" else [0],
                           seats=SEATS[game], roles=SEATS[game], **opts)
    tasks = MODULES[game].plan(args)
    for task in tasks:
        policy = replace(task.budget_policy, **LIMITS)
        assert policy.max_tokens_per_call == 32768 and policy.max_total_tokens_per_turn is None
        assert task.arm == "text_base" and task.model == "deepseek-v4.1-flash-1214"
        yield replace(task, budget_policy=policy)


def text_batch(game, item_index, seat, other, repeat):
    if repeat != 0:
        return None
    i = item_index
    j = SEATS[game].index(seat)
    if game == "hanabi":
        expected = (0, 1, 2, 3, 4, 5, 0, 1, 2, 3)[i]
        if j != i % 2 or OTHERS[game][expected] != other:
            return None
        return "core" if i < 4 else "partners" if i < 6 else "decks"
    if OTHERS[game][(j + i) % 2] != other:
        return None
    if game == "rhs":
        return "core" if i < 4 else "rhs5"
    return "core" if i < 12 else "ct16" if i < 16 else "ct20"


def schedule():
    old = table(P66 / "pairs.csv")
    old_keys = {r["pair"] for r in old}
    excluded = {(r["game"], r["item"]) for r in old}
    outputs = []
    for game in GAMES:
        spec = list(pool(game))
        items = sorted({x.item_id for x in spec},
                       key=lambda name: digest("P67-20261222|" + game + "|" + name))
        assert len(items) == NATIVE[game]
        keep = items[:SIZES[game]]
        start = len(outputs)
        for task in spec:
            if task.item_id not in keep:
                continue
            i = keep.index(task.item_id)
            assert (game, task.item_id) not in excluded and task.pair_key not in old_keys
            assert not any(game == x["game"] and
                           (task.env_seed == int(x["seed"]) or task.opening_sha256 == x["opening"]) for x in old)
            batch = text_batch(game, i, task.evaluated_seat, task.other_roles, task.repeat)
            outputs.append((dict(task=task.manifest_entry(), index=i, panel="new", wave=batch), task))
        assert len(outputs) - start == 120
    assert len({task.pair_key for _, task in outputs}) == len(outputs) == 360
    assert len({task.env_seed for _, task in outputs if task.benchmark == "rhs"}) == 20
    assert Counter(record["wave"] for record, _ in outputs if record["wave"]) == {
        k: v[0] for k, v in WAVES.items()
    }
    return sorted(outputs, key=lambda x: (GAMES.index(x[1].benchmark), x[0]["index"], x[1].repeat,
                                         x[1].evaluated_seat, x[1].other_roles))


def create():
    data = [r for r, _ in schedule()]
    selections = {}
    for game in GAMES:
        frozen_p66 = read(P66 / "selected" / (game + ".json"))
        assert frozen_p66["lock"]["name"] == STRATEGIES[game]
        assert frozen_p66["lock"]["sha256"] == work(STRATEGIES[game]).sha256
        selections[game] = dict(p66=work(STRATEGIES[game]).sha256,
                                p65=work(PRIOR[game]).sha256, guest=frozen_p66["image"])
    sealed = dict(
        design=sha256_file(HERE / "design.py"), plan=sha256_file(HERE / "PLAN.md"),
        p66_pairs=sha256_file(P66 / "pairs.csv"), strategies=selections,
        local_rows=data, model=MODEL, effort="low", max_tokens=32768,
        budget_usd=BUDGET, reserve_usd=RESERVE,
        waves=[dict(name=k, size=n, minimum_usd=m) for k, (n, m) in WAVES.items()],
        partner_order=OTHERS, archived=ARCHIVES, reserved={g: NATIVE[g] - SIZES[g] for g in GAMES},
    )
    import json
    obj = json.loads(json.dumps(sealed))
    frozen(HERE / "design.json", obj)
    print("Locked", canonical(obj), Counter(r["wave"] for r in data))
    for g in GAMES:
        print(g, Counter(r["task"]["other_roles"] for r in data if r["wave"] == "core" and r["task"]["benchmark"] == g))


def design():
    spec = read(HERE / "design.json")
    assert spec["design"] == sha256_file(HERE / "design.py")
    assert spec["plan"] == sha256_file(HERE / "PLAN.md")
    assert spec["p66_pairs"] == sha256_file(P66 / "pairs.csv")
    return spec


if __name__ == "__main__":
    create()
