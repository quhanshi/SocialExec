"""Check the public r13 accounting without private P55 archives, a model, or Docker."""
from collections import Counter
import csv
from pathlib import Path

from socialrsi.workspace.paths import digest
from socialrsi.workspace.reference import render

HERE = Path(__file__).resolve().parent


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as fp:
        return list(csv.DictReader(fp))


def key(row):
    return row["game"], row["slot"], row["turn"]


def test_p55_turn_coverage_and_current_reference():
    prompts = read(HERE / "prompts.csv")
    turns = read(HERE.parent / "p55" / "turns.csv")
    assert len(prompts) == len(turns) == 43
    assert Counter(map(key, prompts)) == Counter(map(key, turns))
    for row in prompts:
        if row["arm"] in ("A", "DomainTools"):
            assert not row["guide_sha256"] and row["system_before"] == row["system_after"]
            assert row["estimated_extra_input"] == row["workspace_requests"] == "0"
        else:
            guide = render(row["game"], domain=row["arm"] == "SocialExec+Domain")
            assert row["guide_sha256"] == digest(guide.encode())
            assert int(row["guide_chars"]) == len(guide)
    for game, arm in {(r["game"], r["arm"]) for r in prompts}:
        assert len({r["system_sha256"] for r in prompts if (r["game"], r["arm"]) == (game, arm)}) == 1


def test_inspections_and_request_totals():
    items = [r for r in read(HERE / "prompts.csv") if r["guide_sha256"]]
    assert len(items) == 21
    markers = Counter(key(r) for r in read(HERE.parent / "p55" / "previews.csv")
                      if r["kind"] == "ordinary" and r["auto"] == "0"
                      and r["delivered"] == r["inspect_interface"] == "1")
    assert sum(markers.values()) == 12 and len(markers) == 6
    for r in items:
        assert int(r["r12_inspect_calls"]) == markers[key(r)]
        n = int(r["workspace_requests"])
        assert int(r["estimated_extra_input"]) == int(r["estimated_extra_first"]) * n
        assert int(r["added_chars"]) == (int(r["system_after"]) - int(r["system_before"])) * n
    assert sum(int(r["workspace_requests"]) for r in items) == 65
    assert sum(int(r["estimated_extra_first"]) for r in items) == 8498
    assert sum(int(r["estimated_extra_input"]) for r in items) == 25250
    assert sum(int(r["estimated_extra_input"]) for r in items if not markers[key(r)]) == 15056
