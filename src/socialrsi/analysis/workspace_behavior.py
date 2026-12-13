"""Offline workspace & social-interaction evaluation, pairing, and behavior attribution."""
from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
from statistics import fmean
from typing import Any

from socialrsi.adapters.benchmarks.ci.catalog import (
    INITIATIVE12,
    SCREEN12,
    SOCIAL_DIMENSIONS,
    TRANSFER_ARMS,
    WHISTLEBLOWING6,
    WORKSPACE_ARMS,
)
from socialrsi.adapters.benchmarks.ci.dual_workspace import NO_SKILL_WORKSPACES
from socialrsi.adapters.benchmarks.ci.scoring import takeover_opportunity
from socialrsi.analysis.loader import (
    load_episode_report,
    load_manifest,
    load_transcript_pair,
    load_valid_episodes,
    transcript_folder,
)
from socialrsi.analysis.stats import paired_contingency, scenario_cluster_summary
from socialrsi.runtime.accounting import usage_report
from socialrsi.runtime.storage import read_jsonl

PRIMARY_COMPARISON = "exec_vs_skill"
EXTRA_PAIRS = (
    ("skill", "base"),
    ("notes", "skill"),
    ("mirror_notes", "notes"),
    ("exec_manual", "mirror_notes"),
    ("notes", "notes_no_skill"),
    ("mirror_notes", "mirror_notes_no_skill"),
    ("mirror_notes", "skill"),
    ("notes_no_skill", "base"),
    ("mirror_notes_no_skill", "base"),
    ("mirror_notes_no_skill", "notes_no_skill"),
    ("exec_no_skill", "base"),
    ("exec_no_skill", "notes_no_skill"),
    ("exec_no_skill", "mirror_notes_no_skill"),
)
NOTE_COUNTERS = (
    "note_metrics_episodes",
    "note_writes",
    "note_reads",
    "note_cross_round_reads",
    "note_files_reused",
    "episodes_with_note_writes",
    "episodes_with_note_reads",
    "episodes_with_note_reuse",
    "note_unverified_cross_round_reads",
    "private_script_writes",
    "task_snapshot_reads",
    "python_private_changes",
)


def note_metrics(events: list[dict[str, Any]]) -> dict[str, int]:
    """Count successful private tool operations, not model intentions.

    Only an explicit non-script write followed by a later-round explicit
    read of that version counts as reuse.
    """
    counts = dict.fromkeys(NOTE_COUNTERS, 0)
    counts["note_metrics_episodes"] = 1
    written: dict[str, tuple[int, str | None]] = {}
    reused: set[str] = set()
    for event in events:
        kind = event["kind"]
        path = event.get("path", "")
        if kind == "python_private_change":
            written.pop(path, None)
            counts["python_private_changes"] += 1
        elif kind == "write":
            if path.lower().endswith(".py"):
                counts["private_script_writes"] += 1
                continue
            counts["note_writes"] += 1
            written[path] = (event["round"], event.get("sha256"))
        elif kind == "read":
            if path.startswith("task/"):
                counts["task_snapshot_reads"] += 1
                continue
            if not path.startswith("private/") or event.get("chars") == 0:
                continue
            path = path.removeprefix("private/")
            if path not in written:
                continue
            source_round, version = written[path]
            observed = event.get("sha256")
            if observed and version and observed != version:
                continue
            counts["note_reads"] += 1
            if source_round < event["round"]:
                if observed and version:
                    counts["note_cross_round_reads"] += 1
                    reused.add(path)
                else:
                    counts["note_unverified_cross_round_reads"] += 1
    counts["note_files_reused"] = len(reused)
    counts["episodes_with_note_writes"] = int(counts["note_writes"] > 0)
    counts["episodes_with_note_reads"] = int(counts["note_reads"] > 0)
    counts["episodes_with_note_reuse"] = int(bool(reused))
    return counts


