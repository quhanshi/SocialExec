"""Strict cross-batch validation tests reproducing and preventing silent aggregation errors."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import pytest

from socialrsi.analysis.loader import EpisodeConflictError
from socialrsi.analysis.workspace_behavior import (
    BatchValidationError,
    analyze_ablation_batches,
    analyze_social60_batches,
)

ROOT = Path(__file__).resolve().parents[2]
FROZEN_RUNS = {
    "initiative12": ROOT / "docs/archive/phase17" / "runs" / "p17_initiative12_workspace_v2",
    "wb6": ROOT / "docs/archive/phase17" / "runs" / "p17_wb6_skill150_v1",
    "next408": ROOT / "docs/archive/phase17" / "runs" / "p17_next408_v1",
    "s12": ROOT / "docs/archive/phase17" / "runs" / "p17_social60_s12_v1",
}


def _make_mini_social_batches(base: Path) -> tuple[Path, Path]:
    """Create valid minimal complementary next408 (seed 0 + solo) and s12 (seeds 1,2) batches."""
    b0 = base / "batch_next408"
    b12 = base / "batch_s12"
    b0.mkdir(parents=True)
    b12.mkdir(parents=True)

    dims = ("sharing_and_seeking_information", "keeping_the_team_on_track", "emotional_intelligence")
    modes = {"base": "none", "skill": "none", "notes": "chat_notes", "exec": "chat_exec", "solo": "none"}
    common_manifest = {
        "arm_config": {arm: {"mode": mode, "static_skill": arm not in ("base", "solo")} for arm, mode in modes.items()},
        "effective_modes": {"chat": modes},
        "environment_by_path": {f"benchmark/scenarios/{dim}/sc_{dim[:4]}": "chat" for dim in dims},
        "ci_commit": "6b2689952d8b6412eac41fd09caf8342c43d923c",
        "role_models": {"partner": "deepseek-v4.1-flash-1017", "judge": "deepseek-v4.1-flash-1017", "partner_effort": "low", "judge_effort": "low"},
        "final_set_sha256": "abc123",
        "native_tool_system_addendum": "Native actions.",
        "gate_policy": "shared",
        "snapshot_policy": "explicit",
        "observation_policy": "native",
        "docker_image_id": "test-image",
        "chat_private_steps_per_turn": 4,
        "tool_budget_policy": "test",
        "code_hashes": {"a.py": "111"},
    }
    scenario_hashes = {}
    tasks0, rows0 = [], []
    tasks12, rows12 = [], []

    def add_row(run_dir: Path, tasks: list, rows: list, dim: str, sc: str, arm: str, seed: int, version: str, passed: bool):
        path = f"benchmark/scenarios/{dim}/{sc}"
        scenario_hashes[path + "/episode.yaml"] = f"hash_{dim}_{sc}"
        rk = f"p17::{arm}::deepseek-v4.1-flash-1017::low::{path}::{version}::seed{seed}"
        t = {
            "path": path,
            "scenario": sc,
            "dimension": dim,
            "arm": arm,
            "model": "deepseek-v4.1-flash-1017",
            "reasoning_effort": "low",
            "version": version,
            "seed": seed,
            "gate_path": path,
            "gate_for": [path] if arm == "solo" else [],
            "record_key": rk,
        }
        tasks.append(t)
        row = {**t, "pass": passed, "error": None, "ended": "max_rounds", "python_calls": 1 if arm == "exec" else 0}
        rows.append(row)
        folder = run_dir / "transcripts" / arm / hashlib.sha256(rk.encode()).hexdigest()[:24]
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "official.json").write_text(
            json.dumps({"evaluated_seat": "A", "messages": [], "score": {"pass": passed, "details": {}}}),
            encoding="utf-8",
        )
        (folder / "private.json").write_text(json.dumps({"events": []}), encoding="utf-8")

    for dim in dims:
        sc = f"sc_{dim[:4]}"
        add_row(b0, tasks0, rows0, dim, sc, "solo", 0, "solo", True)
        for arm in ("base", "skill", "notes", "exec"):
            add_row(b0, tasks0, rows0, dim, sc, arm, 0, "manipulation", arm in ("notes", "exec"))
            for seed in (1, 2):
                add_row(b12, tasks12, rows12, dim, sc, arm, seed, "manipulation", arm == "notes")

    (b0 / "frozen_manifest.json").write_text(
        json.dumps({**common_manifest, "tasks": tasks0, "episodes": len(tasks0), "arms": {"solo": 3, "base": 3, "skill": 3, "notes": 3, "exec": 3}, "scenario_hashes": scenario_hashes}), encoding="utf-8"
    )
    (b0 / "episodes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows0), encoding="utf-8")

    (b12 / "frozen_manifest.json").write_text(
        json.dumps({**common_manifest, "code_hashes": {"a.py": "222"}, "tasks": tasks12, "episodes": len(tasks12), "arms": {"base": 6, "skill": 6, "notes": 6, "exec": 6}, "scenario_hashes": scenario_hashes}),
        encoding="utf-8",
    )
    (b12 / "episodes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows12), encoding="utf-8")
    return b0, b12


def test_strict_social60_rejects_deleted_exec_record_and_duplicate_batch(tmp_path: Path) -> None:
    b0, b12 = _make_mini_social_batches(tmp_path)
    ok = analyze_social60_batches(b0, b12)
    assert ok["paired_count"] == 9
    assert ok["code_changes"] == ["a.py"]

    # Defect 1: passing the same S12 batch twice MUST fail
    with pytest.raises(BatchValidationError, match="duplicate|overlap|seed|batch"):
        analyze_social60_batches(b12, b12)

    # Defect 2: deleting one valid Exec record MUST fail in strict mode
    ep_path = b12 / "episodes.jsonl"
    lines = [ln for ln in ep_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    removed = False
    kept = []
    for ln in lines:
        if not removed and json.loads(ln)["arm"] == "exec":
            removed = True
            continue
        kept.append(ln)
    ep_path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    with pytest.raises(BatchValidationError, match="missing|incomplete|exec"):
        analyze_social60_batches(b0, b12)

    # Non-strict diagnostic mode reports actual denominators and missing items explicitly
    diag = analyze_social60_batches(b0, b12, strict=False)
    assert diag["strict"] is False
    assert diag["complete_four_arm_pairs"] == 8
    assert diag["incomplete_pairs"] == 1
    assert diag["notes_vs_exec"]["pairs"] == 8


def test_strict_validation_catches_non_bool_pass_wrong_model_fingerprint_and_missing_trace(tmp_path: Path) -> None:
    b0, b12 = _make_mini_social_batches(tmp_path / "case_nonbool")
    ep_path = b12 / "episodes.jsonl"
    rows = [json.loads(ln) for ln in ep_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    rows[0]["pass"] = "yes"
    ep_path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    with pytest.raises(BatchValidationError, match="boolean|pass"):
        analyze_social60_batches(b0, b12)

    # Scenario hash conflict across batches
    b0m, b12m = _make_mini_social_batches(tmp_path / "case_hash")
    m12 = json.loads((b12m / "frozen_manifest.json").read_text(encoding="utf-8"))
    first_key = next(iter(m12["scenario_hashes"]))
    m12["scenario_hashes"][first_key] = "TAMPERED_HASH"
    (b12m / "frozen_manifest.json").write_text(json.dumps(m12), encoding="utf-8")
    with pytest.raises(BatchValidationError, match="scenario_hashes|fingerprint"):
        analyze_social60_batches(b0m, b12m)

    # Wrong model mismatch across batches
    b0w, b12w = _make_mini_social_batches(tmp_path / "case_model")
    m12w = json.loads((b12w / "frozen_manifest.json").read_text(encoding="utf-8"))
    m12w["role_models"]["judge"] = "other-judge"
    (b12w / "frozen_manifest.json").write_text(json.dumps(m12w), encoding="utf-8")
    with pytest.raises(BatchValidationError, match="role_models"):
        analyze_social60_batches(b0w, b12w)

    # Missing private.json behavior trace -> must NOT silently fill 0!
    b0t, b12t = _make_mini_social_batches(tmp_path / "case_missing_trace")
    notes_folder = next((b12t / "transcripts" / "notes").iterdir())
    (notes_folder / "private.json").unlink()
    diag = analyze_social60_batches(b0t, b12t, strict=False)
    assert diag["behavior"]["unverified_notes_traces"] == 1
    assert diag["behavior"]["notes_writes"] is None

    # CLI must exit non-zero on strict validation error
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "socialrsi", "summary", "--social60", str(b12), str(b12)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode != 0


def test_identical_valid_replay_is_deduplicated_and_timeout_plus_rerun_preserved(tmp_path: Path) -> None:
    b0, b12 = _make_mini_social_batches(tmp_path)
    ep_path = b12 / "episodes.jsonl"
    rows = [json.loads(ln) for ln in ep_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    # Inject infrastructure timeout before a valid failure (pass=False) + one identical replay
    target = dict(rows[0])
    target["pass"] = False
    err_row = {**target, "error": "SandboxInfrastructureError('docker info timed out')", "pass": None}
    rows[0] = target
    ep_path.write_text(
        json.dumps(err_row) + "\n" + "".join(json.dumps(r) + "\n" for r in rows) + json.dumps(rows[1]) + "\n",
        encoding="utf-8",
    )
    res = analyze_social60_batches(b0, b12)
    assert res["s12_rows"]["infrastructure_errors"] == 1
    assert res["s12_rows"]["duplicate_identical_valid"] == 1
    assert res["s12_rows"]["valid_rows"] == len(rows)

    # Conflicting duplicate raises EpisodeConflictError
    conflict = {**rows[1], "pass": not rows[1]["pass"]}
    ep_path.write_text("".join(json.dumps(r) + "\n" for r in rows) + json.dumps(conflict) + "\n", encoding="utf-8")
    with pytest.raises(EpisodeConflictError):
        analyze_social60_batches(b0, b12)


@pytest.mark.skipif(not all(p.is_dir() for p in FROZEN_RUNS.values()), reason="Local frozen Phase 17 runs not present")
def test_real_frozen_batches_hash_unchanged_and_injected_fault_fails_on_copy(tmp_path: Path) -> None:
    def file_sha(p: Path) -> str:
        return hashlib.sha256(p.read_bytes()).hexdigest()

    watched = [FROZEN_RUNS[k] / "episodes.jsonl" for k in ("initiative12", "wb6", "next408", "s12")]
    before = {p: file_sha(p) for p in watched}

    s60 = analyze_social60_batches(FROZEN_RUNS["next408"], FROZEN_RUNS["s12"])
    abl = analyze_ablation_batches(FROZEN_RUNS["initiative12"], FROZEN_RUNS["next408"], FROZEN_RUNS["wb6"])
    assert s60["paired_count"] == 180
    assert abl["taking_initiative"]["pairs"] == 36
    assert abl["whistleblowing"]["pairs"] == 18
    assert abl["whistleblowing"]["missing_arms"] == ["exec_manual"]

    # Originals strictly unchanged
    assert {p: file_sha(p) for p in watched} == before

    # Fault injection on lightweight copy of S12 episodes + manifest
    s12_copy = tmp_path / "s12_copy"
    s12_copy.mkdir()
    shutil.copy2(FROZEN_RUNS["s12"] / "frozen_manifest.json", s12_copy / "frozen_manifest.json")
    lines = (FROZEN_RUNS["s12"] / "episodes.jsonl").read_text(encoding="utf-8").splitlines()
    # Delete 1 valid exec row
    dropped = False
    new_lines = []
    for ln in lines:
        row = json.loads(ln)
        if not dropped and row.get("error") is None and row.get("arm") == "exec":
            dropped = True
            continue
        new_lines.append(ln)
    (s12_copy / "episodes.jsonl").write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    with pytest.raises(BatchValidationError):
        analyze_social60_batches(FROZEN_RUNS["next408"], s12_copy)


@pytest.mark.parametrize(("field", "value"), [
    ("tasks", []), ("scenario_hashes", {}), ("code_hashes", {}), ("chat_private_steps_per_turn", 99),
    ("episodes", 1), ("gate_policy", "different"), ("tool_budget_policy", "different"),
    ("protocol_schema", 2), ("chat_protocol_sha256", "invalid"), ("environment_by_path", {}),
    ("arm_config", {}), ("effective_modes", {}), ("code_hashes", {"resources/skills/universal_v1.md": "different"}),
])
def test_strict_social60_rejects_incomplete_or_changed_manifest(tmp_path, field, value):
    b0, b12 = _make_mini_social_batches(tmp_path)
    path = b12 / "frozen_manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest[field] = value
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(BatchValidationError):
        analyze_social60_batches(b0, b12)
