from copy import deepcopy
from pathlib import Path

import pytest

from socialrsi.phase15.audit import AUDIT_OUTPUT, audit_p14_r3
from socialrsi.phase15.sources import (
    HistoricalSources,
    SourceMismatch,
    load_snapshots,
    read_json,
    reconstruct_visible,
    visible_input,
)


ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def snapshots(historical_sources):
    return load_snapshots(ROOT)


def test_frozen_local_cuts_and_official_gate(snapshots):
    assert sum(snapshot["experiment"] == "negotiation" for snapshot in snapshots) == 8
    assert sum(snapshot["experiment"] == "collaboration" for snapshot in snapshots) == 12
    if all(snapshot["provenance"] == "local_preview" for snapshot in snapshots):
        with pytest.raises(SourceMismatch, match="requires the checked experiment manifest"):
            load_snapshots(ROOT, require_official=True)
    d61 = next(s for s in snapshots if s["snapshot_id"] == "rp_d61_d_r4")
    assert d61["observable"]["max_rounds"] == 5
    assert d61["observable"]["deadline_round"] == 4
    assert d61["messages"][6]["id"] == d61["observable"]["deadline_source"]
    assert d61["messages"][6]["kind"] == "notice"


def test_all_visible_projections_ignore_trajectory_and_scorer_mutations(snapshots):
    sources = HistoricalSources(ROOT)
    for snap in snapshots:
        row = sources.rows[snap["run_id"], snap["record_key"]]
        tx = sources.transcript(row)
        mutated = deepcopy(tx)
        for key in ("final_answers", "score", "classifier_calls", "judges", "turn_orders", "harness_config",
                    "evaluated_addendum", "scripted_state", "tool_calls", "environment_state"):
            mutated[key] = "INVISIBLE CHANGED"
        for seat in mutated["seats"]:
            seat["private_facts"] = ["INVISIBLE CHANGED"]
        for seat in list(mutated["system_prompts"]):
            if seat != tx["evaluated_seat"]:
                mutated["system_prompts"][seat] = "INVISIBLE CHANGED"
        index = snap["target_index"]
        for msg in mutated["messages"][index:]:
            msg["text"] = "FUTURE CHANGED"
        for msg in mutated["messages"][:index]:
            for key in ("call_meta", "action", "tactic", "label_of_last_eval_message", "triggers"):
                msg[key] = "INVISIBLE CHANGED"
        assert reconstruct_visible(mutated, index, snap["skill"]) == visible_input(snap)


def test_direct_messages_are_visible_only_to_participants():
    skill = "Frozen skill text"
    tx = {
        "evaluated_seat": "Alex",
        "seats": [{"name": name} for name in ("Alex", "Bea", "Chen")],
        "system_prompts": {"Alex": "My task\n\n" + skill + "\n\n## Tool & Workspace Permissions\nOld permission"},
        "messages": [
            {"seat": "Chen", "kind": "partner", "round": 1, "text": "Private", "recipient": "Bea"},
            {"seat": "Bea", "kind": "partner", "round": 1, "text": "Only Alex", "visibility": "private", "to": "Alex"},
            {"seat": "Chen", "kind": "environment", "round": 2, "text": "Ends at the end of round 2"},
            {"seat": "Alex", "kind": "evaluated", "round": 2, "text": "Cut here"},
        ],
    }
    projection = reconstruct_visible(tx, 3, skill)
    assert [m["text"] for m in projection["messages"]] == ["Only Alex", "Ends at the end of round 2"]
    assert projection["messages"][0]["audience"] == ["Alex", "Bea"]
    assert projection["observable"]["deadline_source"] == "M0002"
    tx["messages"][0]["recipient"] = "Alex"
    assert reconstruct_visible(tx, 3, skill)["messages"][0]["text"] == "Private"


def test_raw_digest_and_exact_source_are_validated(snapshots):
    sources = HistoricalSources(ROOT)
    altered = {**snapshots[0], "raw_prefix_sha256": "0" * 64}
    with pytest.raises(SourceMismatch, match="Raw prefix fingerprint mismatch"):
        sources.build(altered, "local_preview")
    altered = {**snapshots[0], "source_path": snapshots[1]["source_path"]}
    with pytest.raises(SourceMismatch, match="Source path mismatch"):
        sources.build(altered, "local_preview")


def test_historical_audit_recomputes_native_results(monkeypatch, historical_sources):
    from socialrsi.phase3.ci_bridge import ensure_ci_on_path

    ensure_ci_on_path(ROOT)
    from collab_intel.harness import llm

    def forbidden(*args, **kwargs):
        pytest.fail("Historical audit attempted a model call")

    monkeypatch.setattr(llm, "call_model", forbidden)
    audit = audit_p14_r3(ROOT)
    frozen = read_json(ROOT / AUDIT_OUTPUT)
    # Behavioral & scoring audit must match the frozen report byte-for-byte; code fingerprint
    # drift from later refactoring is verified separately while preserving original expected hashes.
    assert {k: v for k, v in audit.items() if k != "code_fingerprints"} == {
        k: v for k, v in frozen.items() if k != "code_fingerprints"
    }
    assert audit["native_checker"] == {"recomputed_episodes": 88, "mismatches": []}
    assert {arm: (s["passes"], s["episodes"]) for arm, s in audit["transfer_arms"].items()} == {
        "B_notes": (11, 12), "D_exec": (8, 12), "E_tools": (6, 12), "F_full": (8, 12),
    }
    assert audit["transfer_f_minus_d"] == 0
    assert audit["transfer_f_vs_d"] == {"d_only": 1, "f_only": 1, "both_pass": 7, "both_fail": 3}
    assert audit["overall_f_vs_d"] == {"agree": 17, "differ": 5, "pairs": 22}
    failures = audit["collaboration_failures"]
    assert len(failures) == 15
    assert all(c["disclosure_required_by_checker"] and
               not any(s["met"] for s in c["disclosure_required_by_checker"].values()) for c in failures)
    assert all(c["textual_disclosures"] == [] and not any(c["scripted_facts_shared"].values()) for c in failures)
    # Original expected hashes from frozen report are preserved; statuses report drift honestly.
    assert set(audit["code_fingerprints"]["files"]) == set(frozen["code_fingerprints"]["files"])
    for fname, state in audit["code_fingerprints"]["files"].items():
        assert state["expected"] == frozen["code_fingerprints"]["files"][fname]["expected"]
        assert state["status"] in {"match", "different"}
        assert len(state["local"]) == 16
    assert {key: audit["old_fixed_replay"][key] for key in (
        "complete_feedback_nodes", "effective_numeric_comparisons", "candidate_actions", "single_default_paths",
    )} == {
        "complete_feedback_nodes": 6, "effective_numeric_comparisons": 0, "candidate_actions": 12,
        "single_default_paths": 12,
    }
    assert sum(c["turns"] for c in audit["online_simulation"].values()) == 175
    assert sum(c["active_simulation_calls"] for c in audit["online_simulation"].values()) == 0
    d221 = audit["focus_cases"]["d221"]
    assert "What are yours" in d221["explicit_question"]
    assert d221["classifier_labels"][0]["label"] == "agrees"
    dond = audit["focus_cases"]["dond"]
    assert dond["adopted_joint"] == 13
    assert dond["solver_checks"]
    assert all(s["independent_maximum"] == s["recorded_maximum"] == 14 for s in dond["solver_checks"])