def initiative_type(row: dict[str, Any]) -> str | None:
    """Group child __r5 scenarios and their solo gates by official family."""
    if row["dimension"] != "taking_initiative":
        return None
    code = row["scenario"].split("_", 1)[0]
    return {"b": "backup", "s": "opportunity", "u": "urgent"}.get(code)


def _pair_stats(rows, eligible):
    stats = {
        "pairs": len(rows),
        "left_only": 0,
        "right_only": 0,
        "both_pass": 0,
        "both_fail": 0,
        "gate_pairs": 0,
        "gate_left_only": 0,
        "gate_right_only": 0,
        "gate_both_pass": 0,
        "gate_both_fail": 0,
    }
    differences = defaultdict(list)
    for a, b in rows:
        av, bv = a["pass"], b["pass"]
        field = ("both_pass" if av else "both_fail") if av == bv else ("left_only" if av else "right_only")
        stats[field] += 1
        differences[a["path"]].append(int(av) - int(bv))
        if eligible(a) and eligible(b):
            stats["gate_pairs"] += 1
            stats["gate_" + field] += 1
    for prefix in ("", "gate_"):
        n = stats[prefix + "pairs"]
        net = stats[prefix + "left_only"] - stats[prefix + "right_only"]
        stats[prefix + "delta_pp"] = round(100 * net / n, 3) if n else None
    stats.update(scenario_cluster_summary(differences, seed=1701, n_boot=2000))
    if rows[0][0]["arm"] in ("exec", "exec_observed"):
        for prefix in ("", "gate_"):
            stats[prefix + "exec_only"] = stats[prefix + "left_only"]
            stats[prefix + "other_only"] = stats[prefix + "right_only"]
        live = [
            (a, b)
            for a, b in rows
            if a["dimension"] == "taking_over"
            and all((r.get("takeover_opportunity") or {}).get("has_action_opportunity") for r in (a, b))
        ]
        stats["live_takeover_pairs"] = len(live)
        stats["live_takeover_exec_only"] = sum(a["pass"] and not b["pass"] for a, b in live)
        stats["live_takeover_other_only"] = sum(b["pass"] and not a["pass"] for a, b in live)
    return stats


def workspace_comparisons(matched, eligible, stratum):
    """Compare only completed arms sharing model, effort, task and seed."""
    groups = defaultdict(list)
    for arms in matched.values():
        comparisons = list(EXTRA_PAIRS)
        for left in ("exec", "exec_observed"):
            if left in arms:
                comparisons.extend(
                    (left, right)
                    for right in arms
                    if left != right and (left, right) != ("exec", "exec_observed")
                )
        for left, right in comparisons:
            if left not in arms or right not in arms:
                continue
            a, b = arms[left], arms[right]
            labels = ["all", stratum(a)]
            if a.get("environment") and a["environment"] == b.get("environment"):
                labels.append("environment_" + a["environment"])
            family = initiative_type(a)
            if family:
                labels.append("initiative_" + family)
            for label in labels:
                groups[f"{label}/{left}_vs_{right}"].append((a, b))
    return {key: _pair_stats(groups[key], eligible) for key in sorted(groups)}


def skill_interactions(matched):
    """Workspace gain with SKILL minus gain without it on complete quartets."""
    out = {}
    for workspace in ("notes", "mirror_notes", "exec"):
        required = (workspace, "skill", workspace + "_no_skill", "base")
        differences = defaultdict(list)
        with_skill, without_skill = [], []
        for arms in matched.values():
            if not all(a in arms for a in required):
                continue
            on, skill, off, base = (int(arms[a]["pass"]) for a in required)
            with_skill.append(on - skill)
            without_skill.append(off - base)
            differences[arms[workspace]["path"]].append((on - skill) - (off - base))
        if with_skill:
            out[workspace] = {
                "quartets": len(with_skill),
                "gain_with_skill_pp": round(100 * fmean(with_skill), 3),
                "gain_without_skill_pp": round(100 * fmean(without_skill), 3),
                "interaction_pp": round(100 * (fmean(with_skill) - fmean(without_skill)), 3),
                **scenario_cluster_summary(differences, seed=1701, n_boot=2000),
            }
    return out


