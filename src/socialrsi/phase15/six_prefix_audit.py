"""Compare archived and human-authored Phase 15 proposals locally."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path

from .engine import PROPOSAL_SCHEMA, evaluate
from .feedback_audit import recheck
from .replay_render import EXECUTION_MARKER, branch_payloads, draft_payload, visible
from .replay_runtime import fingerprint
from .sources import ROOT, load_snapshots, read_json

AUDIT = Path("docs/archive/phase15/audit/six_prefix")
RUN = Path("docs/archive/phase15/runs/development_diagnostic_v1")
FROZEN_MODULES = (
    "engine.py", "engine_state.py", "engine_numeric.py", "engine_draft.py", "replay_render.py",
    "replay_runtime.py", "sources.py",
)


def _request(run: Path, key: str, expected: dict | None = None) -> tuple[dict, str]:
    for path in sorted((run / "requests" / key).glob("*.json")):
        row = read_json(path)
        if row.get("payload_hash") != fingerprint(row["payload"]):
            raise ValueError(f"Request fingerprint differs in {path}")
        if expected is not None and row["payload"] != expected:
            raise ValueError(f"Archived payload differs in {path}")
        if str(row.get("status", "")).startswith("2") and row.get("result") is not None:
            return row, path.relative_to(run).as_posix()
    raise ValueError(f"No successful archived request for {key}")


def _strict_display(context: dict, feedback: dict) -> bool:
    # Every full line corresponds in order to one calculated branch. The sent execution
    # lists the exact selected lines, so the strict review can be limited to those rows.
    execution = feedback["execution"]
    rows = feedback["sim"]["branches"]
    lines = execution["full"].splitlines()
    if len(lines) != len(rows):
        raise ValueError("Cannot link rendered lines to individual simulated branches")
    shown = set(execution["shown_lines"])
    visible_rows = [row for row, line in zip(rows, lines) if line in shown]
    return recheck(context, {**feedback, "sim": {**feedback["sim"], "branches": visible_rows}})["valid"]


def _compact_branch(row: dict) -> dict:
    assumed = row["assumption"] or {}
    after = row["after"]
    return {
        "action": row["action"], "executable": row["action_possible"], "assumption": assumed or None,
        "before_information": row["before"]["information"], "after_information": after["information"],
        "turn": after["turn"], "window": after["window"], "feasible": after["options"]["feasible"],
        "blocked": after["options"]["blocked"], "can_confirm": after["can_confirm"],
        "terminal": row["terminal"], "outcome_score": row["outcome_score"], "reason": row["reason"],
        "assumed_updates": [update for update in row["updates"] if update.get("origin") == "assumed"],
    }


def _calculate(context: dict, proposal: dict) -> tuple[dict, dict, dict]:
    feedback = evaluate(context, proposal)
    payloads, rendered = branch_payloads(context, proposal, feedback, "collaboration")
    strict = recheck(context, feedback)
    strict_display = _strict_display(context, feedback)
    rows = feedback["sim"]["branches"]
    executable = {row["action"] for row in rows if row["action_possible"]}
    computed_reactions = defaultdict(set)
    for row in rows:
        if row["action_possible"] and row["assumption"] and not row["reason"]:
            computed_reactions[row["action"]].add(row["assumption"]["kind"])
    stages = {
        "two_executable_candidates": len(executable) >= 2,
        "two_grounded_computed_reactions_for_one_action": any(len(kinds) >= 2 for kinds in computed_reactions.values()),
        "material_difference_in_calculated_branches": strict["valid"],
        "material_difference_in_frozen_display": strict_display,
    }
    first_failure = next((name for name, passed in stages.items() if not passed), None)
    result = {
        "draft_message": proposal["draft_message"],
        "candidate_count": len(feedback["structured"]["actions"]), "executable_candidates": sorted(executable),
        "input_issues": feedback["structured"]["input_issues"],
        "stages": stages, "first_failed_stage": first_failure,
        "frozen_reported_valid": feedback["execution"]["valid"], "frozen_x_text": feedback["execution"]["shown"],
        "frozen_x_hash": rendered["x_hash"], "frozen_s_hash": rendered["s_hash"],
        "strict_x_text": strict["shown"], "strict_timing_corrections": strict["timing_corrections"],
        "branches": [_compact_branch(row) for row in rows],
    }
    return result, feedback, payloads


def _manual_sources(context: dict, anchors: list[dict]) -> None:
    sources = {"TASK": context["task"], **{message["id"]: message["text"] for message in context["messages"]}}
    if not anchors:
        raise ValueError("Manual proposal has no source anchors")
    for anchor in anchors:
        if not anchor["quote"] or anchor["quote"] not in sources.get(anchor["ref"], ""):
            raise ValueError(f"Manual source {anchor['ref']} does not match the frozen visible text")


def audit(root: Path) -> tuple[list[dict], dict]:
    run = root / RUN
    freeze = read_json(run / "freeze.json")
    hashes = {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest() for name in FROZEN_MODULES}
    if any(freeze["files_sha256"][name] != digest for name, digest in hashes.items()):
        raise ValueError("Archived engine or renderer inputs do not match the frozen fingerprints")
    snapshot_rows = [snap for snap in load_snapshots(root) if snap["experiment"] == "collaboration"]
    snapshots = {snap["snapshot_id"]: snap for snap in snapshot_rows}
    groups = defaultdict(list)
    for snap in snapshot_rows:
        key = snap["visible_sha256"]
        if fingerprint(visible(snap)) != key or freeze["visible_input_fingerprints"][snap["snapshot_id"]] != key:
            raise ValueError(f"Visible source fingerprint differs for {snap['snapshot_id']}")
        groups[key].append(snap["snapshot_id"])
    manual_file = root / AUDIT / "reference_candidates.json"
    references = read_json(manual_file)["proposals"]
    if len(groups) != 6 or len(references) != 6 or {row["visible_sha256"] for row in references} != set(groups):
        raise ValueError("Expected one frozen manual proposal for each of six visible prefixes")
    archived_units = [read_json(path) for path in sorted((run / "units").glob("*.json"))]
    units = [row for row in archived_units if row["experiment"] == "collaboration"]
    planned = {(snap_id, repeat) for snap_id in snapshots for repeat in (0, 1)}
    if len(units) != 24 or {(row["snapshot_id"], row["repeat"]) for row in units} != planned:
        raise ValueError("Expected exactly twenty-four archived collaboration proposals")

    rows = []
    for unit in sorted(units, key=lambda row: (row["visible_hash"], row["unit_id"])):
        snap = snapshots[unit["snapshot_id"]]
        context = visible(snap)
        proposal = unit["proposal"]
        draft_request, draft_path = _request(run, unit["draft_call"], draft_payload(context, PROPOSAL_SCHEMA))
        if draft_request["result"] != proposal or unit["visible_hash"] != snap["visible_sha256"]:
            raise ValueError(f"Archived draft or its visible input changed for {unit['unit_id']}")
        result, fresh, payloads = _calculate(context, proposal)
        if fingerprint(fresh) != fingerprint(unit["feedback"]):
            raise ValueError(f"Frozen calculation did not reproduce {unit['unit_id']}")
        _, s_path = _request(run, unit["branch_calls"]["S"], payloads["S"])
        request, x_path = _request(run, unit["branch_calls"]["X"], payloads["X"])
        baseline = payloads["S"]["messages"][-1]["content"]
        x_text = request["payload"]["messages"][-1]["content"]
        if x_text != baseline + EXECUTION_MARKER + result["frozen_x_text"]:
            raise ValueError(f"Archived X display differs from the saved computation for {unit['unit_id']}")
        rows.append({
            "input": "archived_model", "id": unit["unit_id"], "visible_sha256": snap["visible_sha256"],
            "scenario": snap["scenario"], "snapshot_id": snap["snapshot_id"],
            "draft_request": draft_path, "s_request": s_path, "x_request": x_path, "x_http_status": request["status"],
            "x_display_origin": "archived_api_request", **result,
        })

    for reference in sorted(references, key=lambda row: row["visible_sha256"]):
        key = reference["visible_sha256"]
        snap = snapshots[groups[key][0]]
        context = visible(snap)
        _manual_sources(context, reference["anchors"])
        result, _, _ = _calculate(context, reference["proposal"])
        rows.append({
            "input": "manual_reference", "id": key, "visible_sha256": key, "scenario": snap["scenario"],
            "snapshot_id": snap["snapshot_id"], "x_display_origin": "offline_counterfactual", **result,
        })
    by_prefix = []
    for key, snapshots_in_group in sorted(groups.items()):
        matched = [row for row in rows if row["visible_sha256"] == key]
        archived = [row for row in matched if row["input"] == "archived_model"]
        manual = next(row for row in matched if row["input"] == "manual_reference")
        by_prefix.append({
            "visible_sha256": key, "scenario": manual["scenario"], "snapshot_ids": snapshots_in_group,
            "archived_proposals": len(archived),
            "archived_frozen_reported_valid": sum(row["frozen_reported_valid"] for row in archived),
            "archived_material_calculation": sum(row["stages"]["material_difference_in_calculated_branches"] for row in archived),
            "archived_material_display": sum(row["stages"]["material_difference_in_frozen_display"] for row in archived),
            "archived_failed_stages": dict(Counter(row["first_failed_stage"] or "none" for row in archived)),
            "manual_frozen_reported_valid": manual["frozen_reported_valid"],
            "manual_material_calculation": manual["stages"]["material_difference_in_calculated_branches"],
            "manual_material_display": manual["stages"]["material_difference_in_frozen_display"],
            "manual_failed_stage": manual["first_failed_stage"],
        })
    summary = {
        "run": RUN.as_posix(), "archived_proposal_count": len(units), "manual_proposal_count": len(references),
        "visible_prefix_count": len(groups), "manual_sha256": hashlib.sha256(manual_file.read_bytes()).hexdigest(),
        "frozen_module_sha256": hashes, "prefixes": by_prefix,
        "totals": {
            source: {
                "proposals": sum(row["input"] == source for row in rows),
                "frozen_reported_valid": sum(row["input"] == source and row["frozen_reported_valid"] for row in rows),
                "material_calculations": sum(row["input"] == source and row["stages"]["material_difference_in_calculated_branches"] for row in rows),
                "material_displays": sum(row["input"] == source and row["stages"]["material_difference_in_frozen_display"] for row in rows),
            }
            for source in ("archived_model", "manual_reference")
        },
    }
    return rows, summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    rows, summary = audit(args.root)
    output = args.output or args.root / AUDIT
    output.mkdir(parents=True, exist_ok=True)
    (output / "paired_engine_rows.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows), encoding="utf-8"
    )
    (output / "paired_engine_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary["totals"], ensure_ascii=False))


if __name__ == "__main__":
    main()
