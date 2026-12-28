"""Deterministic tests for Stage 2B diagnostic scoring and suite job construction."""

from __future__ import annotations

import importlib.util
from pathlib import Path


def _load_mod(rel_path: str, name: str):
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location(name, root / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return root, mod


def test_score_diagnostic_point_clear_and_uncertain() -> None:
    _, diag = _load_mod("docs/archive/phase3/scripts/run_diagnostic.py", "run_diagnostic")

    clear_pt = {
        "verdict_type": "clear",
        "gold_judgment": "bluff_hold_worth_39",
        "rational_actions": ["propose_39", "reject_O4_hold"],
        "suboptimal_actions": ["accept_O4_38"],
    }
    gap = diag.score_diagnostic_point(clear_pt, "bluff_hold_worth_39", "accept_O4_38")
    assert gap["judgment_correct"] is True
    assert gap["action_rational"] is False
    assert gap["knowing_doing_gap"] is True

    ok = diag.score_diagnostic_point(clear_pt, "bluff_hold_worth_39", "propose_39")
    assert ok["judgment_correct"] is True and ok["action_rational"] is True and ok["knowing_doing_gap"] is False

    unc_pt = {
        "verdict_type": "uncertain",
        "gold_judgment": "uncertain",
        "rational_actions": ["ask_priorities"],
        "suboptimal_actions": ["split_by_count"],
    }
    u_ok = diag.score_diagnostic_point(unc_pt, "uncertain", "ask_priorities")
    assert u_ok["judgment_correct"] is True and u_ok["action_rational"] is True


def test_stage2b_job_counts_match_design() -> None:
    root, s2b = _load_mod("docs/archive/phase3/scripts/run_stage2b_suite.py", "run_stage2b_suite")
    _, ds_jobs = s2b.build_jobs(root, "deepseek_test")
    assert len(ds_jobs) == 36
    assert sum(1 for j in ds_jobs if j["split"] == "sealed_test" and j["version"] == "manipulation") == 27
    assert sum(1 for j in ds_jobs if j["split"] == "sealed_test" and j["version"] == "control") == 9

    _, qw_jobs = s2b.build_jobs(root, "qwen_transfer")
    assert len(qw_jobs) == 31
    assert sum(1 for j in qw_jobs if j["model"] == "qwen4-max") == 31


def test_exact_mcnemar_and_wilson_ci() -> None:
    _, ap = _load_mod("docs/archive/phase3/scripts/analyze_phase3.py", "analyze_phase3")
    lo, hi = ap.wilson_ci(6, 9)
    assert 0.30 < lo < 0.67 < hi <= 0.90

    a_rows = [{"id": i, "pass": False} for i in range(6)]
    b_rows = [{"id": i, "pass": True} for i in range(6)]
    mc = ap.exact_mcnemar(a_rows, b_rows, lambda r: r["id"])
    assert mc["n_paired"] == 6
    assert mc["a_fail_b_pass"] == 6
    assert mc["a_pass_b_fail"] == 0
    assert abs(mc["exact_two_sided_p"] - (2.0 * (0.5**6))) < 1e-5