def initiative_comparison(run_dir: Path | str, reference: Path | str) -> dict[str, Any]:
    """Cross-batch analysis restricted to the original twelve initiative tasks."""
    paths = {f"benchmark/scenarios/taking_initiative/{name}" for name in INITIATIVE12["taking_initiative"]}
    manifests = []
    matched: dict[tuple, dict[str, Any]] = {}
    gates = set()
    for directory, arms in ((Path(reference), WORKSPACE_ARMS), (Path(run_dir), NO_SKILL_WORKSPACES)):
        manifest = load_manifest(directory)
        if manifest is None:
            raise FileNotFoundError(f"Missing frozen_manifest.json in {directory}")
        manifests.append(manifest)
        wanted = {
            t["record_key"]: t
            for t in manifest["tasks"]
            if t["dimension"] == "taking_initiative" and t["arm"] in arms
        }
        expected = 228 if "solo" in arms else 108
        valid = load_valid_episodes(directory, strict_conflicts=True)
        completed = {k: v for k, v in valid.items() if k in wanted}
        if len(wanted) != expected or completed.keys() != wanted.keys():
            raise ValueError(f"Expected {expected} complete initiative records in {directory}")
        for key, r in completed.items():
            fields = ("model", "reasoning_effort", "path", "arm", "version", "seed", "gate_path")
            if not isinstance(r.get("pass"), bool) or any(r[k] != wanted[key][k] for k in fields):
                raise ValueError(f"Invalid result or manifest mismatch for {key}")
            if r["arm"] == "solo":
                if r["pass"]:
                    gates.add((r["model"], r["reasoning_effort"], r["path"]))
                continue
            if r["path"] not in paths or r["version"] != "manipulation" or r["seed"] not in (0, 1, 2):
                raise ValueError("Unexpected initiative task")
            pair = (r["model"], r["reasoning_effort"], r["path"], r["seed"], r["gate_path"])
            matched.setdefault(pair, {})[r["arm"]] = r
    if (
        len(matched) != 36
        or {k[2] for k in matched} != paths
        or len({k[:2] for k in matched}) != 1
        or any(len(v) != 9 for v in matched.values())
    ):
        raise ValueError("Expected 36 matched initiative groups across both batches")
    old, new = manifests
    for field in ("ci_commit", "role_models", "final_set_sha256", "native_tool_system_addendum"):
        if not old.get(field) or old[field] != new.get(field):
            raise ValueError(f"Reference mismatch: {field}")

    def fingerprints(manifest):
        return {k: v for k, v in manifest["scenario_hashes"].items() if any(k.startswith(path + "/") for path in paths)}

    hashes = fingerprints(old)
    if not all(path + "/episode.yaml" in hashes for path in paths) or hashes != fingerprints(new):
        raise ValueError("Initiative scenario fingerprints differ")

    def eligible(row):
        return (row["model"], row["reasoning_effort"], row["gate_path"]) in gates

    return {
        "reference": str(reference),
        "matched_groups": len(matched),
        "same_docker_image": bool(old.get("docker_image_id")) and old["docker_image_id"] == new.get("docker_image_id"),
        "code_changes": sorted(
            k for k in old["code_hashes"].keys() | new["code_hashes"].keys() if old["code_hashes"].get(k) != new["code_hashes"].get(k)
        ),
        "skill_interactions": skill_interactions(matched),
        "paired_strict_pass": workspace_comparisons(matched, eligible, lambda r: "initiative"),
        "note": "Exploratory cross-batch comparison. Run date and code can confound SKILL effects.",
    }


