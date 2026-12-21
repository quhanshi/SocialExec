"""Verify the checked-in tables and reconstruct the post-hoc diagnostic without Docker or model calls."""
from fractions import Fraction
import json
from pathlib import Path

from reports.SocialExec_20261220.p45 import diagnose

HERE = Path(__file__).resolve().parent


def load(name):
    return json.loads((HERE / name).read_bytes())


def test_inputs_change_only_by_stated_stress_calculation():
    inputs = load("inputs.json")
    history, stress = inputs["History"], inputs["Stress"]
    assert history == load("../p44/inputs.json")["TableHistory"]
    assert stress["system"] == history["system"]
    table = load("replay.json")["hanabi"]
    previous = load("../p44/replay.json")["hanabi"]
    for key in ("source_sha256", "prior_counts", "original", "feedback", "next_counts", "expired"):
        assert table[key] == previous[key]
    delta = table["with_history"][len(previous["with_history"]):]
    assert delta.startswith("\nSensitivity only.") and delta.count(" -> -0.8") == 3
    assert delta.endswith("No matching history for other action types.")
    assert stress["user"] == history["user"] + delta and stress["user"].endswith(table["with_history"])
    assert "misfires=1" not in stress["user"] and "misfires=1" in table["next_receipt"]
    assert table["feedback"]["probability"] == .02


def test_display_counts_against_native_branches():
    summary = load("summary.json")
    rows = diagnose.records("decisions.csv")
    refs = {r["move"]: r for r in diagnose.records("../p41/d06/all_replies.csv")}
    assert len(refs) == 18 and len({r["action"] for r in rows}) == summary["native_branches"] == 3
    assert len(rows) == 10 and len({r["prompt_sha256"] for r in rows}) == 2
    for a, b in zip(rows[::2], rows[1::2], strict=True):
        assert a["repeat"] == b["repeat"]
        assert (a["arm"], b["arm"]) == (("Stress", "History") if int(a["repeat"]) % 2 else ("History", "Stress"))
    for row in rows:
        ref = refs[row["action"]]
        assert row["valid"] == "1" and row["finish"] == "stop"
        assert all(row[k] == ref[k] for k in ("reply", "life_delta", "points", "info_delta", "critical",
                                             "focal_miss", "partner_miss"))
        assert int(row["cached"]) + int(row["uncached"]) + int(row["output_tokens"]) == int(row["tokens"])
    for name, top, outside in (("History", 5, 0), ("Stress", 3, 1)):
        subset = [r for r in rows if r["arm"] == name]
        assert [r["repeat"] for r in subset] == list("01234")
        s = summary["by_display"][name]
        assert (s["top"], s["outside"]) == (top, outside)
        assert s["valid"] == s["lost_life"] == s["partner_miss"] == 5
        assert all(s[k] == sum(int(r[k]) for r in subset) for k in (
            "tokens", "input_tokens", "output_tokens", "reasoning_tokens", "cached", "uncached",
            "top", "outside", "partner_miss", "critical", "points"))


def test_history_weight_sweep_preserves_ties_and_reproduces_leaders():
    assert list(diagnose.envelope({"a": (1, 0), "b": (0, 1), "tie": (1, 0), "lower": (0, -1)})) == [
        ("a", 0, Fraction(1, 2)), ("b", Fraction(1, 2), 1), ("tie", 0, Fraction(1, 2))]
    priors = load("replay.json")["hanabi"]["prior_counts"]
    values = diagnose.scores(diagnose.records("../p43/d06/comparisons.csv"), priors)
    leaders = list(diagnose.envelope(values))
    rows = diagnose.records("ranking.csv")
    assert len(values) == 6 and len(leaders) == len(rows) == 2
    assert leaders[0][2] == leaders[1][1] == Fraction(347, 837)
    observed = {r["action"]: r for r in diagnose.records("../p43/d06/offline_alternatives.csv")}
    for row, (move, low, high) in zip(rows, leaders, strict=True):
        assert row["action"] == move and (Fraction(row["weight_min"]), Fraction(row["weight_max"])) == (low, high)
        assert row["life_delta"] == observed[move]["life_delta"] == "-1"
    assert sum(r["life_delta"] == "0" for r in observed.values()) == 2


def test_ledger_separates_real_windows_and_display_probes():
    rows = diagnose.records("series.csv")
    assert [r["study"] for r in rows] == ["P43", "P43", "P44", "P45"]
    assert len({r["manifest_sha256"] for r in rows}) == 4
    for r in rows:
        source = load("../" + r["study"].lower() + ("/" + r["case"] if r["study"] == "P43" else "") + "/summary.json")
        if r["mode"] == "workspace":
            s = source["total"]
            assert int(r["model_calls"]) == s["model_calls"] and r["manifest_sha256"] == source["manifest"]
        else:
            s = source["totals"]
            assert int(r["model_calls"]) == s["n"] and r["manifest_sha256"] == source["verified"]["manifest_sha256"]
        assert all(int(r[k]) == s[k] for k in ("tokens", "cached", "uncached", "output_tokens", "reasoning_tokens"))
        assert r["model_calls"] == r["unpriced"]
    assert sum(int(r["model_calls"]) for r in rows) == 42
    assert sum(int(r["tokens"]) for r in rows) == 195852
