"""Offline reproducibility checks. Do not execute a generated program in this process."""
from __future__ import annotations

from collections import Counter
from decimal import Decimal

from reports.SocialExec_20261220.p66 import analysis, archive, generate, replay, revise
from reports.SocialExec_20261220.p66.assess import group
from reports.SocialExec_20261220.p66.confirm import listed
from reports.SocialExec_20261220.p66.core import (
    BASE, BATCHES, COUNTS, GAMES, HERE, PRIOR, ROOT, THRESHOLDS,
    canonical, cases, digest, read, sha256_file, subset, table, work,
)


def test_conditions_and_start():
    conditions = read(HERE / "conditions.json")
    assert conditions["baseline"] == sha256_file(BASE)
    assert conditions["plan"] == sha256_file(HERE / "PLAN.md")
    ref = {r["pair"]: r for r in table(BASE)}
    start = {r["pair"]: r for r in table(HERE / "starting.csv")}
    extra = read(HERE / "starting_extra.json")
    assert set(start) == set(ref) == {r["pair"] for r in cases()}
    assert len(ref) == len(cases()) == 40 and len(extra) == 6
    assert set(extra) == {r["pair"] for r in subset("rhs", "added")}
    for case in cases():
        key, game = case["pair"], case["game"]
        t, a, b = case["task"], start[key], ref[key]
        assert key == t["pair_key"]
        assert a["name"] == PRIOR[game] and a["sha256"] == work(a["name"]).sha256
        assert float(a["text"]) == case["text"] == float(b["text"])
        assert t["split"] in ("screen", "offline_dev")
        for field, column in (("item_id", "item"), ("split", "split"), ("evaluated_seat", "seat"),
                              ("benchmark", "game"), ("other_roles", "other"), ("env_seed", "seed"),
                              ("opening_sha256", "opening"), ("repeat", "repeat")):
            assert str(t[field]) == b[column]
        if key in extra:
            assert a["source"] == "p66" and canonical(extra[key]["reports"]) == a["trajectory"]
            assert len(extra[key]["reports"]) == len(extra[key]["outcomes"]) == 50
            assert sum(x["payoff"] for x in extra[key]["outcomes"]) == float(a["score"])
        else:
            assert a["source"] == "p65"
    for game in GAMES:
        for i, batch in enumerate(BATCHES):
            rows = subset(game, batch)
            assert len(rows) == COUNTS[game][i]
            assert sum(x["text"] for x in rows) == THRESHOLDS[game][i] * len(rows)


def test_response_lineage_and_prompt_boundaries():
    seen = set()
    for path in sorted((HERE / "prompts").glob("*.json")):
        wave = read(path)
        assert wave["plan"] == sha256_file(HERE / "PLAN.md") and wave["ceiling_usd"] == "3"
        for spec in wave["tasks"]:
            key = spec["record_key"]
            assert key not in seen
            seen.add(key)
            receipt = read(HERE / "receipts" / (key + ".json"))
            raw = (HERE / "raw" / (key + ".txt")).read_bytes().decode()
            assert receipt["wave"] == path.stem and receipt["record_key"] == key
            assert spec["model"] == receipt["model"] == "deepseek-v4.1-flash-1214"
            assert spec["max_tokens"] == receipt["max_tokens"] == 32768
            assert spec["reasoning_effort"] == receipt["reasoning_effort"] == "low"
            assert receipt["raw_sha256"] == digest(raw)
            assert receipt["prompt_sha256"] == digest(wave["system"] + "\n" + spec["user"])
            for marker in ("r18", "env_seed", "opponent_goal", "q_truth", "b_truth", "deck_seed",
                           "pair_key", "other_roles", "offline_dev", "ct_b", "rhs_s", "hanabi_d"):
                assert marker not in spec["user"].lower()
            patch = spec["arm"] == "model_edit"
            assert wave["system"] == (revise.SYSTEM if patch else generate.SYSTEM)
            assert wave["generator"] == sha256_file(HERE / ("revise.py" if patch else "generate.py"))
            parent = work(spec["parent"])
            assert receipt["parent"] == spec["parent"]
            assert parent.sha256 == spec["parent_sha256"] == receipt["parent_sha256"]
            normalized = HERE / "formats" / (key + "m.json")
            name, meta = key, receipt
            if normalized.exists():
                assert receipt["finish_reason"] == "stop" and receipt["issue"] == "Missing @@END"
                meta = read(normalized)
                assert meta["source"] == key and meta["raw_sha256"] == digest(raw)
                name = key + "m"
                raw = raw.rstrip() + "\n@@END"
            elif receipt["issue"]:
                assert not (HERE / "snapshots" / (key + ".json")).exists()
                assert not (HERE / "candidates" / (key + ".json")).exists()
                continue
            assert receipt["finish_reason"] == "stop"
            if patch:
                rebuilt, edits = revise.apply(parent, raw)
                assert edits == read(HERE / "edits" / (key + ".json"))
            else:
                rebuilt = generate.parse(raw, parent)
            assert rebuilt.sha256 == meta["sha256"] == work(name).sha256
            assert rebuilt.export()["files"]["auto.py"] == parent.export()["files"]["auto.py"]
            assert read(HERE / "snapshots" / (name + ".json")) == {**rebuilt.export(), "generation": meta}
    assert seen == {p.stem for p in (HERE / "receipts").glob("*.json")}
    assert seen == {p.stem for p in (HERE / "raw").glob("*.txt")}