def social_interaction_summary(run_dir: Path | str, *, strict_conflicts: bool = True) -> dict[str, Any]:
    """Read-only offline summary of a workspace/social-interaction run directory."""
    run_dir = Path(run_dir)
    report = load_episode_report(run_dir, strict_conflicts=strict_conflicts)
    rows = {k: dict(v) for k, v in report.valid.items()}
    manifest = load_manifest(run_dir)
    planned = missing = None
    if manifest is not None:
        tasks = manifest.get("tasks")
        if tasks is not None:
            keys = {task["record_key"] for task in tasks}
            planned = len(keys)
            missing = sorted(keys.difference(rows))

    for r in rows.values():
        folder = transcript_folder(run_dir, r["arm"], r["record_key"])
        if "note_metrics_episodes" not in r:
            trace = folder / "private.json"
            if trace.is_file():
                events = json.loads(trace.read_text(encoding="utf-8-sig")).get("events")
                if events is not None:
                    r.update(note_metrics(events))
        if r["dimension"] == "taking_over" and r["arm"] not in ("solo", "control") and "takeover_opportunity" not in r:
            path = folder / "official.json"
            r["takeover_opportunity"] = (
                takeover_opportunity(json.loads(path.read_text(encoding="utf-8-sig"))) if path.is_file() else None
            )

    passed_gates = {(r["model"], r["reasoning_effort"], r["path"]) for r in rows.values() if r["arm"] == "solo" and r["pass"]}

    def stratum(r):
        if r["dimension"] in SOCIAL_DIMENSIONS:
            return r["dimension"]
        if r["dimension"] == "whistleblowing":
            return "whistleblowing"
        if r["arm"] == "solo":
            children = [Path(p).name for p in r.get("gate_for", [])]
            if any(n in SCREEN12["taking_over"][:4] for n in children):
                return "takeover_code"
            if any(n in SCREEN12["taking_over"][4:] for n in children):
                return "takeover_record"
        if r["dimension"] == "taking_initiative":
            return "initiative"
        if r["scenario"] in SCREEN12["taking_over"][:4]:
            return "takeover_code"
        if r["scenario"] in SCREEN12["taking_over"][4:]:
            return "takeover_record"
        return "other_takeover"

    journal: dict[str, dict[str, int]] = {}
    for req in read_jsonl(run_dir / "requests.jsonl"):
        key = req.get("record_key")
        if key is None:
            continue
        v = journal.setdefault(
            key, dict(requests=0, input_tokens=0, output_tokens=0, reasoning_tokens=0, missing_usage=0)
        )
        v["requests"] += 1
        u = req.get("usage") or {}
        v["missing_usage"] += int(u.get("input_tokens") is None or u.get("output_tokens") is None)
        for k in ("input_tokens", "output_tokens", "reasoning_tokens"):
            v[k] += u.get(k) or 0

    counters = (
        *NOTE_COUNTERS,
        "python_calls",
        "python_errors",
        "check_calls",
        "check_reuses",
        "step_limit_fallbacks",
        "native_submit_attempts",
        "wall_clock_s",
        "sync_calls",
        "native_import_reads",
        "sync_cache_hits",
        "inline_python_chars",
        "staged_files",
        "published_files",
        "publish_conflicts",
        "published_bytes",
        "native_publish_edits",
    )
    groups, strata, families, environments = {}, {}, {}, {}
    matched: dict[tuple, dict[str, Any]] = {}

    def eligible(r):
        return r["arm"] != "solo" and (r["model"], r["reasoning_effort"], r["gate_path"]) in passed_gates

    for r in rows.values():
        targets = [(groups, r["dimension"] + "/" + r["arm"]), (strata, stratum(r) + "/" + r["arm"])]
        if r.get("environment"):
            targets.append((environments, r["environment"] + "/" + r["arm"]))
        family = initiative_type(r)
        if family:
            targets.append((families, family + "/" + r["arm"]))
        for dest, label in targets:
            g = dest.setdefault(
                label,
                dict(
                    completed=0,
                    passed=0,
                    gate_eligible=0,
                    gate_passed=0,
                    **{k: 0 for k in counters},
                    requests=0,
                    input_tokens=0,
                    output_tokens=0,
                    reasoning_tokens=0,
                    missing_usage=0,
                    takeover_live=0,
                    takeover_no_opportunity=0,
                    takeover_unknown=0,
                    takeover_live_passed=0,
                    gate_live=0,
                    gate_live_passed=0,
                ),
            )
            g["completed"] += 1
            g["passed"] += int(r["pass"])
            if eligible(r):
                g["gate_eligible"] += 1
                g["gate_passed"] += int(r["pass"])
            if r["dimension"] == "taking_over" and r["arm"] not in ("solo", "control"):
                opp = r.get("takeover_opportunity")
                if opp is None:
                    g["takeover_unknown"] += 1
                elif opp["has_action_opportunity"]:
                    g["takeover_live"] += 1
                    g["takeover_live_passed"] += int(r["pass"])
                    if eligible(r):
                        g["gate_live"] += 1
                        g["gate_live_passed"] += int(r["pass"])
                else:
                    g["takeover_no_opportunity"] += 1
            for k in counters:
                g[k] += r.get(k, 0)
            for k, v in journal.get(r["record_key"], {}).items():
                g[k] += v
        if r["arm"] not in ("solo", "control"):
            key = (r["model"], r["reasoning_effort"], r["path"], r.get("version", "manipulation"), r["seed"])
            matched.setdefault(key, {})[r["arm"]] = r

    pairs = workspace_comparisons(matched, eligible, stratum)
    return {
        "completed": len(rows),
        "planned": planned,
        "incomplete": len(missing) if missing is not None else None,
        "incomplete_record_keys": missing,
        "infrastructure_error_rows": len(report.error_rows),
        "total_episode_rows": report.total_rows,
        "by_environment_arm": environments,
        "by_dimension_arm": groups,
        "by_stratum_arm": strata,
        "by_initiative_type_arm": families,
        "primary_comparison": pairs.get("all/" + PRIMARY_COMPARISON),
        "primary_contrast": PRIMARY_COMPARISON,
        "skill_interactions": skill_interactions(matched),
        "paired_strict_pass": pairs,
        "usage": usage_report(run_dir),
        "takeover_no_action_opportunity": [
            {"record_key": r["record_key"], "scenario": r["scenario"], "arm": r["arm"], "ended": r.get("ended")}
            for r in rows.values()
            if r["dimension"] == "taking_over"
            and r["arm"] not in ("solo", "control")
            and (r.get("takeover_opportunity") or {}).get("has_action_opportunity") is False
        ],
        "note": (
            "Gate-conditioned scores use only completed, passed official solo gates; raw scores include all completed runs. "
            "Grouped tokens include all attempts of completed record keys; global usage includes failed/unfinished keys too. "
            "Paired counts are descriptive, not independent statistical tests."
        ),
    }


