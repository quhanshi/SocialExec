"""Offline read-only validation, arm summaries, and paired Exec comparisons."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
from statistics import fmean
from typing import Any, Callable

from socialrsi.analysis.loader import (
    BatchValidationError,
    EpisodeConflictError,
    load_episode_report,
    load_manifest,
)
from socialrsi.analysis.stats import paired_contingency, scenario_cluster_summary, workspace_action_totals
from socialrsi.runtime.accounting import usage_report


def _validate_task_identity(manifest: dict[str, Any], rows: dict[str, dict[str, Any]]) -> None:
    """Validate every result against its frozen task, even for partial or single-arm runs."""
    tasks = manifest.get("tasks") or []
    openings = manifest.get("openings") or {}
    arms = set(manifest.get("arms") or [])
    if not tasks or not arms or not openings:
        raise BatchValidationError("Missing frozen tasks, arms or openings")
    seen: set[tuple[str, str]] = set()
    for task in tasks:
        key, pair, arm = task["record_key"], task.get("pair_key"), task.get("arm")
        if pair not in openings or arm not in arms or (pair, arm) in seen:
            raise BatchValidationError(f"Unexpected or duplicate pair/arm for {key}")
        seen.add((pair, arm))
        expected = {
            "model": manifest["model"], "reasoning_effort": manifest["effort"],
            "split": manifest["split"], **openings[pair],
        }
        if not expected.get("opening_sha256") or any(task.get(k) != v for k, v in expected.items()):
            raise BatchValidationError(f"Task disagrees with frozen opening or configuration for {key}")
        row = rows.get(key)
        if row is None:
            continue
        for field, value in task.items():
            # The plan stores a probe switch, the episode stores a measurement.
            if field == "belief_probe":
                continue
            if type(row.get(field)) is not type(value) or row.get(field) != value:
                raise BatchValidationError(f"Episode {key} differs from frozen task: {field}")
    if len(seen) != len(openings) * len(arms):
        raise BatchValidationError("Frozen plan is missing pair/arm combinations")


def validate_and_load_run(
    run_dir: Path,
    *,
    expected_experiment_id: str | None = None,
    strict: bool = True,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Load manifest and episodes.jsonl read-only with strict key/conflict/fingerprint checks."""
    run_path = Path(run_dir)
    manifest = load_manifest(run_path)
    if manifest is None:
        raise FileNotFoundError(f"Missing frozen_manifest.json in {run_path}")
    if expected_experiment_id is not None and manifest.get("experiment_id") != expected_experiment_id:
        raise BatchValidationError(
            f"Manifest experiment_id mismatch: expected {expected_experiment_id!r}, got {manifest.get('experiment_id')!r}"
        )

    manifest_keys = [str(k) for k in (manifest.get("keys") or [])]
    if not manifest_keys or len(set(manifest_keys)) != len(manifest_keys):
        raise BatchValidationError("Manifest keys are missing or contain duplicates")
    task_keys = [str(t["record_key"]) for t in (manifest.get("tasks") or []) if isinstance(t, dict) and "record_key" in t]
    if task_keys and (len(task_keys) != len(manifest_keys) or set(task_keys) != set(manifest_keys)):
        raise BatchValidationError("Manifest tasks do not match manifest keys")

    report = load_episode_report(run_path, strict_conflicts=strict)
    if strict and report.duplicate_identical_valid > 0:
        raise EpisodeConflictError(
            f"Duplicate valid episode records detected ({report.duplicate_identical_valid}) in {run_path / 'episodes.jsonl'}"
        )

    error_keys = {str(row.get("record_key")) for row in report.error_rows}
    unexpected = (set(report.valid) | error_keys) - set(manifest_keys)
    if unexpected:
        raise BatchValidationError(f"Unexpected episode keys outside manifest: {sorted(unexpected)[:5]}")

    if strict and manifest.get("experiment_id") in {"workspace/ncp_exploretom", "workspace/avalon"}:
        if len(task_keys) != len(manifest.get("tasks") or []):
            raise BatchValidationError("Malformed frozen task")
        _validate_task_identity(manifest, report.valid)

    unresolved_errors = [
        row for row in report.error_rows if str(row.get("record_key")) not in report.valid
    ]
    return manifest, report.valid, report.error_rows, {
        "planned": len(manifest_keys),
        "completed": len(report.valid),
        "duplicate_identical_valid": report.duplicate_identical_valid,
        "technical_error_rows": len(report.error_rows),
        "unresolved_technical_errors": len({row["record_key"] for row in unresolved_errors}),
    }


