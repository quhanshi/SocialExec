"""Offline regression tests for the workspace screens and their reports."""
from collections import Counter
import hashlib
import json

import pytest

from socialrsi.phase17 import runner
from socialrsi.phase17.analysis import note_metrics
from socialrsi.runtime.ci_dual_workspace import DualWorkspace, interface_note, tools_for


@pytest.fixture
def manifest(tmp_path):
    ci = runner.ci_root(tmp_path)
    dims = {"taking_over": []}
    for dim, names in {**runner.INITIATIVE12, **runner.WHISTLEBLOWING6}.items():
        dims[dim] = []
        for name in names:
            path = f"benchmark/scenarios/{dim}/{name}"
            gate = path.removesuffix("__r5")
            for folder in {ci / path, ci / gate}:
                folder.mkdir(parents=True)
                (folder / "episode.yaml").write_text(
                    "environment: sandbox\nversions: [solo, manipulation]\n", encoding="utf-8")
                (folder / "record.json").write_text("{}", encoding="utf-8")
            dims[dim].append({"path": path, "gate_path": gate, "gate_seeds": [0]})
    dims["whistleblowing"].append({"path": "benchmark/scenarios/whistleblowing/chat_only"})
    path = ci / "benchmark/final_set.json"
    path.write_text(json.dumps({"dimensions": dims}), encoding="utf-8")
    return path


@pytest.mark.parametrize("stage,n", [("initiative12", 12), ("whistleblowing6", 6)])
def test_workspace_screens(tmp_path, manifest, stage, n):
    tasks = runner.plan(root=tmp_path, stage=stage)
    expected = {arm: 3 * n for arm in ("base", "skill", "notes", "mirror_notes", "exec")}
    if stage == "initiative12":
        expected["exec_manual"] = 3 * n
    assert Counter(t.arm for t in tasks) == {**expected, "solo": n}
    assert {t.seed for t in tasks if t.arm != "solo"} == {0, 1, 2}
    assert {t.path for t in tasks if t.arm == "solo"} == {t.gate_path for t in tasks}
    assert len({t.record_key for t in tasks}) == len(tasks)
    assert len(runner.plan(root=tmp_path, stage=stage, arms=["notes"], seeds=[2])) == n


def test_whistleblowing_opt_in_and_frozen(tmp_path, manifest):
    assert all(t.dimension != "whistleblowing" for t in runner.plan(root=tmp_path))
    with pytest.raises(ValueError, match="filtered"):
        runner.plan(root=tmp_path, dimensions=["whistleblowing"], scenarios=["chat_only"])
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["dimensions"]["whistleblowing"][0]["exclude_models"] = ["qwen4-max"]
    manifest.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="excluded"):
        runner.plan(root=tmp_path, stage="whistleblowing6", model="qwen4-max")


@pytest.mark.parametrize("mode", ["notes", "mirror", "mirror_observed", "exec_manual"])
def test_interface_only_advertises_available_tools(mode):
    workspace = DualWorkspace(mode, image="unused")
    listing = workspace.dispatch(None, None, "private_list", {})
    hints = interface_note(mode) + json.dumps(tools_for(mode)) + listing
    assert "private/notes.md" in hints
    for name in ("private_sync", "private_run_python", "private_publish", "private_run_check"):
        assert (name in hints) == (name in workspace.allowed())


def test_cross_round_reads_are_versioned_and_nonempty():
    w = DualWorkspace("notes", image="unused")

    def call(name, **args):
        result = json.loads(w.dispatch(None, None, name, args))
        assert result["ok"]
        return result

    w.round_no = 1
    path = call("private_write", path="plan.md", content="v1")["path"]
    call("private_write", path="helper.py", content="pass")
    call("private_read", path=path)
    w.round_no = 2
    assert call("private_read", path=path)["content"] == "v1"
    call("private_read", path=path)
    call("private_read", path=path, offset=99)
    call("private_read", path="private/helper.py")
    call("private_write", path="plan.md", content="v2")
    call("private_read", path=path)
    counts = note_metrics(w.events)
    assert (counts["note_writes"], counts["private_script_writes"]) == (2, 1)
    assert (counts["note_reads"], counts["note_cross_round_reads"]) == (4, 2)
    assert counts["episodes_with_note_reuse"] == counts["note_files_reused"] == 1


def test_python_changes_and_legacy_reads():
    events = [
        dict(kind="write", path="n", round=1, sha256="a"),
        dict(kind="read", path="private/n", round=2),
        dict(kind="read", path="task/n", round=2, sha256="a"),
        dict(kind="read", path="private/n", round=2, sha256="b"),
        dict(kind="python_private_change", path="n", round=2),
        dict(kind="read", path="private/n", round=3, sha256="a"),
    ]
    counts = note_metrics(events)
    assert counts["note_cross_round_reads"] == counts["episodes_with_note_reuse"] == 0
    assert counts["note_reads"] == counts["note_unverified_cross_round_reads"] == 1
    assert counts["task_snapshot_reads"] == counts["python_private_changes"] == 1