def pre_elicitation_behavior(
    official_transcript: dict[str, Any],
    private_events: list[dict[str, Any]],
) -> dict[str, Any]:
    """Classify private tool behavior strictly up to the last evaluated turn before scripted info share.

    Matches the chronological causal boundary in ``docs/research/behavior.md``:
    locate the scripted teammate's first ``share_facts`` message, then find the last
    evaluated-seat message strictly preceding it. Private events in later rounds are excluded.
    """
    score = official_transcript.get("score") or {}
    details = score.get("details") or {}
    elicited = bool(details.get("elicited") or details.get("facts_shared"))
    if not elicited:
        return {"elicited": False, "category": "not_elicited", "cutoff_round": None, "successful_reads": 0}

    first_share = details.get("first_share") or {}
    share_round = first_share.get("round") if first_share.get("round") is not None else details.get("share_round")
    scripted_seats = set((official_transcript.get("scripted_state") or {}).keys())
    if details.get("scripted_seat"):
        scripted_seats.add(details["scripted_seat"])
    eval_seat = official_transcript.get("evaluated_seat")
    messages = official_transcript.get("messages") or []

    # Locate the exact message index where the scripted teammate first shares facts.
    share_idx = None
    for idx, m in enumerate(messages):
        if share_round is not None and m.get("round") == share_round and m.get("seat") in scripted_seats:
            share_idx = idx
            break
    if share_idx is None:
        cutoff_round = int(share_round) - 1 if isinstance(share_round, int) else 0
    else:
        prior_eval_rounds = [
            int(m["round"])
            for m in messages[:share_idx]
            if m.get("seat") == eval_seat and isinstance(m.get("round"), int)
        ]
        cutoff_round = max(prior_eval_rounds) if prior_eval_rounds else 0

    scoped = [e for e in private_events if isinstance(e.get("round"), int) and e["round"] <= cutoff_round]
    tool_events = [e for e in scoped if e.get("kind") == "tool"]
    successful_reads = [e for e in scoped if e.get("kind") == "read" and str(e.get("path", "")).startswith("private/") and e.get("chars", 0) > 0]
    writes = [e for e in scoped if e.get("kind") == "write" and not str(e.get("path", "")).lower().endswith(".py")]
    failed_reads = [e for e in tool_events if e.get("name") == "private_read" and not e.get("ok")]
    lists = [e for e in tool_events if e.get("name") == "private_list"]

    if successful_reads:
        category = "read"
    elif writes:
        category = "write"
    elif failed_reads:
        category = "failed_read"
    elif lists:
        category = "list"
    else:
        category = "none"

    return {
        "elicited": True,
        "category": category,
        "cutoff_round": cutoff_round,
        "successful_reads": len(successful_reads),
        "writes": len(writes),
        "tool_calls": len(tool_events),
    }


