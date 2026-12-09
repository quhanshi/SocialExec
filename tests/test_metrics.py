"""Tests for statistical metrics, conditional gap G, McNemar test, and common-correct comparison."""

from __future__ import annotations

import pytest

from socialrsi.metrics import (
    avalon_binary_metrics,
    common_correct_conditional_comparison,
    mcnemar_test,
    paired_conditional_gap,
    wilson_ci,
)


def _rec(sid: str, ok: bool, *, pred: str = "Yes", gold: str = "Yes", status: str = "ok") -> dict:
    return {
        "scenario_id": sid,
        "gold_answer": gold,
        "llm": {"ok": True, "prompt_tokens": 10, "completion_tokens": 5, "reasoning_tokens": 2, "latency_s": 0.5},
        "parsed": {"predicted": pred, "is_correct": ok, "parse_status": status},
    }


def test_wilson_ci_bounds():
    lo, hi = wilson_ci(50, 100)
    assert 0.39 < lo < 0.42
    assert 0.58 < hi < 0.61
    assert wilson_ci(0, 0) == (0.0, 0.0)


def test_paired_conditional_gap_contingency():
    # N11=3, N10=2, N01=1, N00=0 => MS=5/6, App=4/6, G=2/5=0.4
    ms = [_rec(f"s{i}", i < 5) for i in range(6)]
    app = [
        _rec("s0", True),
        _rec("s1", True),
        _rec("s2", True),
        _rec("s3", False),
        _rec("s4", False),
        _rec("s5", True),
    ]
    res = paired_conditional_gap(ms, app, n_boot=200, seed=7)
    assert res["n_paired"] == 6
    assert res["N11"] == 3
    assert res["N10"] == 2
    assert res["N01"] == 1
    assert res["N00"] == 0
    assert res["cond_denom"] == 5
    assert res["conditional_gap_G"] == pytest.approx(0.4)
    assert res["explicit_to_applied_gap"] == pytest.approx(1.0 / 6.0)


def test_common_correct_subset_and_mcnemar():
    ms_a = [_rec("s0", True), _rec("s1", True), _rec("s2", False)]
    app_a = [_rec("s0", False), _rec("s1", False), _rec("s2", False)]
    ms_b = [_rec("s0", True), _rec("s1", True), _rec("s2", True)]
    app_b = [_rec("s0", True), _rec("s1", False), _rec("s2", True)]

    comp = common_correct_conditional_comparison(ms_a, app_a, ms_b, app_b)
    assert comp["n_common_all"] == 3
    assert comp["n_common_ms_correct"] == 2  # s0 and s1
    assert comp["G_A"] == pytest.approx(1.0)
    assert comp["G_B"] == pytest.approx(0.5)

    mc = mcnemar_test([True, True, False, False], [False, True, True, True])
    assert mc["n10_a_only"] == 1
    assert mc["n01_b_only"] == 2


def test_avalon_binary_metrics():
    recs = [
        _rec("a1", True, pred="Yes", gold="Yes"),
        _rec("a2", False, pred="Yes", gold="No"),
        _rec("a3", True, pred="No", gold="No"),
        _rec("a4", False, pred=None, gold="Yes", status="unparseable"),
    ]
    m = avalon_binary_metrics(recs)
    assert m["n"] == 4
    assert m["n_parsed"] == 3
    assert m["parse_fail_count"] == 1
    assert m["strict_acc"] == pytest.approx(0.5)
    assert m["parsed_acc"] == pytest.approx(2.0 / 3.0)