def test_costs_include_all_generations():
    ledger = table(HERE / "ledger.csv")
    expected = read(HERE / "usage.json")
    assert archive.usage(ledger) == expected
    assert Decimal(expected["total"]["cost_usd"]) <= Decimal(expected["cap_usd"]) == Decimal("3")
    assert len(ledger) == len({x["record_key"] for x in ledger}) == len(analysis.catalog())
    for r in ledger:
        receipt = read(HERE / "receipts" / (r["record_key"] + ".json"))
        assert r["cost_origin"] == "provider_reported" and r["status_code"] == "200"
        assert Decimal(r["cost_usd"]) >= 0
        for field in ("wave", "model", "game", "finish_reason", "max_tokens"):
            assert str(receipt[field]) == r[field]
        for field in archive.TOKEN_FIELDS:
            assert int(r[field]) == receipt["usage"][field]


def test_ordered_selection_and_early_stopping():
    experiment = read(HERE / "experiment.json")
    for name, sha in experiment["inputs"].items():
        if name.startswith("reports/"):
            assert sha256_file(ROOT / name) == sha
    for game in GAMES:
        chosen = read(HERE / "selected" / (game + ".json"))
        assert chosen["external_calls"] == 0 and chosen["mode"] == "offline_follow_scheduled"
        assert chosen["image"] == experiment["image"]
        for path, sha in chosen["files"].items():
            if path.startswith("reports/"):
                assert sha256_file(ROOT / path) == sha
        winner = None
        for name in listed(game):
            file = HERE / "candidates" / (name + ".json")
            if winner is not None:
                assert not file.is_file()
                continue
            if not file.is_file():
                assert read(HERE / "receipts" / (name + ".json"))["issue"]
                continue
            result = read(file)
            lock = read(HERE / "locked" / (name + ".json"))
            check = read(HERE / "checks" / (name + ".json"))
            assert result["lock"] == check["lock"] == lock
            assert lock["experiment"] == canonical(experiment)
            assert lock["sha256"] == work(name).sha256
            assert result["checks"] == (not check["error"])
            batches = []
            for batch in ("added", "original"):
                items = [r for r in result["rows"] if r["batch"] == batch]
                if not items:
                    continue
                batches.append(batch)
                planned = subset(game, batch)
                assert [r["pair"] for r in items] == [c["pair"] for c in planned]
                assert result["scores"][batch] == group(items)
                for r, c in zip(items, planned, strict=True):
                    assert r["opening"] == c["task"]["opening_sha256"]
                    assert r["sha256"] == lock["sha256"] and r["text"] == c["text"]
                    assert r["error"] or r["delta"] == r["score"] - r["text"]
            assert bool(batches) == result["checks"]
            assert set(batches) == set(result["scores"])
            if batches:
                assert batches[0] == "added"
                assert ("original" in batches) == result["scores"]["added"]["passed"]
            assert result["passed"] == (len(batches) == 2 and result["scores"]["original"]["passed"])
            if result["passed"]:
                winner = name
                assert chosen["lock"] == lock and chosen["scores"] == result["scores"]
        assert winner == chosen["lock"]["name"]
        assert work(winner).benchmark == game
        files = work(winner).export()["files"]
        assert set(files) == {"GUIDE.md", "auto.py", "signals.py", "strategy.py", "checks.py"}
        for fname, source in files.items():
            assert (HERE / "listings" / winner / (fname + ".txt")).read_bytes() == source.encode()