def _arm_metrics(
    group: list[dict[str, Any]],
    *,
    expected_count: int,
    primary_metric: str,
    decision_field: str,
    extra_arm_fn: Callable[[str, list[dict[str, Any]]], dict[str, Any]] | None,
    arm: str,
) -> dict[str, Any]:
    completed = len(group)
    valid_outcome = [r for r in group if r.get(primary_metric) is not None]
    successes = sum(1 for r in valid_outcome if bool(r.get(primary_metric)))
    denom = len(valid_outcome)

    parse_failures = sum(1 for r in group if bool(r.get("parse_failed")))
    native_failures = sum(int(r.get("native_failed_calls") or 0) for r in group)
    no_opp = sum(1 for r in group if bool(r.get("no_action_opportunity")))
    python_used_episodes = sum(1 for r in group if int(r.get("python_exec_calls") or 0) > 0)

    out = {
        "planned": expected_count,
        **workspace_action_totals(group),
        "completed": completed,
        "denominator": denom,
        "successes": successes,
        "success_rate": round(successes / denom, 4) if denom else None,
        "mean_decisions": round(fmean(float(r.get(decision_field) or 0) for r in group), 4) if group else None,
        "private_steps_total": sum(int(r.get("private_steps") or 0) for r in group),
        "private_tool_calls_total": sum(int(r.get("tool_calls") or 0) for r in group),
        "private_tool_calls_mean": round(fmean(float(r.get("tool_calls") or 0) for r in group), 4) if group else None,
        "python_exec_calls_total": sum(int(r.get("python_exec_calls") or 0) for r in group),
        "python_usage_rate": round(python_used_episodes / completed, 4) if completed else None,
        "model_calls": sum(int(r.get("model_calls") or 0) for r in group),
        "input_tokens": sum(int(r.get("input_tokens") or 0) for r in group),
        "output_tokens": sum(int(r.get("output_tokens") or 0) for r in group),
        "reasoning_tokens": sum(int(r.get("reasoning_tokens") or 0) for r in group),
        "cost_usd": round(sum(float(r.get("cost_usd") or 0.0) for r in group), 6),
        "mean_elapsed_s": round(fmean(float(r.get("elapsed_s") or 0.0) for r in group), 4) if group else None,
        "parse_failures": parse_failures,
        "native_failed_calls": native_failures,
        "no_action_opportunity": no_opp,
    }
    if extra_arm_fn is not None:
        out.update(extra_arm_fn(arm, group))
    return out


def paired_exec_comparisons(
    rows: list[dict[str, Any]],
    *,
    references: tuple[str, ...] = ("base", "skill", "notes"),
    treatment: str = "exec",
    primary_metric: str = "pass",
    pair_key_fn: Callable[[dict[str, Any]], str],
    cluster_key_fn: Callable[[dict[str, Any]], str],
    opening_check_fn: Callable[[dict[str, Any]], Any],
    seed: int = 1701,
) -> dict[str, Any]:
    """Compare exec against each reference arm with strict opening-pair validation."""
    by_pair_arm: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        identity = (pair_key_fn(row), str(row["arm"]))
        if identity in by_pair_arm:
            raise BatchValidationError(f"Duplicate result for pair/arm {identity}")
        by_pair_arm[identity] = row

    pair_keys = sorted({pair_key_fn(r) for r in rows})
    comparisons: dict[str, Any] = {}
    for ref in references:
        pair_outcomes: list[tuple[bool, bool]] = []
        cluster_diffs: dict[str, list[int]] = {}
        for pkey in pair_keys:
            exec_row = by_pair_arm.get((pkey, treatment))
            ref_row = by_pair_arm.get((pkey, ref))
            if exec_row is None or ref_row is None:
                continue
            if opening_check_fn(exec_row) != opening_check_fn(ref_row):
                raise BatchValidationError(
                    f"Unmatched opening/seed between {treatment} and {ref} for pair_key={pkey!r}"
                )
            ev = exec_row.get(primary_metric)
            rv = ref_row.get(primary_metric)
            if ev is None or rv is None:
                continue
            eb, rb = bool(ev), bool(rv)
            pair_outcomes.append((eb, rb))
            cluster_diffs.setdefault(cluster_key_fn(exec_row), []).append(int(eb) - int(rb))

        if not pair_outcomes:
            comparisons[f"{treatment}_vs_{ref}"] = None
            continue
        cont = paired_contingency(pair_outcomes)
        clust = scenario_cluster_summary(cluster_diffs, seed=seed, n_boot=2000)
        comparisons[f"{treatment}_vs_{ref}"] = {
            "pairs": cont["pairs"],
            "clusters": clust["scenarios"],
            f"{treatment}_only": cont["left_only"],
            "ref_only": cont["right_only"],
            "ties": int(cont["both_pass"] or 0) + int(cont["both_fail"] or 0),
            "both_pass": cont["both_pass"],
            "both_fail": cont["both_fail"],
            "delta_pp": cont["delta_pp"],
            "cluster_mean_delta_pp": clust["scenario_mean_delta_pp"],
            "ci95_pp": clust["cluster_bootstrap_95_pp"],
            "leave_one_out_range_pp": clust["leave_one_out_range_pp"],
        }
    return comparisons


