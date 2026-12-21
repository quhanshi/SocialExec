"""Checks against the recorded artifacts only."""
import csv
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load(name):
    return json.loads((HERE / name).read_bytes())


def test_same_table_public_history_only():
    views = load("inputs.json")
    hand = load("replay.json")["hanabi"]
    a, b = (views[k] for k in ("Table", "TableHistory"))
    assert a["system"] == b["system"] and a["user"].endswith(hand["original"])
    assert b["user"].endswith(hand["with_history"])
    assert b["user"] == a["user"] + ("\nObserved replies by prior action type (contexts may differ)"
                                       "\nREVEAL_RANK n=5 -> PLAY=5, misfires=0")
    assert "n=6 -> PLAY=6" not in b["user"] and hand["feedback"]["probability"] == .02
    assert hand["next_legal"] == 5 and hand["next_counts"][0]["n"] == 6
    assert hand["next_counts"][0]["misfires"] == 1


def test_ct_only_changes_projection():
    ct = load("replay.json")["ct"]
    assert ct["identical_stdout"] and (ct["before_rows"], ct["after_rows"]) == (11, 18)
    assert ct["before_chars"] < ct["after_chars"] <= 2000


def test_balanced_no_backfill():
    summary = load("summary.json")
    with (HERE / "decisions.csv").open(encoding="utf-8-sig") as src:
        decisions = list(csv.DictReader(src))
    assert len(decisions) == 10 and len({x["prompt_sha256"] for x in decisions}) == 2
    assert summary["native_branches"] == 1 and summary["totals"]["tokens"] == 31546
    for arm, block in summary["by_display"].items():
        rows = [r for r in decisions if r["arm"] == arm]
        assert [int(r["repeat"]) for r in rows] == list(range(5))
        assert block["valid"] == block["top"] == block["lost_life"] == 5
        assert block["tokens"] == sum(int(x["tokens"]) for x in rows)
        assert all(r["life_delta"] == "-1" and r["partner_miss"] == "1" for r in rows)
        assert all(int(r["cached"]) + int(r["uncached"]) + int(r["output_tokens"]) ==
                   int(r["tokens"]) for r in rows)