def check_csv(path, rows):
    fields = list(dict.fromkeys(k for r in rows for k in r))
    assert table(HERE / path) == [
        {k: str(r[k]) if r.get(k) is not None else "" for k in fields}
        for r in rows
    ]


def test_every_pair_and_group_and_whole_item_sensitivity():
    rows, proofs = analysis.compile_results()
    groups, omitted = analysis.groups(rows)
    assert len(proofs) == len(rows) == len(list((HERE / "confirmations").glob("*/*.json"))) == 40
    assert len(groups) == 6 and all(g["n"] > 0 and g["total_delta"] > 0 for g in groups)
    for r in rows:
        turns = proofs[r["pair"]]["turns"]
        assert r["score"] - r["text"] == r["delta"] and r["turns"] == len(turns)
        assert all(len(x["view_sha256"]) == len(x["memory_sha256"]) == 64 for x in turns)
    for o in omitted:
        all_rows = [r for r in rows if r["game"] == o["game"] and r["batch"] == o["batch"]]
        left = [x for x in all_rows if x["item"] != o["omitted"]]
        assert len(left) == o["n"] == len(all_rows) - (1 if o["game"] == "hanabi" else 2)
        assert o["delta"] == sum(r["delta"] for r in left) / len(left)
    contenders = analysis.catalog()
    check_csv("pairs.csv", rows)
    check_csv("groups.csv", groups)
    check_csv("omit.csv", omitted)
    check_csv("mechanisms.csv", analysis.by_mechanism(rows, proofs))
    check_csv("versions.csv", contenders)
    result = read(HERE / "summary.json")
    assert result["groups"] == groups and result["criteria_met"] and result["episodes"] == len(rows)
    assert sum(r["turns"] for r in rows) == result["decisions"]
    assert result["registered"] == len(contenders)
    assert result["candidates"] == dict(Counter(x["status"] for x in contenders))
    assert result["screened_episodes"] == sum(x["evaluated"] for x in contenders)


def test_native_replay_transcripts_and_mechanism_counts():
    records = table(HERE / "replay.csv")
    by_arm = {(r["pair"], r["arm"]): r for r in records}
    assert len(by_arm) == len(records) == 120
    totals = Counter()
    for case, arm, moves, score, end in replay.actions():
        row = by_arm.pop((case["pair"], arm))
        assert row["game"] == case["game"] and row["batch"] == case["batch"]
        assert row["end"] == end and float(row["score"]) == score
        assert len(moves) == int(row["actions"]) and canonical(moves) == row["moves_sha256"]
        if case["game"] == "ct":
            assert int(row["deal"]) == int(end == "deal_accepted")
        if case["game"] == "hanabi":
            counts = Counter(m["action_type"] for m in moves)
            assert counts["PLAY"] == int(row["plays"])
            assert counts["DISCARD"] == int(row["discards"])
            assert counts["REVEAL_RANK"] + counts["REVEAL_COLOR"] == int(row["hints"])
            if arm == read(HERE / "selected/hanabi.json")["lock"]["name"]:
                for name in ("plays", "hints", "discards", "own_misfires", "own_critical_discards"):
                    totals[(row["batch"], name)] += int(row[name])
    assert not by_arm
    for row in table(HERE / "hanabi.csv"):
        if row["name"] == read(HERE / "selected/hanabi.json")["lock"]["name"]:
            for key in ("plays", "hints", "discards", "misfires", "critical"):
                field = {"misfires": "own_misfires", "critical": "own_critical_discards"}.get(key, key)
                assert int(row[key]) == totals[(row["batch"], field)]
            assert int(row["marked_critical"]) <= int(row["critical"])
            assert int(row["enabling_clues"]) <= int(row["hints"])


def test_threshold_requires_every_score_and_strict_advantage():
    def scored(x):
        return dict(score=x, text=5, delta=None if x is None else x - 5)

    assert not group([scored(8), scored(2)])["passed"]
    assert not group([scored(8), scored(None)])["passed"]
    assert group([scored(8), scored(3)])["passed"]
