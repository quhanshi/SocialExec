"""Consistency and regression tests. Never use model credentials or execute generated programs."""
from collections import Counter, defaultdict
from statistics import mean

from reports.SocialExec_20261220.p46.groups import HERE, SOURCE, SIDES, block, identify, locked, rank, rows, sample
from reports.SocialExec_20261220.p46.audit import A, V, aggregate, paired, count
from reports.SocialExec_20261220.p46.sensitivity import sensitivity
from reports.SocialExec_20261220.p46.stability import pairs, summarize


def table(name):
    return rows(HERE / (name + ".csv"))


def test_frozen_split_uses_only_base_within_matching_protocol():
    assert locked()["rank_sources"] == ["P3", "P4"]
    scores = {(identify(r), r["batch"]):int(r["score"]) for r in rows(SOURCE)}
    pool = table("all")
    assert len(pool) == len({identify(r) for r in pool}) == 60
    assert len(scores) == 120
    for r in pool:
        assert (scores[identify(r), "P3"], scores[identify(r), "P4"]) == (int(r["p3"]), int(r["p4"]))
        assert float(r["mean"]) == (int(r["p3"]) + int(r["p4"])) / 2
    by_key = defaultdict(list)
    for side in SIDES:
        chosen = table(side)
        assert chosen == [r for r in pool if r["group"] == side]
        assert Counter(r["benchmark"] for r in chosen) == {"ct":8, "hanabi":4, "rhs":4}
        for r in chosen:
            by_key[block(r)].append(r)
    assert Counter(r["group"] for r in pool) == {"low":16, "high":16, "middle":16, "flat":12}
    for unit in by_key.values():
        assert max(float(r["mean"]) for r in unit if r["group"] == "low") < min(
            float(r["mean"]) for r in unit if r["group"] == "high")
        assert len(unit) == 2*(int(unit[0]["n_in_block"])//3)
    canonical = [dict(benchmark=r["benchmark"], item=r["item"], seat=r["seat"], other=r["other"],
                      env_seed=int(r["env_seed"]), mean=float(r["mean"])) for r in reversed(pool)]
    assert [(identify(r), r["group"]) for r in rank(canonical)] == [(identify(r), r["group"]) for r in pool]


def test_flat_and_crossing_tie_exclusion():
    def cut(values):
        return {r["group"] for r in rank([dict(benchmark="ct", seat="P0", other="X", item=str(i),
                                                env_seed=i, mean=x) for i,x in enumerate(values)])}
    assert cut([2,2,2]) == {"flat"}
    assert cut([1,2,2,2,2,3]) == {"overlap"}
    assert cut([0,0,1,2,3,3]) == {"low","middle","high"}


def test_locked_pilot_order_and_coverage():
    pilot = table("pilot")
    assert [{**r, "slot":str(r["slot"])} for r in sample(table("all"))] == pilot
    assert len({r["item"] for r in pilot}) == 4
    assert [r["first_arm"] for r in pilot] == [A,A,V,V]
    assert Counter((r["group"],r["first_arm"]) for r in pilot) == {(s,a):1 for s in SIDES for a in (A,V)}
    assert {block(r) for r in pilot if r["group"] == "low"} == {block(r) for r in pilot if r["group"] == "high"}


def test_recheck_does_not_move_flipped_conditions_or_duplicate_units():
    data = table("recheck")
    assert {identify(r):r["group"] for r in data} == {identify(r):r["group"] for r in table("all")}
    summary = summarize(pairs(data))
    assert [(r["same"], r["tie"], r["reversed"]) for r in summary] == [(8,0,0),(1,0,3),(3,0,1)]
    assert len(data) == len({r["trace_sha256"] for r in data}) == 60
    assert len([r for r in data if r["group"] == "flat" and r["recheck"] == "0"]) == 12
    for r,s in zip(summary, sensitivity(data), strict=True):
        assert r["benchmark"] == s["benchmark"]
        assert s["min_gap"] <= r["high_recheck"] - r["low_recheck"] == s["frozen_gap"] <= s["max_gap"]
    assert len(table("supplement")) == 28


def test_structural_limits_and_legacy_decomposition():
    limits = table("ct_opportunity")
    assert len(limits) == 24
    assert Counter(r["group"] for r in limits if r["mutual_positive"] == "0") == {"low":7, "middle":1}
    for r in limits:
        assert int(r["best_observed"]) <= int(r["upper"])
        if r["mutual_positive"] == "0":
            assert r["upper"] == r["withdrawal"] and r["tight"] == "1"
    old = table("legacy_pairs")
    assert len(old) == 32 and {identify(r) for r in old} == {identify(r) for s in SIDES for r in table(s)}
    for r in old:
        assert int(r["score"]) - int(r["base"]) == int(r["paired_delta"])
        assert float(r["vs_history"]) == float(r["base_shift"]) + int(r["paired_delta"])


def test_interrupted_arm_retains_cost_without_zero_imputation():
    usage = count([dict(ok=True, usage={"input_tokens":50,"output_tokens":25,"reasoning_tokens":10}),
                   dict(ok=False, usage={"input_tokens":None,"output_tokens":None})])
    assert usage["tokens"] == 75 and usage["unknown_usage"] == usage["failed"] == 1
    row = dict(slot=1, group="low", item="x", seat="P0", other="ToM0", historical=-3,
               elapsed_s=1, requests=1, tokens=100, unknown_usage=0)
    data = [dict(row, arm=A, status="complete", score=-1),
            dict(row, arm=V, status="partial", score=None, unknown_usage=1)]
    pair, = paired(data, {("x","P0","ToM0"):-1})
    assert not pair["paired"] and pair["v45_minus_base"] is None and pair["token_delta"] is None
    assert pair["v45_tokens"] is None and pair["unknown_usage"] == 1
    assert all(not r["pairs"] and r["mean_score"] is None and r["attempted_tokens_reported"] == 100
               for r in aggregate(data,[pair]) if r["group"] == "low")


def test_live_totals_score_only_completed_pairs():
    episodes, batches, pairs_ = (table(k) for k in ("episodes","batches","pairs"))
    assert len(batches) == len(pairs_) == 4 and len(episodes) == 8
    assert [r["item"] for r in pairs_] == [r["item"] for r in table("pilot")]
    for k in ("requests","tokens","cached_input_tokens","uncached_input_tokens","reasoning_tokens"):
        assert sum(int(r[k]) for r in episodes) == sum(int(r[k]) for r in batches)
    for r in episodes:
        assert int(r["tokens"]) == int(r["input_tokens"]) + int(r["output_tokens"])
        assert int(r["cached_input_tokens"]) + int(r["uncached_input_tokens"]) == int(r["input_tokens"])
        assert int(r["reasoning_tokens"]) <= int(r["output_tokens"])
    for r in pairs_:
        if r["paired"] == "1":
            assert int(r["v45"]) - int(r["base"]) == int(r["v45_minus_base"])
            assert max(int(r["v45"]),int(r["base"])) <= int(r["upper"])
        else:
            assert not r["v45_minus_base"]
    for r in table("summary"):
        eligible = [p for p in pairs_ if p["group"] == r["group"] or r["group"] == "all"]
        valid = [p for p in eligible if p["paired"] == "1"]
        assert int(r["pairs"]) == len(valid)
        if valid:
            key = "base" if r["arm"] == A else "v45"
            assert abs(float(r["mean_score"]) - mean(int(p[key]) for p in valid)) < .0001


def test_separate_transport_check_does_not_replace_missing_scores():
    main, = [r for r in table("pairs") if r["item"] == "ct_b30"]
    assert main["paired"] == "0" and main["unknown_usage"] == "2"
    assert not any(main[k] for k in ("base", "v45", "base_tokens", "v45_tokens"))
    tech, = table("technical_pair")
    assert tech["item"] == main["item"] and tech["paired"] == "0"
    assert not tech["v45_minus_base"] and not tech["token_delta"]
    workspace, text = table("technical_episodes")
    assert (workspace["arm"],workspace["status"]) == (V,"partial")
    assert (text["arm"],text["status"],text["requests"]) == (A,"unstarted","0")
    assert int(workspace["tokens"]) >= 80000 and not workspace["score"] and not text["score"]
    batch, = table("technical_batch")
    assert batch["stop"] == "token_budget_reached"
    assert not any(r["requests_sha256"] == batch["requests_sha256"] for r in table("batches"))
    assert sum(int(r["requests"]) for r in table("batches") + [batch]) == 34
    assert sum(int(r["tokens"]) for r in table("batches") + [batch]) == 242940
