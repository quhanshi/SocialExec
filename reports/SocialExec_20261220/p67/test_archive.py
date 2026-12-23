"""Check all published effects, costs and allocations without Docker, local run caches or API keys."""
from collections import Counter
from decimal import Decimal
from statistics import fmean

from reports.SocialExec_20261220.p67.analysis import attribution, compare, exported, report
from reports.SocialExec_20261220.p67.design import HERE, GAMES, WAVES, canonical, read, table
from reports.SocialExec_20261220.p67.diagnostics import summarize_play
from reports.SocialExec_20261220.p67.matched import matched, transfer
from reports.SocialExec_20261220.p67.meter import CAP, MAX_CALL
from reports.SocialExec_20261220.p67.validate import summary as replay_summary


def match_csv(name, rows):
    keys = list(dict.fromkeys(k for row in rows for k in row))
    expected = [{key: str(row[key]) if row.get(key) is not None else "" for key in keys} for row in rows]
    assert table(HERE / name) == expected


def test_each_pair_has_one_policy_and_correct_native_conditions():
    data, cases = exported()
    episodes = {(r["pair"], r["arm"]): r for r in data}
    assert len(episodes) == len(data) and len(cases) == 405
    coverage = {r["pair"]: r for r in table(HERE / "coverage.csv")}
    assert len(coverage) == 60
    lock = canonical(read(HERE / "local_lock.json"))
    for case in cases:
        t = case["task"]
        k = t["pair_key"]
        arms = {"archive", "p66"} if case["panel"] == "archive" else {"r18", "p66", "p65"}
        if case["wave"]:
            assert coverage[k]["wave"] == case["wave"] and coverage[k]["game"] == t["benchmark"]
            if coverage[k]["status"] == "valid":
                arms.add("text")
        else:
            assert k not in coverage
        for a in arms:
            r = episodes.pop((k, a))
            assert r["opening"] == t["opening_sha256"] and r["moves_sha256"] == canonical(r["moves"])
            assert len(r["info"]) == len(r["moves"])
            if a in ("p66", "p65", "r18"):
                assert r["signature"] == lock
            if t["benchmark"] == "rhs":
                assert len(r["moves"]) == 50
                assert sum(x["payoff"] for x in r["info"]) == r["score"]
            if t["benchmark"] == "hanabi":
                assert r["end"] in ("life_exhausted", "deck_exhausted")
    assert not episodes


def test_all_replay_receipts_cover_the_unmodified_export():
    entries, cases = exported()
    game = {x["task"]["pair_key"]: x["task"]["benchmark"] for x in cases}
    receipts = read(HERE / "verified.json")
    assert set(receipts) == {"rhs", "ct", "hanabi", "text"}
    for key, receipt in receipts.items():
        block = [r for r in entries if ("text" if r["arm"] in ("text", "archive") else game[r["pair"]]) == key]
        assert replay_summary([(r["pair"], r["arm"], canonical(r), len(r["moves"])) for r in block]) == receipt
        if key != "text":
            assert receipt == read(HERE / "validation" / (key + ".json"))
    assert sum(x["games"] for x in receipts.values()) == len(entries)
    assert sum(x["actions"] for x in receipts.values()) == read(HERE / "export.json")["decisions"]


def test_programs_use_same_text_and_conditions():
    entries, cases = exported()
    contrasts = matched(entries, cases)
    match_csv("matched.csv", contrasts)
    by_arm = {(r["pair"], r["arm"]): r for r in entries}
    for row in contrasts:
        keys = [c["task"]["pair_key"] for c in cases if c["task"]["benchmark"] == row["game"]
                and (c["task"]["pair_key"], "text") in by_arm
                and (row["panel"] == "all_paid" or (row["panel"] == "core") == (c["wave"] == "core"))]
        assert row["n"] == len(keys)
        assert row["text"] == fmean(by_arm[k, "text"]["score"] for k in keys)
        assert row["mean"] == fmean(by_arm[k, row["arm"]]["score"] for k in keys)
        assert row["total"] == sum(by_arm[k, row["arm"]]["score"] - by_arm[k, "text"]["score"] for k in keys)


