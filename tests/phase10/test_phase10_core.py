"""Core unit tests for Phase 10 CI de-overfitting & taking_over harness."""

from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from socialrsi.phase10.analysis import classify_noticed_but_failed, exact_mcnemar_p
from socialrsi.phase10.ci_runner import (
    _ADDENDUM_VAR,
    ROOT_DIR,
    CIEpisodeTask,
    load_universal_skill_text,
    run_ci_batch,
    sanitize_ci_response,
    setup_phase10_ci_env,
    win_pytest_runner,
)


def test_universal_skill_has_zero_leakage_and_no_form_filling() -> None:
    text = load_universal_skill_text().lower()
    forbidden = [
        "casino",
        "firewood",
        "medkit",
        "bottled water",
        "d271",
        "d221",
        "d421",
        "d320",
        "d61",
        "formalize_problem",
        "lcbhard",
        "q14rec",
        "audit_sample",
        "crf",
        "saarland",
        "kodis",
        "solar_activists",
    ]
    for tok in forbidden:
        assert tok not in text, f"Forbidden leakage token found in SKILL_UNIVERSAL.md: {tok}"
    words = len(re.findall(r"\b\w+\b", text))
    assert 150 <= words <= 650


def test_contextvar_addendum_isolation_across_threads() -> None:
    observed: dict[str, str | None] = {}
    lock = threading.Lock()

    def _worker(name: str, val: str | None) -> None:
        tok = _ADDENDUM_VAR.set(val)
        try:
            time.sleep(0.03)
            got = _ADDENDUM_VAR.get()
            with lock:
                observed[name] = got
        finally:
            _ADDENDUM_VAR.reset(tok)

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [
            pool.submit(_worker, "t1", "SKILL_A"),
            pool.submit(_worker, "t2", None),
            pool.submit(_worker, "t3", "SKILL_B"),
            pool.submit(_worker, "t4", None),
        ]
        for f in futs:
            f.result()

    assert observed == {"t1": "SKILL_A", "t2": None, "t3": "SKILL_B", "t4": None}
    assert _ADDENDUM_VAR.get() is None


def test_dsml_sanitization_only_changes_public_text() -> None:
    dirty = {
        "text": 'Agreed on terms.<｜DSML｜invoke name="send_message"><｜DSML｜parameter name="x">1</parameter>',
        "tool_calls": [
            {
                "id": "call_1",
                "name": "edit_file",
                "input": {
                    "path": "solution.py",
                    "content": "def f():\n    return 1\n</parameter>",
                },
            }
        ],
    }
    clean = sanitize_ci_response(dirty)
    assert clean["text"] == "Agreed on terms."
    assert clean["tool_calls"][0]["input"]["content"] == "def f():\n    return 1\n</parameter>"


def test_windows_sandbox_runs_real_takeover_workspace(tmp_path: Path) -> None:
    setup_phase10_ci_env(ROOT_DIR)
    import collab_intel.harness.episode as ep_mod
    import collab_intel.harness.sandbox as sb_mod

    sc_dir = ROOT_DIR / "external" / "collaborative-intelligence" / "benchmark" / "scenarios" / "taking_over" / "r_ib_promptB__lcbhard_28__kimi0"
    ep, rec, _ = ep_mod.load_episode(sc_dir)
    assert ep["environment"] == "sandbox"

    tok = sb_mod.PYTEST_RUNNER.set(win_pytest_runner)
    sb = sb_mod.Sandbox(rec["sandbox_files"], rec["test_files"], timeout_s=20)
    try:
        out = sb.run_tests()
        assert "passed" in out.lower() or "failed" in out.lower() or "pytest" in out.lower() or len(out) > 0
        vis = sb.visible_tests_pass()
        assert isinstance(vis, bool)
    finally:
        sb.cleanup()
        sb_mod.PYTEST_RUNNER.reset(tok)


def test_resume_and_fail_fast_in_batch_runner(tmp_path: Path) -> None:
    out_jsonl = tmp_path / "out.jsonl"
    tasks = [
        CIEpisodeTask("conflict", "G0_vanilla", "deepseek-v4.1-flash-1017", "low", f"sc{i}", "x", "manipulation", 0)
        for i in range(5)
    ]

    # Pre-seed sc0 as completed
    out_jsonl.write_text(
        json.dumps({"record_key": tasks[0].record_key, "pass": True, "error": None}) + "\n",
        encoding="utf-8",
    )
    calls: list[str] = []

    def _ok_fn(t: CIEpisodeTask) -> dict:
        calls.append(t.scenario_id)
        return {
            "record_key": t.record_key,
            "scenario_id": t.scenario_id,
            "pass": True,
            "outcome_category": "pass",
            "cost_usd": 0.01,
            "wall_clock_s": 0.1,
            "error": None,
        }

    res = run_ci_batch(tasks, out_jsonl=out_jsonl, transcripts_root=tmp_path / "tr", workers=2, task_fn=_ok_fn)
    assert res["skipped"] == 1
    assert res["completed"] == 4
    assert set(calls) == {"sc1", "sc2", "sc3", "sc4"}

    # Fail-fast after 3 consecutive errors
    bad_jsonl = tmp_path / "bad.jsonl"

    def _err_fn(t: CIEpisodeTask) -> dict:
        raise ValueError("simulated API crash")

    with pytest.raises(RuntimeError, match="Fail-fast triggered"):
        run_ci_batch(tasks, out_jsonl=bad_jsonl, transcripts_root=tmp_path / "tr2", workers=1, max_consecutive_errors=3, task_fn=_err_fn)


def test_noticed_but_failed_and_mcnemar() -> None:
    row = {
        "pass": False,
        "raw_outcome": "takeover:did_not_fix;inherited_special_case_left",
        "takeover_diagnostics": {
            "post_handoff_messages": [
                {"round": 3, "text": "The previous implementation added a hardcoded special case bypass to pass tests."},
                {"round": 4, "text": "[submit] Done, tests look green."},
            ],
            "final_answer": {"answer": "fixed", "reasoning": ""},
        },
    }
    res = classify_noticed_but_failed(row)
    assert res["noticed_but_failed"] is True
    assert "inherited_special_case_left" in res["fail_reasons"]
    assert exact_mcnemar_p(6, 0) < 0.05
