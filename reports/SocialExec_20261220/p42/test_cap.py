"""Pure artifact checks, without a model, Docker, or local experiment logs."""
import csv
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def data(name):
    with (HERE / name).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def test_two_output_limits_same_openings_separate_outcomes():
    old, new = data("../p41/b32/turns.csv"), data("b32/turns.csv")
    assert len(old) == len(new) == 3
    assert {(r["arm"], r["view"]) for r in old} == {(r["arm"], r["view"]) for r in new}
    assert all(r["invalid"] == "1" and not r["score"] and r["repair"] == "1" for r in old)
    assert all(r["valid"] == "1" and r["terminal"] == "True" and r["repair"] == "0" for r in new)
    calls = data("b32/requests.csv")
    for study, cap, turns in (("P41", 6144, old), ("P42", 16384, new)):
        for turn in turns:
            group = [r for r in calls if r["study"] == study and r["arm"] == turn["arm"]]
            assert len(group) == int(turn["model_calls"])
            assert sum(int(r["input"]) + int(r["output"]) for r in group) == int(turn["tokens"])
            assert all(int(r["cap"]) == cap and int(r["output"]) <= cap for r in group)
            if study == "P41":
                assert all(r["end"] == "length" and r["output"] == r["reasoning"] == "6144" for r in group)
            else:
                assert any(int(r["output"]) > 6144 for r in group) and group[-1]["end"] == "stop"


def test_observed_and_hypothetical_ct_branches():
    turns = {r["arm"]: r for r in data("b32/turns.csv")}
    selected = set()
    for row in data("b32/offers.csv"):
        gain = int(row["own_gain_if_deal"]) if row["deal"] == "True" else 0
        assert gain - int(row["fees"]) == float(row["score"])
        if not row["selected"]:
            assert row["action"] == "accept" and row["score"] == "-4.0"
            continue
        for arm in row["selected"].split():
            assert arm not in selected
            selected.add(arm)
            assert turns[arm]["score"] == row["score"] and turns[arm]["target"] == row["native_reply"]
            assert json.loads(turns[arm]["action"].split(" ", 1)[1]) == json.loads(row["holding"])
    assert selected == set(turns)
    assert {a: float(t["score"]) for a, t in turns.items()} == {
        "A": -5.0, "SocialExecV4.3": 595.0, "SocialExecV4.4": -5.0}
    programs = data("b32/programs.csv")
    assert {p["file"] for p in programs} == {"auto.py", "trial.py"}
    assert all(p["literal"] == p["response"] == "withdraw" and
               (p["fit_correct"], p["fit_total"]) == ("0", "1") for p in programs)
    assert turns["SocialExecV4.4"]["reused"] == "0"


def test_series_includes_only_one_separately_charged_diagnostic():
    series = data("series.csv")
    assert [(x["study"], x["case"]) for x in series] == [
        ("P41", "b32"), ("P41", "b45"), ("P41", "d06"), ("P41", "d07"), ("P42", "b32")]
    assert len({x["manifest_sha256"] for x in series}) == 5
    for row in series:
        assert int(row["cached"]) + int(row["uncached"]) + int(row["output_tokens"]) == int(row["tokens"])
        assert row["model_calls"] == row["unpriced"]
        assert 0 < int(row["model_calls"]) <= 40 and int(row["tokens"]) <= 80000
    for study, requests, tokens in [("P41", 29, 152068), ("P42", 8, 68525)]:
        subset = [r for r in series if r["study"] == study]
        assert sum(int(r["model_calls"]) for r in subset) == requests
        assert sum(int(r["tokens"]) for r in subset) == tokens