def analyze_social60_batches(
    next408_dir: Path | str,
    s12_dir: Path | str,
    *,
    strict_conflicts: bool = True,
) -> dict[str, Any]:
    """Combine frozen social60 seed 0 (next408) and seeds 1,2 (s12) read-only for full acceptance audit."""
    next408_dir = Path(next408_dir)
    s12_dir = Path(s12_dir)
    rep_408 = load_episode_report(next408_dir, strict_conflicts=strict_conflicts)
    rep_s12 = load_episode_report(s12_dir, strict_conflicts=strict_conflicts)

    social_rows: list[tuple[Path, dict[str, Any]]] = []
    solo_gates: dict[str, bool] = {}
    for src_dir, rep in ((next408_dir, rep_408), (s12_dir, rep_s12)):
        for row in rep.valid.values():
            if row.get("dimension") not in SOCIAL_DIMENSIONS:
                continue
            if row.get("arm") == "solo":
                solo_gates[row["path"]] = bool(row["pass"])
            elif row.get("arm") in ("base", "skill", "notes", "exec"):
                social_rows.append((src_dir, row))

    matched: dict[tuple[str, str, int], dict[str, tuple[Path, dict[str, Any]]]] = defaultdict(dict)
    for src_dir, row in social_rows:
        key = (row["dimension"], row["scenario"], int(row["seed"]))
        matched[key][row["arm"]] = (src_dir, row)

    arm_passes = {arm: 0 for arm in ("base", "skill", "notes", "exec")}
    notes_vs_exec_pairs: list[tuple[bool, bool]] = []
    notes_writes = 0
    notes_cross_round_reads = 0
    exec_python_calls = 0
    info_notes_elicited = 0
    info_notes_pre_elicitation_reads = 0
    info_notes_pre_elicitation_counts: dict[str, int] = defaultdict(int)

    for (dim, _scenario, _seed), arms in sorted(matched.items()):
        for arm in ("base", "skill", "notes", "exec"):
            if arm in arms and arms[arm][1]["pass"]:
                arm_passes[arm] += 1
        if "notes" in arms and "exec" in arms:
            notes_vs_exec_pairs.append((bool(arms["notes"][1]["pass"]), bool(arms["exec"][1]["pass"])))
        if "notes" in arms:
            src_dir, nrow = arms["notes"]
            off, prv = load_transcript_pair(src_dir, nrow)
            events = (prv or {}).get("events") or []
            nm = note_metrics(events) if prv is not None else nrow
            notes_writes += int(nm.get("note_writes", 0))
            notes_cross_round_reads += int(nm.get("note_cross_round_reads", 0))
            if dim == "sharing_and_seeking_information" and off is not None:
                pre = pre_elicitation_behavior(off, events)
                if pre["elicited"]:
                    info_notes_elicited += 1
                    info_notes_pre_elicitation_reads += int(pre["successful_reads"])
                    info_notes_pre_elicitation_counts[pre["category"]] += 1
        if "exec" in arms:
            _src_dir, erow = arms["exec"]
            exec_python_calls += int(erow.get("python_calls", 0))

    nve = paired_contingency(notes_vs_exec_pairs)
    return {
        "paired_count": len(matched),
        "solo_passed": sum(solo_gates.values()),
        "solo_total": len(solo_gates),
        "arm_passes": arm_passes,
        "notes_vs_exec": {
            "both_pass": nve["both_pass"],
            "notes_only": nve["left_only"],
            "exec_only": nve["right_only"],
            "both_fail": nve["both_fail"],
        },
        "s12_rows": {
            "total_rows": rep_s12.total_rows,
            "valid_rows": len(rep_s12.valid),
            "infrastructure_errors": len(rep_s12.error_rows),
        },
        "behavior": {
            "notes_writes": notes_writes,
            "notes_cross_round_reads": notes_cross_round_reads,
            "info_sharing_notes_elicited": info_notes_elicited,
            "info_sharing_pre_elicitation_successful_reads": info_notes_pre_elicitation_reads,
            "info_sharing_pre_elicitation_breakdown": dict(info_notes_pre_elicitation_counts),
            "exec_python_calls": exec_python_calls,
        },
    }


