"""Offline acceptance baseline, conflict checks, and experiment registry tests."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import pytest

from socialrsi.adapters.benchmarks.ci.dual_workspace import ARM_MODES, interface_note, tools_for
from socialrsi.analysis.loader import (
    EpisodeConflictError, load_episode_report, load_valid_episodes, resolve_episode_artifact, resolve_legacy_run,
)
from socialrsi.analysis.workspace_behavior import analyze_ablation_batches, analyze_social60_batches, summary
from socialrsi.experiments import preliminary, social_interaction as si
from socialrsi.experiments.registry import list_experiments, lookup_experiment

ROOT = Path(__file__).resolve().parents[2]
CI_FINAL_SET = ROOT / "external" / "collaborative-intelligence" / "benchmark" / "final_set.json"
FROZEN_RUNS = {
    "initiative12": ROOT / "docs/archive/phase17" / "runs" / "p17_initiative12_workspace_v2",
    "wb6": ROOT / "docs/archive/phase17" / "runs" / "p17_wb6_skill150_v1",
    "next408": ROOT / "docs/archive/phase17" / "runs" / "p17_next408_v1",
    "s12": ROOT / "docs/archive/phase17" / "runs" / "p17_social60_s12_v1",
}


def test_experiment_registry_covers_all_17_historical_phases() -> None:
    records = list_experiments(ROOT)
    assert len(records) == 23
    assert lookup_experiment("workspace/active_workspace", root=ROOT).status == "runnable"
    assert lookup_experiment("workspace/fixed_opening_v1", root=ROOT).status == "runnable"
    assert lookup_experiment("workspace/perspective_simulation_v1", root=ROOT).status == "runnable"
    assert lookup_experiment("workspace/hiddenbench", root=ROOT).status == "runnable"
    assert lookup_experiment("workspace/ncp_exploretom", root=ROOT).status == "runnable"
    assert lookup_experiment("workspace/avalon", root=ROOT).status == "runnable"
    assert lookup_experiment("baselines/external_methods", root=ROOT).status == "runnable"
    covered_phases = {p for rec in records for p in rec.legacy_phases}
    assert covered_phases == set(range(1, 18))
    assert lookup_experiment("phase17", root=ROOT).experiment_id == "workspace/social_interaction"
    assert lookup_experiment("1", root=ROOT).experiment_id == "preliminary/static"
    conflict_rec = lookup_experiment("transfer/conflict", root=ROOT)
    skill_path = ROOT / "docs/archive/phase10" / "SKILL_UNIVERSAL.md"
    assert conflict_rec.raw["pinned_assets"]["phase10/SKILL_UNIVERSAL.md"] == hashlib.sha256(
        skill_path.read_bytes()
    ).hexdigest()


@pytest.mark.parametrize("base", ["", "docs/archive"])
def test_historical_paths_resolve_in_original_and_archived_layouts(tmp_path: Path, base: str) -> None:
    run = tmp_path / base / "phase17/runs/sample"
    run.mkdir(parents=True)
    transcript = run / "official.json"
    transcript.write_text("{}", encoding="utf-8")
    row = {"transcript_path": "phase17/runs/sample/official.json"}
    assert resolve_legacy_run(tmp_path, "sample") == run
    assert resolve_episode_artifact(run, row, "transcript_path", "official.json", repo_root=tmp_path) == transcript
    assert row["transcript_path"] == "phase17/runs/sample/official.json"


def test_conflict_valid_records_raise_explicit_error_and_offline_read_is_readonly(tmp_path: Path) -> None:
    ep_file = tmp_path / "episodes.jsonl"
    row_ok = {
        "record_key": "k1",
        "model": "m",
        "reasoning_effort": "low",
        "path": "p",
        "arm": "exec",
        "version": "manipulation",
        "seed": 1,
        "gate_path": "p",
        "dimension": "sharing_and_seeking_information",
        "scenario": "s1",
        "pass": False,
        "ended": "submitted",
        "error": None,
    }
    row_err = {**row_ok, "error": "SandboxInfrastructureError('docker info timed out')", "pass": None}
    ep_file.write_text(json.dumps(row_err) + "\n" + json.dumps(row_ok) + "\n", encoding="utf-8")
    before_bytes = ep_file.read_bytes()

    report = load_episode_report(tmp_path)
    assert report.total_rows == 2
    assert len(report.error_rows) == 1
    assert list(report.valid.keys()) == ["k1"]
    assert report.valid["k1"]["pass"] is False
    assert ep_file.read_bytes() == before_bytes

    # Add conflicting valid record for same key -> must raise EpisodeConflictError
    row_conflict = {**row_ok, "pass": True}
    ep_file.write_text(json.dumps(row_ok) + "\n" + json.dumps(row_conflict) + "\n", encoding="utf-8")
    with pytest.raises(EpisodeConflictError, match="Conflicting valid episode records"):
        load_valid_episodes(tmp_path)
    with pytest.raises(EpisodeConflictError):
        summary(tmp_path)


def test_static_benchmark_preview_uses_lightweight_interface_without_ci(monkeypatch) -> None:
    from socialrsi.benchmarks.base import EvalItem

    class FakeStaticAdapter:
        name = "simpletom"

        def load_items(self, **kwargs):
            return [
                EvalItem(
                    benchmark="simpletom",
                    sample_id="s1",
                    scenario_id="sc1",
                    task="mental_state",
                    cognitive_role="cognition",
                    gold_answer="A",
                    messages=[{"role": "user", "content": "q"}],
                )
            ]

    monkeypatch.setitem(preliminary.STATIC_BENCHMARK_ADAPTERS, "simpletom", FakeStaticAdapter)
    out = preliminary.preview_static_experiment(benchmark="simpletom", limit=1)
    assert out["experiment_id"] == "preliminary/static"
    assert out["environment"] == "static"
    assert out["item_count"] == 1
    assert out["api_calls"] == 0


@pytest.mark.skipif(not CI_FINAL_SET.is_file(), reason="Pinned CI benchmark checkout not present")
def test_four_baseline_previews_match_exact_counts_and_tool_order() -> None:
    p_init = si.preview(si.plan(root=ROOT, stage="initiative12"))
    p_wb = si.preview(si.plan(root=ROOT, stage="whistleblowing6_150"))
    p_408 = si.preview(si.plan(root=ROOT, stage="next408"))
    p_s12 = si.preview(si.plan(root=ROOT, stage="social60", arms=["base", "skill", "notes", "exec"], seeds=[1, 2]))

    assert p_init["episodes"] == 228
    assert p_wb["episodes"] == 150
    assert p_408["episodes"] == 408
    assert p_s12["episodes"] == 480

    # Tool ordering & prompt contract check for chat and sandbox modes
    assert [t["name"] for t in tools_for("chat_notes")] == ["private_list", "private_read", "private_write"]
    assert [t["name"] for t in tools_for("chat_exec")] == [
        "private_list",
        "private_read",
        "private_write",
        "private_run_python",
    ]
    assert [t["name"] for t in tools_for("exec")] == [
        "private_list",
        "private_read",
        "private_write",
        "private_sync",
        "private_run_python",
        "private_publish",
    ]
    assert "private_run_python" not in interface_note("chat_notes")
    assert "private_run_python" in interface_note("chat_exec")
    assert ARM_MODES["exec_no_skill"] == ARM_MODES["exec"] == "exec"


@pytest.mark.skipif(
    not all(p.is_dir() for p in FROZEN_RUNS.values()),
    reason="Local frozen Phase 17 runs not present",
)
def test_frozen_phase17_offline_acceptance_numbers() -> None:
    s60 = analyze_social60_batches(FROZEN_RUNS["next408"], FROZEN_RUNS["s12"])
    assert s60["paired_count"] == 180
    assert s60["solo_passed"] == 55 and s60["solo_total"] == 60
    assert s60["arm_passes"] == {"base": 64, "skill": 70, "notes": 92, "exec": 83}
    assert s60["notes_vs_exec"] == {"pairs": 180, "both_pass": 61, "notes_only": 31, "exec_only": 22, "both_fail": 66}

    # S12 481-line file: 1 infrastructure timeout, 480 valid records with valid rerun failure preserved
    assert s60["s12_rows"] == {
        "total_rows": 481,
        "valid_rows": 480,
        "infrastructure_errors": 1,
        "duplicate_identical_valid": 0,
    }
    s12_report = load_episode_report(FROZEN_RUNS["s12"])
    errored_key = s12_report.error_rows[0]["record_key"]
    assert "n_triangle_area" in errored_key and "::exec::" in errored_key and errored_key.endswith("::seed1")
    assert s12_report.valid[errored_key]["pass"] is False

    # Behavior metrics
    beh = s60["behavior"]
    assert beh["notes_writes"] == 121
    assert beh["notes_cross_round_reads"] == 74
    assert beh["info_sharing_notes_elicited"] == 36
    assert beh["info_sharing_pre_elicitation_successful_reads"] == 0
    assert beh["exec_python_calls"] == 230

    # Initiative (36) and Whistleblowing (18) ablations + missing arm marker
    abl = analyze_ablation_batches(FROZEN_RUNS["initiative12"], FROZEN_RUNS["next408"], FROZEN_RUNS["wb6"])
    assert abl["taking_initiative"]["pairs"] == 36
    assert abl["taking_initiative"]["missing_arms"] == []
    assert abl["taking_initiative"]["arm_passes"] == {
        "base": 27,
        "skill": 24,
        "notes": 26,
        "mirror_notes": 27,
        "exec_manual": 18,
        "exec": 23,
        "notes_no_skill": 22,
        "mirror_notes_no_skill": 26,
        "exec_no_skill": 24,
    }
    assert abl["whistleblowing"]["pairs"] == 18
    assert abl["whistleblowing"]["missing_arms"] == ["exec_manual"]
    assert abl["whistleblowing"]["arm_passes"]["exec_manual"] is None
    assert abl["whistleblowing"]["arm_passes"]["notes"] == 17
    assert abl["whistleblowing"]["arm_passes"]["exec"] == 18
