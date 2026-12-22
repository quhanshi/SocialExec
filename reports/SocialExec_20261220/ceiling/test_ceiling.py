"""Standalone consistency checks on report tables, with no engine, guest or model calls."""
from collections import Counter
import csv
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent


def data(file, **fields):
    with (HERE / file).open(encoding="utf-8-sig", newline="") as fp:
        return [r for r in csv.DictReader(fp) if all(r[k] == v for k, v in fields.items())]


def test_ct_native_ranking_and_unscored_attempts():
    for case, best, runner_up in (("b32", 595, 45), ("b45", 598, 547)):
        outcomes = data("ct.csv", case=case)
        assert len(outcomes) == len({r["holding"] for r in outcomes}) == len({r["move"] for r in outcomes}) == 72
        assert sum(not r["reply"] for r in outcomes) == 2
        assert sorted((int(r["score"]) for r in outcomes), reverse=True)[:2] == [best, runner_up]
        for r in outcomes:
            assert int(r["score"]) == int(r["gain_if_accepted"]) * int(r["deal"]) - int(r["fees"])
        for r in data("ct_summary.csv", case=case):
            if not r["score"]:
                assert r["batch"] == "p41" and case == "b32" and not r["gap"]
            else:
                assert int(r["score"]) + int(r["gap"]) == best
    assert [r["score"] for r in data("ct_summary.csv", case="b32", arm="A")] == ["595", "-5", "", "-5"]
    assert [r["score"] for r in data("ct_summary.csv", case="b45", arm="A")] == ["598"] * 3


def test_hanabi_reachable_and_conditional_bounds():
    for case, n, peak_n, safe_n, max_progress in (("d06", 315, 5, 12, 0), ("d07", 289, 9, 155, 1)):
        paths = data("hanabi.csv", case=case)
        assert len(paths) == len({(r["first"], r["second"]) for r in paths}) == n
        assert {r["first"] for r in paths} == {r["move"] for r in data("../p41/" + case + "/all_replies.csv")}
        peaks = [r for r in paths if r["points"] == "2"]
        assert len(peaks) == peak_n and max(int(r["points"]) for r in paths) == 2
        assert all(0 < float(r["p_first_play"]) < .31 for r in peaks)
        for r in paths:
            for move, field in (("first", "p_first_play"), ("second", "p_second_play")):
                assert bool(r[field]) == (json.loads(r[move])["action_type"] == "PLAY")
        subset = [r for r in paths if r["critical"] == r["life_delta"] == "0"
                  and all(not r[k] or float(r[k]) == 1 for k in ("p_first_play", "p_second_play"))]
        assert len(subset) == safe_n and max(int(r["points"]) for r in subset) == max_progress
        base, = data("hanabi_summary.csv", case=case, arm="A")
        assert int(base["points"]) == int(base["clean_sure_max"]) == max_progress
        assert max(int(r["info_delta"]) for r in subset if r["points"] == base["points"]) > int(base["info_delta"])


def test_rhs_do_not_duplicate_archived_controls():
    controls = data("rhs_summary.csv", arm="A")
    assert len(controls) == len({(r["seed"], r["opponent"]) for r in controls}) == 6
    assert sum(int(r["hits"]) for r in controls) == 17
    paired = [r for r in controls if r["in_p40"] == "1"]
    assert sum(int(r["hits"]) for r in paired) == 13 and len(paired) == 4
    assert Counter(r["seed"] for r in paired if r["hits"] == "4") == {"s04": 2}
    for r in controls:
        assert float(r["conditional_hits_sum"]) <= float(r["greedy_hits_same_histories"]) <= 4
        if r["opponent"] == "WSLS":
            assert float(r["conditional_hits_sum"]) == int(r["hits"])
    tom, = data("rhs_summary.csv", arm="A", seed="s04", opponent="ToM2")
    assert tom["hits"] == "4" and round(float(tom["conditional_hits_sum"]), 2) == 2.09


def test_full_base_games_are_not_duplicate_independent_openings():
    from statistics import mean
    a, b = (data("base_full.csv", batch=batch) for batch in ("P3", "P4"))
    def keys(rows):
        return {(r["item"], r["seat"], r["other"], r["env_seed"]) for r in rows}
    assert keys(a) == keys(b) and len(a) == len(b) == len(keys(a)) == 60
    assert all(r["actions_or_rounds"] == "50" for r in a + b if r["benchmark"] == "rhs")
    assert all(r["reason"] == "life_exhausted" and r["score"] == "0" for r in a + b if r["other"] == "hle_simple")
    assert {r["item"]: int(r["score"]) for r in b if r["matches_p41_prior_history"] == "1"} == {
        "ct_b32": 595, "ct_b45": 598, "hanabi_d06": 0, "hanabi_d07": 16}
    for s in data("base_coverage.csv"):
        if not s["per_batch"]:
            continue
        for games, column in ((a, "p3_mean"), (b, "p4_mean")):
            points = [int(r["score"]) for r in games if r["benchmark"] == s["benchmark"]]
            assert len(points) == int(s["per_batch"])
            assert round(mean(points), 4) == float(s[column])