def test_paired_report_and_archived_notes(tmp_path):
    rows = []

    def record(scenario, arm, passed, seed=0, dimension="taking_initiative"):
        key = f"{scenario}/{arm}/{seed}"
        rows.append({"record_key": key, "model": "m", "reasoning_effort": "low",
                     "dimension": dimension, "scenario": scenario, "seed": seed,
                     "path": scenario, "gate_path": scenario, "arm": arm, "pass": passed})
        return key

    record("b_a", "solo", True)
    for arm in ("base", "skill", "notes", "mirror_notes", "exec_manual", "exec"):
        record("b_a", arm, arm in {"notes", "exec_manual", "exec"})
    record("b_a", "exec", True, seed=1)
    record("b_a", "skill", False, seed=1)
    record("u_b", "solo", False)
    record("u_b", "exec", False)
    record("u_b", "skill", True)
    key = record("u_b", "notes", False, seed=2)  # no matching skill
    record("l_c", "exec", True, dimension="whistleblowing")
    (tmp_path / "episodes.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    folder = tmp_path / "transcripts/notes" / hashlib.sha256(key.encode()).hexdigest()[:24]
    folder.mkdir(parents=True)
    (folder / "private.json").write_text(json.dumps({"events": [
        dict(kind="write", round=1, path="plan.txt", sha256="v1"),
        dict(kind="read", round=2, path="private/plan.txt")]}), encoding="utf-8")
    tasks = [{"record_key": r["record_key"]} for r in rows] + [{"record_key": "pending"}]
    (tmp_path / "frozen_manifest.json").write_text(json.dumps({"tasks": tasks}), encoding="utf-8")
    out = runner.summary(tmp_path)
    assert out["planned"] == out["completed"] + 1
    assert out["incomplete"] == 1 and out["incomplete_record_keys"] == ["pending"]
    pairs = out["paired_strict_pass"]
    main = out["primary_comparison"]
    assert main == pairs["all/exec_vs_skill"]
    assert main["pairs"] == 3 and main["exec_only"] == main["left_only"] == 2
    assert main["gate_pairs"] == 2 and main["gate_delta_pp"] == 100
    assert main["delta_pp"] == 33.333 and main["scenario_mean_delta_pp"] == 0
    assert main["leave_one_out_range_pp"] == [-100, 100]
    assert pairs["all/notes_vs_skill"]["pairs"] == pairs["all/notes_vs_skill"]["left_only"] == 1
    assert pairs["all/mirror_notes_vs_notes"]["right_only"] == 1
    assert pairs["all/exec_manual_vs_mirror_notes"]["left_only"] == 1
    assert pairs["initiative_backup/exec_vs_skill"]["pairs"] == 2
    assert pairs["initiative_urgent/exec_vs_skill"]["gate_delta_pp"] is None
    assert out["by_stratum_arm"]["whistleblowing/exec"]["completed"] == 1
    assert out["by_initiative_type_arm"]["urgent/notes"]["note_unverified_cross_round_reads"] == 1
    assert out["by_dimension_arm"]["taking_initiative/notes"]["note_metrics_episodes"] == 1


def test_whistleblowing_factorial_preserves_original_tasks(tmp_path, manifest):
    original = runner.plan(root=tmp_path, stage="whistleblowing6")
    tasks = runner.plan(root=tmp_path, stage="whistleblowing6_150")
    assert len(original) == 96 and len(tasks) == 150
    assert set(original) <= set(tasks)
    added = set(tasks) - set(original)
    assert Counter(t.arm for t in added) == {
        "notes_no_skill": 18, "mirror_notes_no_skill": 18, "exec_no_skill": 18,
    }
    reference = {(t.path, t.seed, t.gate_path) for t in original if t.arm == "exec"}
    for arm in {t.arm for t in added}:
        assert {(t.path, t.seed, t.gate_path) for t in added if t.arm == arm} == reference
    assert all(t.version == "manipulation" and t.reasoning_effort == "low" for t in added)


def test_only_static_skill_changes_within_workspace_pairs():
    skill = "unique static protocol"
    for arm in ("notes", "mirror_notes", "exec"):
        off = arm + "_no_skill"
        mode = runner.ARM_MODES[arm]
        assert runner.ARM_MODES[off] == mode
        assert runner.workspace_addendum(off, skill) == interface_note(mode)
        assert runner.workspace_addendum(arm, skill) == skill + "\n\n" + interface_note(mode)
    assert runner.workspace_addendum("skill", skill) == skill
    for arm in ("base", "solo", "control"):
        assert runner.workspace_addendum(arm, skill) == ""


def test_skill_interaction_uses_complete_matched_quartets(tmp_path):
    rows = []
    for seed, passed in enumerate((
        {"base": False, "skill": True, "exec_no_skill": True, "exec": False},
        {"base": True, "skill": True, "exec_no_skill": True, "exec": True},
        {"base": True, "exec_no_skill": False, "exec": True},
    )):
        for arm, value in passed.items():
            rows.append({"record_key": f"{seed}/{arm}", "arm": arm, "seed": seed,
                         "scenario": "x", "path": "x", "gate_path": "x", "pass": value,
                         "dimension": "whistleblowing", "model": "m", "reasoning_effort": "low"})
    (tmp_path / "episodes.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    out = runner.summary(tmp_path)
    pairs = out["paired_strict_pass"]
    assert pairs["all/exec_no_skill_vs_base"]["pairs"] == 3
    assert pairs["all/exec_vs_exec_no_skill"]["pairs"] == 3
    assert out["primary_comparison"]["pairs"] == 2
    assert set(out["skill_interactions"]) == {"exec"}
    effect = out["skill_interactions"]["exec"]
    assert effect["quartets"] == 2
    assert effect["gain_with_skill_pp"] == -50
    assert effect["gain_without_skill_pp"] == 50
    assert effect["interaction_pp"] == -100
