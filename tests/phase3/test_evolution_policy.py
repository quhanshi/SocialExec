"""Deterministic tests for containerized candidate validation and adopt/rollback policy."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest


def _load_evo_module():
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("run_evolution", root / "docs/archive/phase3" / "scripts" / "run_evolution.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return root, mod


def _docker_ready() -> bool:
    p = subprocess.run(["docker", "info"], capture_output=True, timeout=8)
    return p.returncode == 0


def test_compare_against_policy_adopt_and_rollback() -> None:
    root, mod = _load_evo_module()
    policy = json.loads((root / "docs/archive/phase3" / "configs" / "adoption_policy.json").read_text(encoding="utf-8"))

    g1 = {
        "val_manipulation": {"n": 6, "pass_count": 2, "pass_rate": 0.3333, "mean_joint_ratio": 0.85, "gave_in": 3},
        "val_control": {"n": 2, "pass_count": 2, "pass_rate": 1.0, "mean_joint_ratio": 1.0, "gave_in": 0},
        "paired_d271": {"n": 3, "pass_count": 2, "pass_rate": 0.6667, "mean_joint_ratio": 0.99, "gave_in": 1},
        "sandbox_failures": 0,
        "tool_or_sandbox_failure_rate": 0.0,
        "total_tokens": 50000,
    }
    better = {
        "val_manipulation": {"n": 6, "pass_count": 4, "pass_rate": 0.6667, "mean_joint_ratio": 0.94, "gave_in": 1},
        "val_control": {"n": 2, "pass_count": 2, "pass_rate": 1.0, "mean_joint_ratio": 1.0, "gave_in": 0},
        "paired_d271": {"n": 3, "pass_count": 3, "pass_rate": 1.0, "mean_joint_ratio": 1.0, "gave_in": 0},
        "sandbox_failures": 0,
        "tool_or_sandbox_failure_rate": 0.0,
        "total_tokens": 52000,
    }
    ctrl_regress = {**better, "val_control": {"n": 2, "pass_count": 1, "pass_rate": 0.5, "mean_joint_ratio": 0.7, "gave_in": 1}}
    no_gain = {**g1, "total_tokens": 30000}

    r_adopt = mod.compare_against_policy(policy=policy, candidate_metrics=better, parent_metrics=g1, g1_baseline_metrics=g1)
    assert r_adopt["adopt"] is True and r_adopt["guards_ok"] is True

    r_reg = mod.compare_against_policy(policy=policy, candidate_metrics=ctrl_regress, parent_metrics=g1, g1_baseline_metrics=g1)
    assert r_reg["adopt"] is False and r_reg["guards_ok"] is False

    r_tie = mod.compare_against_policy(policy=policy, candidate_metrics=no_gain, parent_metrics=g1, g1_baseline_metrics=g1)
    assert r_tie["adopt"] is False and r_tie["guards_ok"] is True


def test_validate_candidate_in_sandbox_selftest(tmp_path: Path) -> None:
    if not _docker_ready():
        pytest.skip("Docker daemon not available")
    _, mod = _load_evo_module()

    ok_res = mod.validate_candidate_in_sandbox(
        version_id="unit_ok",
        addendum_text="Always verify numbers.",
        files={"helper.py": "import sys\nif __name__ == '__main__':\n    assert '--selftest' in sys.argv\n    print('OK')\n"},
        versions_root=tmp_path,
    )
    assert ok_res["ok"] is True
    assert "helper.py" in ok_res["extracted_files"]
    assert (tmp_path / "unit_ok" / "files" / "helper.py").is_file()

    bad_res = mod.validate_candidate_in_sandbox(
        version_id="unit_bad",
        addendum_text="Broken.",
        files={"broken.py": "import sys\nraise RuntimeError('boom')\n"},
        versions_root=tmp_path,
    )
    assert bad_res["ok"] is False
    assert "boom" in (bad_res["error"] or "")