def build_summary_report(
    run_dir: Path,
    *,
    expected_experiment_id: str,
    primary_metric: str,
    decision_field: str,
    pair_key_fn: Callable[[dict[str, Any]], str],
    cluster_key_fn: Callable[[dict[str, Any]], str],
    opening_check_fn: Callable[[dict[str, Any]], Any],
    extra_arm_fn: Callable[[str, list[dict[str, Any]]], dict[str, Any]] | None = None,
    extra_report_fn: Callable[[list[dict[str, Any]], dict[str, Any]], dict[str, Any]] | None = None,
    strict: bool = True,
) -> dict[str, Any]:
    """Produce a read-only structured benchmark summary covering arms, pairs, errors, and traces."""
    manifest, valid_map, error_rows, counts = validate_and_load_run(
        run_dir, expected_experiment_id=expected_experiment_id, strict=strict
    )
    rows = [valid_map[k] for k in manifest["keys"] if k in valid_map]
    if strict:
        for row in rows:
            if not isinstance(row.get(primary_metric), bool):
                raise BatchValidationError(f"Missing or invalid {primary_metric} for {row['record_key']}")
    manifest_arms = list(manifest.get("arms") or [])
    planned_by_arm = Counter(str(t.get("arm")) for t in (manifest.get("tasks") or []) if isinstance(t, dict))

    arms_summary = {
        arm: _arm_metrics(
            [r for r in rows if r.get("arm") == arm],
            expected_count=planned_by_arm.get(arm, 0),
            primary_metric=primary_metric,
            decision_field=decision_field,
            extra_arm_fn=extra_arm_fn,
            arm=arm,
        )
        for arm in manifest_arms
    }

    expected_arms_set = set(manifest_arms)
    arms_by_pair: dict[str, set[str]] = {}
    for t in manifest.get("tasks") or []:
        if isinstance(t, dict) and t.get("pair_key"):
            arms_by_pair.setdefault(str(t["pair_key"]), set())
    for r in rows:
        arms_by_pair.setdefault(pair_key_fn(r), set()).add(str(r.get("arm")))

    complete_pair_units = sum(1 for seen in arms_by_pair.values() if expected_arms_set.issubset(seen))
    incomplete_pair_units = [
        {"pair_key": pk, "present_arms": sorted(seen), "missing_arms": sorted(expected_arms_set - seen)}
        for pk, seen in sorted(arms_by_pair.items())
        if not expected_arms_set.issubset(seen)
    ]

    refs = tuple(arm for arm in ("base", "skill", "notes") if arm in expected_arms_set)
    paired = paired_exec_comparisons(
        rows,
        references=refs,
        primary_metric=primary_metric,
        pair_key_fn=pair_key_fn,
        cluster_key_fn=cluster_key_fn,
        opening_check_fn=opening_check_fn,
    ) if "exec" in expected_arms_set else {}
    if "exec" in expected_arms_set:
        for arm in manifest_arms:
            if arm.startswith("exec_"):
                paired.update(paired_exec_comparisons(
                    rows, treatment=arm, references=("exec",), primary_metric=primary_metric,
                    pair_key_fn=pair_key_fn, cluster_key_fn=cluster_key_fn, opening_check_fn=opening_check_fn,
                ))

    parse_failure_episodes = [r["record_key"] for r in rows if r.get("parse_failed")]
    no_opp_episodes = [r["record_key"] for r in rows if r.get("no_action_opportunity")]
    unresolved_error_records = [
        {"record_key": r.get("record_key"), "error": r.get("error")}
        for r in error_rows
        if str(r.get("record_key")) not in valid_map
    ]

    report: dict[str, Any] = {
        "experiment_id": manifest.get("experiment_id"),
        "upstream": manifest.get("upstream"),
        "protocol_version": manifest.get("protocol_version"),
        "run_mode": manifest.get("run_mode", "unknown"),
        "model": manifest.get("model"),
        "effort": manifest.get("effort"),
        "planned": counts["planned"],
        "completed": counts["completed"],
        "valid_paired_units": complete_pair_units,
        "expected_paired_units": len(arms_by_pair),
        "incomplete_pair_units": incomplete_pair_units,
        "exception_counts": {
            "technical_error_rows": counts["technical_error_rows"],
            "unresolved_technical_errors": counts["unresolved_technical_errors"],
            "parse_failures": len(parse_failure_episodes),
            "native_failed_calls": sum(int(r.get("native_failed_calls") or 0) for r in rows),
            "no_action_opportunity": len(no_opp_episodes),
        },
        "unresolved_errors": unresolved_error_records,
        "parse_failure_keys": parse_failure_episodes,
        "arms": arms_summary,
        "paired_comparisons": paired,
        "usage_journal": usage_report(Path(run_dir)),
        "episodes": [
            {
                "record_key": r["record_key"],
                "pair_key": pair_key_fn(r),
                "arm": r["arm"],
                primary_metric: r.get(primary_metric),
                "decisions": r.get(decision_field),
                "python_exec_calls": r.get("python_exec_calls", 0),
                "parse_failed": bool(r.get("parse_failed", False)),
                "trace": r.get("trace"),
            }
            for r in rows
        ],
    }
    if extra_report_fn is not None:
        report.update(extra_report_fn(rows, manifest))
    return report
