"""Regression checks for the P43 paired windows and the independent diagnostic."""
import csv
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def rows(file):
    with (HERE / file).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def test_totals_preserve_arm_and_opening():
    windows = rows("windows.csv")
    assert sum(int(x["model_calls"]) for x in windows) == 22
    assert sum(int(x["tokens"]) for x in windows) == 127366
    for case in ("d06", "b32"):
        records = rows(f"{case}/turns.csv")
        starts = [x for x in records if x["turn"] == records[0]["turn"]]
        assert len({x["view"] for x in starts}) == 1
        assert {x["arm"] for x in starts} == {"SocialExecV4.4", "SocialExecV4.5"}
        assert sum(int(x["tokens"]) for x in records) <= 80000
        for w in (x for x in windows if x["case"] == case):
            block = [x for x in records if x["arm"] == w["arm"]]
            for k in ("tokens", "rejected", "model_calls", "comparisons", "matched", "comparison_feedback"):
                assert int(w[k]) == sum(int(r[k]) for r in block)


def test_ct_raw_computation_is_separate_from_delivery():
    values = rows("b32/printed_values.csv")
    assert len(values) == 18 and len({r["holding"] for r in values}) == 16
    assert sum(int(r["in_reconstructed_preview"]) for r in values) == 11
    assert [int(r["gain"]) for r in values if int(r["gain"]) >= 600] == [600, 650]
    assert all(r["in_reconstructed_preview"] == "0" for r in values if int(r["gain"]) >= 600)
    assert all(r["score"] == "595.0" and r["comparisons"] == "0" for r in rows("b32/turns.csv"))


def test_hanabi_alternatives_are_offline_only():
    scenarios = rows("d06/comparisons.csv")
    alt = rows("d06/offline_alternatives.csv")
    assert len(alt) == len(scenarios) == 6
    assert sum(int(x["selected"]) for x in scenarios) == sum(bool(x["observed"]) for x in scenarios) == 1
    chosen, = [x for x in scenarios if x["selected"] == "1"]
    assert float(chosen["expected"]) == max(float(x["expected"]) for x in scenarios)
    assert chosen["observed"] == "PLAY" and chosen["probability"] == "0.02"
    assert sum(int(x["next_legal"]) for x in alt) == 5
    hints = [x for x in alt if json.loads(x["action"])["action_type"].startswith("REVEAL_")]
    assert len(hints) == 4 and all((x["life_delta"], x["assigned_probability"]) == ("-1", "0.02") for x in hints)
    a, b = [x for x in rows("d06/turns.csv") if x["arm"] == "SocialExecV4.5"]
    assert a["matched"] == b["comparison_feedback"] == b["rejected"] == "1"
    assert b["matched"] == "0" and b["auto_tables"] == "0"