def test_all_derived_results_and_sensitivity():
    entries, cases = exported()
    pairs, games = compare(entries, cases)
    outcomes, subgroups, leave = report(pairs)
    match_csv("pairs.csv", pairs)
    match_csv("games.csv", games)
    match_csv("groups.csv", outcomes)
    match_csv("subgroups.csv", subgroups)
    match_csv("omit.csv", leave)
    match_csv("mechanisms.csv", attribution(games))
    shifts = transfer(pairs)
    assert len(shifts) == 6
    match_csv("transfer.csv", shifts)
    for row in shifts:
        indexes = {x["panel"]: x for x in outcomes if x["game"] == row["game"]
                   and x["comparator"] == row["comparator"]}
        assert indexes["transfer"]["n"] == 40 and indexes["familiar"]["n"] == 80
        assert row["clusters"] == indexes["grid"]["clusters"]
        assert row["familiar"] == indexes["familiar"]["delta"]
        assert row["transfer"] == indexes["transfer"]["delta"]
        assert row["shift"] == (2*indexes["transfer"]["total"] - indexes["familiar"]["total"]) / 80
    rhs, hanabi = summarize_play(entries, cases)
    match_csv("rhs_blocks.csv", rhs)
    match_csv("hanabi_teams.csv", hanabi)
    summary = read(HERE / "summary.json")
    assert summary["primary"] == [x for x in outcomes if x["panel"] == "core"]
    assert summary["all_paid"] == [x for x in outcomes if x["panel"] == "all_paid"]
    assert summary["all_core_complete"] and not summary["all_core_ahead"]
    assert summary["coverage"] == dict(Counter(r["comparator"] for r in pairs))
    for comparator in ("p65", "r18"):
        assert summary["coverage"][comparator] == 360
    for g in GAMES:
        core = [x for x in pairs if x["game"] == g and x["comparator"] == "text" and x["batch"] == "core"]
        stats, = [s for s in summary["primary"] if s["game"] == g]
        assert stats["clusters"] == len({x["item"] for x in core})
        assert stats["delta"] == fmean(x["p66"] - x["reference"] for x in core)
        for s in leave:
            if s["game"] == g and s["panel"] == "core":
                kept = [x for x in core if x["item"] != s["item"]]
                assert len(kept) == s["n_remaining"]
                assert not kept or fmean(r["delta"] for r in kept) == s["omitted"]


def test_request_ledger_and_reservations():
    ledger, coverage = (table(HERE / p) for p in ("ledger.csv", "coverage.csv"))
    usage = read(HERE / "usage.json")
    total = usage["total"]
    assert total["requests"] == len(ledger) == total["admitted"] - total["unclosed_attempts"]
    cost = sum(Decimal(r["accounted_usd"]) for r in ledger)
    assert cost + MAX_CALL * total["unclosed_attempts"] == Decimal(total["budget_used_usd"]) <= CAP
    assert sum(Decimal(r["billed_usd"]) for r in ledger) == Decimal(total["usd"]) <= cost
    assert all(Decimal(r["accounted_usd"]) <= MAX_CALL for r in ledger)
    assert all(r["origin"] == "provider_reported" for r in ledger if r["ok"] == "True")
    assert sum(int(r["successful_requests"]) for r in coverage) == total["successful"]
    assert sum(Decimal(v["usd"]) for v in usage["by_game"].values()) == Decimal(total["usd"])
    assert sum(Decimal(v["usd"]) for v in usage["by_wave"].values()) == Decimal(total["usd"])
    for wave, (count, minimum) in WAVES.items():
        state = usage["waves"][wave]
        members = [r for r in coverage if r["wave"] == wave]
        assert len(members) == count
        if state["status"] == "complete":
            assert sum(r["status"] == "valid" for r in members) == state["valid"]
        if state["status"] == "skipped_cost":
            assert Decimal(state["available_usd"]) < Decimal(minimum)
            assert not any(r["wave"] == wave for r in ledger)


def test_ct_accounting():
    rows = table(HERE / "ct_breakdown.csv")
    cases = {(r["pair"], r["arm"]): r for r in table(HERE / "games.csv") if r["game"] == "ct"}
    assert len(rows) == len(cases)
    assert {(x["pair"], x["arm"]) for x in rows} == set(cases)
    for x in rows:
        r = cases[x["pair"], x["arm"]]
        assert x["moves_sha256"] == r["moves_sha256"]
        assert (x["resolved_as"] == "accept") == (r["end"] == "deal_accepted")
        assert x["seat"] == r["seat"] and x["panel"] == r["batch"]
        assert x["utility_matches"] == "1"
        assert int(x["gain"]) - int(x["cost"]) == float(r["score"])
        assert int(x["new_reachable"]) == int(x["final_reachable"]) - int(x["start_reachable"])
        assert x["end"] == r["end"]

    scored = {(x["pair"], x["arm"]): x for x in rows}
    keys = [k for k, a in scored if a == "text"]
    disagreements = {k for k in keys
                     if scored[k, "p66"]["final_reachable"] != scored[k, "text"]["final_reachable"]}
    gap = {k: float(scored[k, "p66"]["score"]) - float(scored[k, "text"]["score"]) for k in keys}
    assert disagreements == set(sorted(keys, key=lambda k: abs(gap[k]), reverse=True)[:5])
    assert len(disagreements) == 5 and sum(gap[k] for k in disagreements) == -446
    assert sum(gap.values()) == -395
