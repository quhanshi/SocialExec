"""Tests that use only local source files and preregistered manifests."""
from collections import Counter
from itertools import product
from statistics import fmean

import pytest

from reports.SocialExec_20261220.p67.ct_breakdown import route
from reports.SocialExec_20261220.p67.design import (
    GAMES, HERE, NATIVE, P66, PRIOR, SIZES, STRATEGIES, WAVES, canonical,
    design, pool, read, schedule, table, work,
)
from reports.SocialExec_20261220.p67.paired import flip_test, summarize
from reports.SocialExec_20261220.p67.text import checked_prompt, MODEL


def test_no_holdout_leakage_and_equal_conditions():
    registered = design()
    fresh = registered["local_rows"]
    assert [r for r, _ in schedule()] == fresh
    assert len({x["task"]["pair_key"] for x in fresh}) == len(fresh) == 360
    assert Counter(r["wave"] for r in fresh if r["wave"]) == {k: n for k, (n, _) in WAVES.items()}
    assert {g: NATIVE[g] - SIZES[g] for g in GAMES} == registered["reserved"]
    protected = read(HERE / "holdout.json")
    assert sum(v[0] for v in WAVES.values()) == 60 and WAVES["core"][0] == 36
    for game in GAMES:
        earlier = [r for r in table(P66 / "pairs.csv") if r["game"] == game]
        sample = [r["task"] for r in fresh if r["task"]["benchmark"] == game]
        assert all(t["split"] == "holdout" for t in sample)
        assert len(sample) == 120
        assert len({t["item_id"] for t in sample}) == SIZES[game]
        block = protected[game]
        assert block["exclude_from_formal_evaluation"] == sorted({t["item_id"] for t in sample})
        remaining = {t.item_id for t in pool(game)} - set(block["exclude_from_formal_evaluation"])
        assert block["remaining_count"] == len(remaining) == registered["reserved"][game]
        assert block["remaining_items_sha256"] == canonical(sorted(remaining))
        assert not any(block["overlaps_with_known"].values())
        assert block["prior_nonfixtures"] + block["fixture_count"] == (
            read(HERE / "exposure.json")["results"][game]["previous_conditions"])
        for left, right in (("item_id", "item"), ("opening_sha256", "opening"), ("env_seed", "seed")):
            assert {str(t[left]) for t in sample}.isdisjoint(x[right] for x in earlier)
        cells = Counter((t["item_id"], t["repeat"]) for t in sample)
        assert set(cells.values()) == ({12} if game == "hanabi" else {6})
        core = [r["task"] for r in fresh if r["wave"] == "core" and r["task"]["benchmark"] == game]
        assert len(set(Counter(t["other_roles"] for t in core).values())) == 1
        assert len(set(Counter(t["evaluated_seat"] for t in core).values())) == 1
        assert registered["strategies"][game]["p66"] == work(STRATEGIES[game]).sha256
        assert registered["strategies"][game]["p65"] == work(PRIOR[game]).sha256


def test_historical_is_separate():
    exposure = read(HERE / "exposure.json")
    assert sum(row["previous_conditions"] for row in exposure["results"].values()) == exposure["total_conditions"]
    for game in GAMES:
        found = exposure["results"][game]
        assert found["new_conditions"] == 120
        assert found["overlaps"] == dict(item_id=0, env_seed=0, opening_sha256=0, pair_key=0)
    saved = read(HERE / "archive.json")
    old = {x["pair"] for x in table(P66 / "pairs.csv")}
    new = {r["task"]["pair_key"] for r in design()["local_rows"]}
    matches = {r["pair"] for r in saved["episodes"]}
    assert len(matches) == len(saved["episodes"]) == len(saved["conditions"]) == 45
    assert matches == {r["task"]["pair_key"] for r in saved["conditions"]}
    assert matches.isdisjoint(old | new)
    for ep in saved["episodes"]:
        assert ep["arm"] == "archive" and ep["moves_sha256"] == canonical(ep["moves"])


def test_no_extra_data_in_text_requests():
    task = next(pool("ct"))
    def validate(text="visible", *, tools=None, tokens=32768):
        return checked_prompt(task, MODEL, "rules", [dict(role="user", content=text)], tools,
                              dict(reasoning_effort="low", max_tokens=tokens))
    assert len(validate()) == 64
    for forbidden in ("q_truth", "b_truth", "deck_seed", "env_seed", "true_hands", "opponent_goal",
                      "pair_key", "strategy.py", "auto.py", task.item_id, task.other_roles, "X" * 32768):
        with pytest.raises(RuntimeError):
            validate(forbidden)
    with pytest.raises(RuntimeError):
        validate(tools=["bash"])
    with pytest.raises(RuntimeError):
        validate(tokens=3072)


def test_cluster_resampling_and_exact_flip():
    rows = [dict(game="rhs", item=k, p66=d, reference=0, delta=d, p66_steps=50, ref_steps=50)
            for k, d in (("a", 20), ("a", 20), ("b", -3), ("b", -1), ("c", 0), ("c", 0))]
    report, items = summarize(rows)
    assert report["clusters"] == 3 and report["n"] == 6
    assert [r["omitted"] for r in items] == [-1, 10, 9]
    assert report["delta"] == 6 and report["median"] == 0 and report["ties"] == 2
    assert summarize(list(reversed(rows)))[0] == report
    assert report["low"] == -2 and report["high"] == 20
    for s in ([0, 0, 0], [1, 1], [10, -1, 5, -7], [3, -5, 0, 3, 12, 7]):
        truth = fmean(abs(sum(a*b for a, b in zip(s, signs))) >= abs(sum(s))
                      for signs in product([1, -1], repeat=len(s)))
        assert flip_test(s) == truth
    one, _ = summarize(rows[:2])
    assert one["low"] is one["high"] is one["p_flip"] is one["max_omit"] is None


def test_route_cannot_use_a_chip_twice():
    board = [[0]*5 for _ in range(5)]
    assert route(board, (2, 4), [1, 0, 0, 0, 0]) == (100, 0)
    assert route(board, (2, 4), [2, 0, 0, 0, 0]) == (700, 1)
    assert route(board, (2, 4), [1, 2, 0, 0, 0]) == (200, 0)
    assert route(board, (2, 4), [2, 1, 0, 0, 0]) == (750, 1)
