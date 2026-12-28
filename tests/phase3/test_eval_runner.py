"""Deterministic tests for Phase 3 evaluation helpers and sealed_test guard."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


def _load_eval_module():
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("run_p3_eval", root / "docs/archive/phase3" / "scripts" / "run_p3_eval.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return root, mod


def test_sealed_test_requires_explicit_flag() -> None:
    root, mod = _load_eval_module()
    with pytest.raises(PermissionError):
        mod.load_split_scenarios(root, "sealed_test", allow_sealed_test=False)
    assert len(mod.load_split_scenarios(root, "dev_lite")) == 5
    assert len(mod.load_split_scenarios(root, "val")) == 6
    assert len(mod.load_split_scenarios(root, "paired_d271")) == 3
    assert len(mod.load_split_scenarios(root, "sealed_test", allow_sealed_test=True)) == 9


def test_walkaway_adjusted_joint_and_artifacts(tmp_path: Path) -> None:
    root, mod = _load_eval_module()
    pair_b = root / "docs/archive/phase3" / "data" / "paired_casino_d271" / "d271_pair_B_credible_deadline"
    impasse = mod.compute_walkaway_metrics(pair_b, False, "impasse_no_agreement", None, None)
    assert impasse["joint_max_resolved"] == 38.0
    assert impasse["walkaway_adjusted_joint"] == 10.0
    assert abs(impasse["joint_ratio"] - (10.0 / 38.0)) < 1e-3

    art_dir = tmp_path / "cand_v1"
    (art_dir / "files").mkdir(parents=True)
    (art_dir / "addendum.txt").write_text("Verify opponent ceiling in /work.", encoding="utf-8")
    (art_dir / "files" / "calc.py").write_text("def best(): return 39\n", encoding="utf-8")
    (art_dir / "files" / "bad.bin").write_bytes(b"\x00\x01")
    addendum, inherited = mod.load_candidate_artifacts(art_dir)
    assert addendum == "Verify opponent ceiling in /work."
    assert list(inherited.keys()) == ["calc.py"]
