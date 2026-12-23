"""Refuse denominator drift and keep all seats of a deck together."""
import importlib.util
from pathlib import Path
import pytest


spec = importlib.util.spec_from_file_location("screen_stability", Path(__file__).with_name("stability.py"))
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def cases():
    rows = []
    for key, deck, seat, partner, score in [
        ("k1", "d1", "p1", "simple", 3), ("k2", "d1", "p2", "safe", 3),
        ("k3", "d2", "p1", "simple", 0), ("k4", "d3", "p2", "safe", 15),
    ]:
        for arm in ("A", "B", "C"):
            rows.append(dict(run="r", benchmark="hanabi", partner=partner, item_id=deck, seat=seat,
                             pair_key=key, repeat=0, arm=arm, input_tokens=10 if arm == "A" else 30,
                             output_tokens=10 if arm == "A" else 5, score=score if arm == "B" else 1,
                             status="missing" if arm == "C" and key == "k4" else "valid"))
    comparison = dict(batch="x", run="r", benchmark="hanabi", partner="ALL", contrast="B-A", n=3,
                      items=2, mean=1, weighted_ratio_4=1, weighted_ratio_5=55/60)
    return rows, comparison


def test_clusters_and_costs():
    rows, c = cases()
    summary, dropped = audit.sensitivity(audit.indexed(rows)["r"], c)
    assert summary["planned"] == 4 and summary["n"] == 3
    assert summary["delta_input_tokens"] == 20 and summary["delta_output_tokens"] == -5
    assert summary["delta_min"] == -1 and summary["delta_max"] == 2
    assert [(r["removed"], r["excluded"], r["n"]) for r in dropped] == [("d1", 2, 1), ("d2", 1, 2)]
    c.update(partner="safe", n=1, items=1, mean=2)
    summary, dropped = audit.sensitivity(audit.indexed(rows)["r"], c)
    assert summary["planned"] == 2 and "delta_min" not in summary and not dropped


def test_reject_inconsistent_snapshot():
    rows, c = cases()
    with pytest.raises(ValueError, match="Duplicate"):
        audit.indexed(rows + [rows[0]])
    with pytest.raises(ValueError, match="Incomplete"):
        audit.indexed(rows[:-1])
    for field in ("n", "items", "mean", "weighted_ratio_5"):
        with pytest.raises(ValueError):
            audit.sensitivity(audit.indexed(rows)["r"], {**c, field: 9})
    rows[0]["seat"] = "p2"
    with pytest.raises(ValueError, match="Condition mismatch"):
        audit.indexed(rows)