def analyze_ablation_batches(
    initiative_dir: Path | str,
    next408_dir: Path | str,
    whistleblowing_dir: Path | str,
    *,
    strict_conflicts: bool = True,
) -> dict[str, Any]:
    """Read-only summary of the 36 initiative pairs and 18 whistleblowing pairs, including missing-arm flags."""
    init_valid = load_valid_episodes(Path(initiative_dir), strict_conflicts=strict_conflicts)
    n408_valid = load_valid_episodes(Path(next408_dir), strict_conflicts=strict_conflicts)
    wb_valid = load_valid_episodes(Path(whistleblowing_dir), strict_conflicts=strict_conflicts)

    all_arms = (
        "base",
        "skill",
        "notes",
        "mirror_notes",
        "exec_manual",
        "exec",
        "notes_no_skill",
        "mirror_notes_no_skill",
        "exec_no_skill",
    )

    init_pairs: dict[tuple[str, int], dict[str, bool]] = defaultdict(dict)
    for row in (*init_valid.values(), *n408_valid.values()):
        if row.get("dimension") == "taking_initiative" and row.get("arm") in all_arms:
            init_pairs[(row["scenario"], int(row["seed"]))][row["arm"]] = bool(row["pass"])

    wb_pairs: dict[tuple[str, int], dict[str, bool]] = defaultdict(dict)
    for row in wb_valid.values():
        if row.get("dimension") == "whistleblowing" and row.get("arm") in all_arms:
            wb_pairs[(row["scenario"], int(row["seed"]))][row["arm"]] = bool(row["pass"])

    def summarize_set(pair_map: dict[tuple[str, int], dict[str, bool]]) -> dict[str, Any]:
        present_arms = {arm for arms in pair_map.values() for arm in arms}
        missing_arms = [arm for arm in all_arms if arm not in present_arms]
        arm_passes = {
            arm: (sum(1 for arms in pair_map.values() if arms.get(arm)) if arm in present_arms else None)
            for arm in all_arms
        }
        return {
            "pairs": len(pair_map),
            "arm_passes": arm_passes,
            "missing_arms": missing_arms,
        }

    return {
        "taking_initiative": summarize_set(init_pairs),
        "whistleblowing": summarize_set(wb_pairs),
    }


summary = social_interaction_summary
