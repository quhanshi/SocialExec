"""Offline read-only validation, raw-event recomputation, and verifiable tables for the 5 Social-ToM benchmarks."""
from __future__ import annotations

from collections import Counter
import csv
import json
import math
from pathlib import Path
import random
from statistics import fmean, median, pstdev
from typing import Any

from socialrsi.agents.social_tom.methods import WORKSPACE_METHODS
from socialrsi.agents.social_tom.workspace_c import workspace_episode_metrics
from socialrsi.analysis.loader import (
    BatchValidationError,
    EpisodeConflictError,
    load_episode_report,
    load_manifest,
)
from socialrsi.runtime.accounting import usage_report


def _workspace_behavior(rows):
    return {
        "episodes": len(rows),
        "bash_calls": sum(int(r.get("bash_calls") or 0) for r in rows),
        "smoke_probe_bash_calls": sum(r["smoke_probe_bash_calls"] for r in rows),
        "total_bash_calls": sum(r["total_bash_calls"] for r in rows),
        "smoke_probe_task_computation_calls": sum(r["c_smoke_probe_task_computation_calls"] for r in rows),
        "unknown_calls": sum(r["c_unknown_calls"] for r in rows),
        "smoke_probe_turns": sum(int(r.get("c_smoke_probe_turns") or 0) for r in rows),
        "print_history_only_calls": sum(int(r.get("c_print_history_only_calls") or 0) for r in rows),
        "task_computation_calls": sum(int(r.get("c_task_computation_calls") or 0) for r in rows),
        "cross_turn_script_reuse_episodes": sum(1 for r in rows if r.get("c_cross_turn_script_reuse")),
        "tool_status_counts": dict(Counter(str(r.get("c_last_tool_status") or "no_call") for r in rows)),
        "post_exec_comparable_turns": sum(int(r.get("c_post_exec_comparable_turns") or 0) for r in rows),
        "post_exec_action_change_turns": (sum(int(r.get("c_post_exec_action_changes") or 0) for r in rows)
                                          if any(r.get("c_post_exec_comparable_turns") for r in rows) else None),
    }


def _cluster_bootstrap_ci(
    cluster_diffs: dict[str, list[float]],
    *,
    seed: int = 1701,
    n_boot: int = 2000,
) -> tuple[float, float] | None:
    keys = sorted(cluster_diffs)
    if not keys:
        return None
    cluster_means = [fmean(cluster_diffs[k]) for k in keys]
    if len(cluster_means) == 1:
        val = round(cluster_means[0], 4)
        return (val, val)
    rng = random.Random(seed)
    draws: list[float] = []
    n = len(cluster_means)
    for _ in range(n_boot):
        sample = [cluster_means[rng.randrange(n)] for _ in range(n)]
        draws.append(fmean(sample))
    draws.sort()
    lo = draws[max(0, int(0.025 * (n_boot - 1)))]
    hi = draws[min(n_boot - 1, int(0.975 * (n_boot - 1)))]
    return (round(lo, 4), round(hi, 4))


def _recompute_primary_from_trace(row: dict[str, Any], trace: dict[str, Any] | None) -> float | None:
    """Independently recompute primary numeric score from trace events."""
    if trace is None:
        return None
    bench = row.get("benchmark")
    events = trace.get("events") or []
    meta = trace.get("metadata") or {}

    if bench == "ct":
        init_util = meta.get("evaluated_initial_utility")
        actions_count = 0
        final_util = None
        for ev in events:
            if ev.get("kind") == "ct_action":
                actions_count += 1
            elif ev.get("kind") == "ct_terminal":
                final_util = ev.get("evaluated_final_utility")
        if init_util is None or final_util is None:
            return None
        return float(final_util) - float(init_util) - float(actions_count)

    if bench == "hanabi":
        for ev in reversed(events):
            if ev.get("kind") == "hanabi_terminal":
                fw = ev.get("fireworks")
                if not isinstance(fw, dict) or not fw or not isinstance(ev.get("life_exhausted"), bool):
                    return None
                return 0.0 if ev["life_exhausted"] else float(sum(int(v) for v in fw.values()))
        return None

    if bench == "craft":
        for ev in reversed(events):
            if ev.get("kind") == "craft_terminal":
                if ev.get("overall_progress") is not None:
                    return float(ev["overall_progress"])
        return None

    if bench == "rhs":
        role = row.get("evaluated_seat")
        total = 0.0
        rounds = 0
        for ev in events:
            if ev.get("kind") == "rhs_round":
                rounds += 1
                seeker_act = ev.get("seeker_action")
                hider_act = ev.get("hider_action")
                if seeker_act is None or hider_act is None:
                    continue
                seeker_payoff = 1.0 if int(seeker_act) == int(hider_act) else -1.0
                total += seeker_payoff if role == "seeker" else -seeker_payoff
        return total if rounds > 0 else None

    if bench == "enact":
        for ev in reversed(events):
            if ev.get("kind") == "enact_terminal":
                if isinstance(ev.get("functional_success"), bool):
                    return float(ev["functional_success"])
        return None

    return None


def _validate_manifest_and_tasks(manifest: dict[str, Any], valid_rows: dict[str, dict[str, Any]]) -> None:
    tasks = manifest.get("tasks") or []
    arms = set(manifest.get("arms") or [])
    if not tasks or not arms:
        raise BatchValidationError("Missing frozen tasks or arms in manifest")
    seen: set[tuple[str, str]] = set()
    for task in tasks:
        key = str(task["record_key"])
        pair_key = str(task["pair_key"])
        arm = str(task["arm"])
        if arm not in arms or (pair_key, arm) in seen:
            raise BatchValidationError(f"Unexpected or duplicate pair/arm in manifest for {key}")
        seen.add((pair_key, arm))
        if not task.get("run_mode") or task["run_mode"] != manifest.get("run_mode"):
            raise BatchValidationError(f"Missing or inconsistent run_mode for {key}")
        row = valid_rows.get(key)
        if row is None:
            continue
        if row.get("run_mode") != manifest.get("run_mode"):
            raise BatchValidationError(
                f"Mixed run_mode for {key}: manifest={manifest.get('run_mode')!r}, row={row.get('run_mode')!r}"
            )
        for field in (
            "record_key",
            "pair_key",
            "cluster_key",
            "benchmark",
            "protocol_version",
            "split",
            "smoke_probe_bash",
            "item_id",
            "evaluated_seat",
            "other_roles",
            "env_seed",
            "repeat",
            "arm",
            "arm_alias",
            "model",
            "reasoning_effort",
            "opening_sha256",
        ):
            if field not in task or field not in row or row[field] != task[field]:
                raise BatchValidationError(
                    f"Episode {key} differs from frozen task on {field}: {row.get(field)!r} != {task.get(field)!r}"
                )


def _write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in fieldnames})


def summarize_social_tom_run(
    run_dir: Path,
    *,
    expected_experiment_id: str | None = None,
    strict: bool = True,
    out_dir: Path | None = None,
) -> dict[str, Any]:
    """Validate, recompute scores from raw events, and build verifiable Social-ToM tables."""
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
    if len(task_keys) != len(manifest_keys) or set(task_keys) != set(manifest_keys):
        raise BatchValidationError("Manifest tasks do not match manifest keys")

    report = load_episode_report(run_path, strict_conflicts=strict)
    if strict and report.duplicate_identical_valid > 0:
        raise EpisodeConflictError(
            f"Duplicate valid episode records ({report.duplicate_identical_valid}) in {run_path / 'episodes.jsonl'}"
        )

    error_keys = {str(r.get("record_key")) for r in report.error_rows}
    unexpected = (set(report.valid) | error_keys) - set(manifest_keys)
    if unexpected:
        raise BatchValidationError(f"Unexpected episode keys outside manifest: {sorted(unexpected)[:5]}")

    if strict:
        _validate_manifest_and_tasks(manifest, report.valid)

    rows = [dict(report.valid[k]) for k in manifest_keys if k in report.valid]
    unresolved_errors = [
        {"record_key": r.get("record_key"), "error": r.get("error")}
        for r in report.error_rows
        if str(r.get("record_key")) not in report.valid
    ]

    # Load traces and recompute scores + build decision audit + trajectory examples.
    episode_table: list[dict[str, Any]] = []
    decision_audit_rows: list[dict[str, Any]] = []
    recompute_mismatches: list[dict[str, Any]] = []
    traj_updated_and_changed: dict[str, Any] | None = None
    traj_judgment_no_followup: dict[str, Any] | None = None

    verified = set()
    for r in rows:
        trace_rel = r.get("trace")
        trace_data = None
        stored_score = r.get("primary_score")
        recomputed = None
        problem = None
        try:
            if not trace_rel:
                raise ValueError("missing trace path")
            tpath = (run_path / trace_rel).resolve()
            if not tpath.is_relative_to(run_path.resolve()):
                raise ValueError("trace outside run directory")
            candidate = json.loads(tpath.read_text(encoding="utf-8"))
            for field in ("record_key", "pair_key", "arm", "benchmark", "run_mode"):
                if candidate.get(field) != r.get(field):
                    raise ValueError(f"wrong trace {field}")
            events = candidate["events"]
            bench = r["benchmark"]
            term = f"{bench}_terminal"
            if not events or events[-1]["kind"] != term or sum(e["kind"] == term for e in events) != 1:
                raise ValueError("expected one final terminal event")
            if bool(events[-1].get("parse_failed")) != bool(r.get("parse_failed")):
                raise ValueError("parse status mismatch")
            if not r.get("parse_failed"):
                if bench == "rhs" and [e["round"] for e in events if e["kind"] == "rhs_round"] != list(range(1, 51)):
                    raise ValueError("incomplete 50-round match")
                if bench == "ct" and sum(e["kind"] == "ct_action" for e in events) != events[-1]["actions_count"]:
                    raise ValueError("incomplete negotiation")
                if bench in ("craft", "hanabi") and not any(e["kind"] in ("craft_builder", "hanabi_move") for e in events):
                    raise ValueError("missing game actions")
                recomputed = _recompute_primary_from_trace(r, candidate)
                if any(v is None or not math.isfinite(float(v)) for v in (stored_score, recomputed)):
                    raise ValueError("missing or nonfinite score")
                if abs(float(recomputed) - float(stored_score)) > 1e-5:
                    raise ValueError("score mismatch")
                verified.add(r["record_key"])
            trace_data = candidate
        except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
            problem = str(exc)
            recompute_mismatches.append({"record_key": r["record_key"], "stored": stored_score,
                                         "recomputed": recomputed, "error": problem})

        scorable = r["record_key"] in verified
        native_neg = bool(scorable and float(stored_score) < 0)

        episode_table.append({
            "record_key": r["record_key"],
            "pair_key": r["pair_key"],
            "cluster_key": r["cluster_key"],
            "benchmark": r["benchmark"],
            "run_mode": r.get("run_mode"),
            "arm": r["arm"],
            "arm_alias": r.get("arm_alias", ""),
            "evaluated_seat": r.get("evaluated_seat", ""),
            "other_roles": r.get("other_roles", ""),
            "primary_score": stored_score,
            "recomputed_score": recomputed,
            "termination_reason": r.get("termination_reason", ""),
            "effective_decisions": r.get("effective_decisions", 0),
            "parse_failed": bool(r.get("parse_failed", False)),
            "technical_failed": bool(problem),
            "native_negative_outcome": native_neg,
            "failure_reason": problem or r.get("failure_reason", ""),
            "trace_path": trace_rel or "",
        })

        turns = (trace_data or {}).get("turns") or []
        if r["arm"] in WORKSPACE_METHODS:
            # Derive behavior from commands instead of trusting older classifier totals.
            r.update(workspace_episode_metrics(turns, reclassify=True))
        for idx, t in enumerate(turns):
            audit = t.get("audit") or {}
            calls = t.get("call_records") or []
            bash = audit.get("bash_audit") or []
            fb_updates = audit.get("feedback_updates") or []
            post_updated = any(u.get("status") == "observed" and u.get("score_before") != u.get("score_after") for u in fb_updates)
            dec_row = {
                "record_key": r["record_key"],
                "pair_key": r["pair_key"],
                "arm": r["arm"],
                "arm_alias": r.get("arm_alias", ""),
                "turn_idx": t.get("turn_idx", idx + 1),
                "smoke_probe": bool(audit.get("smoke_probe")),
                "bash_calls": len(bash),
                "over_preview_limit": sum(len(b.get("stdout") or "") > 1600 or len(b.get("stderr") or "") > 960 for b in bash),
                "script_reused": (audit.get("bash_summary") or {}).get("cross_turn_script_reuse"),
                "input_tokens": sum(c.get("input_tokens") or 0 for c in calls),
                "output_tokens": sum(c.get("output_tokens") or 0 for c in calls),
                "reasoning_tokens": sum(c.get("reasoning_tokens") or 0 for c in calls),
                "tool_reasoning_tokens": sum(c.get("reasoning_tokens") or 0 for c in calls if c.get("finish_reason") == "tool_calls"),
                "last_request_reasoning_tokens": calls[-1].get("reasoning_tokens") if calls else None,
                "seat_name": t.get("seat_name", r.get("evaluated_seat", "")),
                "visible_evidence_summary": t.get("visible_evidence_summary", ""),
                "explicit_judgment_or_prediction": audit.get("explicit_judgment", "unknown"),
                "proposed_action": json.dumps(audit.get("proposed_action"), ensure_ascii=False) if audit.get("proposed_action") is not None else "",
                "submitted_action": json.dumps(audit.get("submitted_action"), ensure_ascii=False) if audit.get("submitted_action") is not None else "",
                "observed_feedback": json.dumps(fb_updates, ensure_ascii=False) if fb_updates else "",
                "terminal_feedback": json.dumps(audit.get("terminal_feedback_updates", []), ensure_ascii=False),
                "post_feedback_updated": post_updated,
                "offline_ground_truth": json.dumps(t.get("offline_ground_truth"), ensure_ascii=False) if t.get("offline_ground_truth") is not None else "",
            }
            decision_audit_rows.append(dec_row)

            # Trajectory example (a): judgment updated and action changed relative to previous turn.
            if traj_updated_and_changed is None and post_updated and idx > 0:
                prev_sub = (turns[idx - 1].get("audit") or {}).get("submitted_action")
                curr_sub = audit.get("submitted_action")
                if prev_sub != curr_sub:
                    traj_updated_and_changed = {
                        "record_key": r["record_key"],
                        "arm": r["arm"],
                        "turn_idx": t.get("turn_idx", idx + 1),
                        "visible_evidence_summary": t.get("visible_evidence_summary", ""),
                        "feedback_updates": fb_updates,
                        "prev_action": prev_sub,
                        "new_action": curr_sub,
                        "primary_score": stored_score,
                    }

        # Trajectory example (b): had explicit judgment/prediction on last turn with no subsequent decision opportunity.
        if traj_judgment_no_followup is None and turns:
            last_t = turns[-1]
            last_j = (last_t.get("audit") or {}).get("explicit_judgment", "unknown")
            if last_j and last_j != "unknown":
                traj_judgment_no_followup = {
                    "record_key": r["record_key"],
                    "arm": r["arm"],
                    "turn_idx": last_t.get("turn_idx", len(turns)),
                    "explicit_judgment": last_j,
                    "submitted_action": (last_t.get("audit") or {}).get("submitted_action"),
                    "termination_reason": r.get("termination_reason", ""),
                    "primary_score": stored_score,
                }

    # Include unresolved technical error rows in episode_table (marked technical_failed=True).
    task_by_key = {t["record_key"]: t for t in manifest["tasks"]}
    for err_rec in unresolved_errors:
        rk = str(err_rec["record_key"])
        tmeta = task_by_key.get(rk, {})
        episode_table.append({
            "record_key": rk,
            "pair_key": tmeta.get("pair_key", ""),
            "cluster_key": tmeta.get("cluster_key", ""),
            "benchmark": tmeta.get("benchmark", manifest.get("benchmark", "")),
            "run_mode": manifest.get("run_mode", ""),
            "arm": tmeta.get("arm", ""),
            "arm_alias": tmeta.get("arm_alias", ""),
            "evaluated_seat": tmeta.get("evaluated_seat", ""),
            "other_roles": tmeta.get("other_roles", ""),
            "primary_score": None,
            "recomputed_score": None,
            "termination_reason": "technical_error",
            "effective_decisions": 0,
            "parse_failed": False,
            "technical_failed": True,
            "native_negative_outcome": False,
            "failure_reason": str(err_rec.get("error") or ""),
            "trace_path": "",
        })

    if recompute_mismatches and strict:
        raise BatchValidationError(f"Raw-event recomputation mismatch: {recompute_mismatches[:3]}")

    # Per-arm summary.
    manifest_arms = list(manifest.get("arms") or [])
    planned_by_arm = Counter(str(t["arm"]) for t in manifest["tasks"])
    err_by_arm = Counter(str(task_by_key.get(str(e["record_key"]), {}).get("arm", "")) for e in unresolved_errors)
    arm_rows: list[dict[str, Any]] = []
    arms_dict: dict[str, dict[str, Any]] = {}

    for arm in manifest_arms:
        group = [r for r in rows if r["arm"] == arm]
        scorable_vals = [float(r["primary_score"]) for r in group if r["record_key"] in verified]
        alias = group[0].get("arm_alias", "") if group else next((t.get("arm_alias", "") for t in manifest["tasks"] if t["arm"] == arm), "")
        entry = {
            "benchmark": manifest.get("benchmark", ""),
            "run_mode": manifest.get("run_mode", ""),
            "arm": arm,
            "arm_alias": alias,
            "planned": planned_by_arm.get(arm, 0),
            "completed": len(group),
            "scorable": len(scorable_vals),
            "technical_failures": err_by_arm.get(arm, 0) + sum(
                r["record_key"] not in verified and not r.get("parse_failed") for r in group),
            "parse_failures": sum(1 for r in group if r.get("parse_failed")),
            "no_opportunity": sum(1 for r in group if r.get("no_action_opportunity")),
            "primary_mean": round(fmean(scorable_vals), 4) if scorable_vals else None,
            "primary_std": round(pstdev(scorable_vals), 4) if len(scorable_vals) > 1 else (0.0 if scorable_vals else None),
            "primary_median": round(median(scorable_vals), 4) if scorable_vals else None,
            "mean_decisions": round(fmean(float(r.get("effective_decisions") or 0) for r in group), 4) if group else None,
            "model_calls": sum(int(r.get("model_calls") or 0) for r in group),
            "input_tokens": sum(int(r.get("input_tokens") or 0) for r in group),
            "output_tokens": sum(int(r.get("output_tokens") or 0) for r in group),
            "reasoning_tokens": sum(int(r.get("reasoning_tokens") or 0) for r in group),
            "bash_calls": sum(int(r.get("bash_calls") or 0) for r in group),
            "smoke_probe_bash_calls": sum(r.get("smoke_probe_bash_calls", 0) for r in group),
            "total_bash_calls": sum(r.get("total_bash_calls", 0) for r in group),
            "cost_usd": round(sum(float(r.get("cost_usd") or 0.0) for r in group), 6),
        }
        arm_rows.append(entry)
        arms_dict[arm] = entry

    # Paired comparisons: C vs H, C vs T, (C vs CAC for hanabi), and each non-A arm vs A.
    by_pair_arm = {(r["pair_key"], r["arm"]): r for r in rows if r["record_key"] in verified}
    all_pairs = sorted({str(t["pair_key"]) for t in manifest["tasks"]})
    arm_set = set(manifest_arms)
    target_pairs: list[tuple[str, str]] = []
    for lhs, rhs in (
        ("socialexec_bash_w", "hypothetical_minds_adapted"),
        ("socialexec_bash_w", "tom_guide_adapted"),
        ("socialexec_bash_w", "cac_hanabi"),
        ("tom_guide_adapted", "text_base"),
        ("hypothetical_minds_adapted", "text_base"),
        ("socialexec_bash_w", "text_base"),
        ("cac_hanabi", "text_base"),
    ):
        if lhs in arm_set and rhs in arm_set:
            target_pairs.append((lhs, rhs))

    # Opt-in workspace ablations, ordered B -> C -> D -> E.
    for index, lhs in enumerate(WORKSPACE_METHODS):
        for rhs in ("text_base", *WORKSPACE_METHODS[:index]):
            if lhs in arm_set and rhs in arm_set and (lhs, rhs) not in target_pairs:
                target_pairs.append((lhs, rhs))

    paired_rows: list[dict[str, Any]] = []
    paired_dict: dict[str, Any] = {}
    for lhs, rhs in target_pairs:
        diffs: list[float] = []
        cluster_diffs: dict[str, list[float]] = {}
        per_cluster_summary: list[dict[str, Any]] = []
        better = tie = worse = 0
        for pk in all_pairs:
            lr = by_pair_arm.get((pk, lhs))
            rr = by_pair_arm.get((pk, rhs))
            if lr is None or rr is None:
                continue
            if lr.get("parse_failed") or rr.get("parse_failed"):
                continue
            lv = lr.get("primary_score")
            rv = rr.get("primary_score")
            if lv is None or rv is None:
                continue
            d = float(lv) - float(rv)
            diffs.append(d)
            if d > 1e-9:
                better += 1
            elif d < -1e-9:
                worse += 1
            else:
                tie += 1
            ck = str(lr.get("cluster_key") or pk)
            cluster_diffs.setdefault(ck, []).append(d)
        for ck, vals in sorted(cluster_diffs.items()):
            per_cluster_summary.append({"cluster_key": ck, "n": len(vals), "mean_diff": round(fmean(vals), 4)})

        label = f"{lhs}_vs_{rhs}"
        ci = _cluster_bootstrap_ci(cluster_diffs)
        comp = {
            "comparison": label,
            "lhs": lhs,
            "rhs": rhs,
            "pairs": len(diffs),
            "clusters": len(cluster_diffs),
            "mean_diff": round(fmean(diffs), 4) if diffs else None,
            "better": better,
            "tie": tie,
            "worse": worse,
            "ci95_cluster_bootstrap": list(ci) if ci is not None else None,
            "cluster_diffs": per_cluster_summary,
        }
        paired_rows.append(comp)
        paired_dict[label] = comp

    # Complete paired denominator & missingness concentration.
    seen_by_pair: dict[str, set[str]] = {pk: set() for pk in all_pairs}
    for r in by_pair_arm.values():
        seen_by_pair.setdefault(r["pair_key"], set()).add(r["arm"])
    complete_pairs = sum(1 for s in seen_by_pair.values() if arm_set.issubset(s))
    incomplete_pairs = [
        {"pair_key": pk, "missing_arms": sorted(arm_set - seen)}
        for pk, seen in sorted(seen_by_pair.items())
        if not arm_set.issubset(seen)
    ]

    uj = usage_report(run_path)
    workspace_stats = {
        arm: _workspace_behavior([r for r in rows if r["arm"] == arm])
        for arm in manifest_arms if arm in WORKSPACE_METHODS
    }

    usage_table: list[dict[str, Any]] = []
    for role_name, rdata in sorted((uj.get("by_role") or {}).items()):
        usage_table.append({
            "role": role_name,
            "requests": rdata.get("requests", 0),
            "successful_requests": rdata.get("successful_requests", 0),
            "failed_requests": rdata.get("failed_requests", 0),
            "input_tokens": rdata.get("input_tokens", 0),
            "output_tokens": rdata.get("output_tokens", 0),
            "reasoning_tokens": rdata.get("reasoning_tokens", 0),
            "cost_usd": rdata.get("cost_usd", 0.0),
        })

    result = {
        "experiment_id": manifest.get("experiment_id"),
        "benchmark": manifest.get("benchmark"),
        "protocol_version": manifest.get("protocol_version"),
        "run_mode": manifest.get("run_mode"),
        "model": manifest.get("model"),
        "effort": manifest.get("effort"),
        "upstream": manifest.get("upstream"),
        "planned": len(manifest_keys),
        "completed": len(rows),
        "scorable": len(verified),
        "valid_paired_units": complete_pairs,
        "expected_paired_units": len(all_pairs),
        "incomplete_pair_units": incomplete_pairs,
        "missingness_by_arm": {
            arm: planned_by_arm.get(arm, 0) - arms_dict[arm]["scorable"]
            for arm in manifest_arms
        },
        "unresolved_errors": unresolved_errors,
        "recompute_mismatches": recompute_mismatches,
        "arms": arms_dict,
        "paired_comparisons": paired_dict,
        "workspace_c_behavior": workspace_stats.get("socialexec_bash_w", _workspace_behavior([])),
        "workspace_behavior_by_arm": workspace_stats,
        "usage_journal": uj,
        "trajectory_examples": {
            "updated_judgment_changed_action": traj_updated_and_changed or "not_found_in_run",
            "judgment_without_followup_opportunity": traj_judgment_no_followup or "not_found_in_run",
        },
    }

    if out_dir is not None:
        out_path = Path(out_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        (out_path / "summary.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        _write_csv(
            out_path / "episodes.csv",
            episode_table,
            [
                "record_key", "pair_key", "cluster_key", "benchmark", "run_mode", "arm", "arm_alias",
                "evaluated_seat", "other_roles", "primary_score", "recomputed_score", "termination_reason",
                "effective_decisions", "parse_failed", "technical_failed", "native_negative_outcome",
                "failure_reason", "trace_path",
            ],
        )
        _write_csv(
            out_path / "arm_summary.csv",
            arm_rows,
            [
                "benchmark", "run_mode", "arm", "arm_alias", "planned", "completed", "scorable",
                "technical_failures", "parse_failures", "no_opportunity", "primary_mean", "primary_std",
                "primary_median", "mean_decisions", "model_calls", "input_tokens", "output_tokens",
                "reasoning_tokens", "bash_calls", "smoke_probe_bash_calls", "total_bash_calls", "cost_usd",
            ],
        )
        _write_csv(
            out_path / "paired_comparisons.csv",
            paired_rows,
            [
                "comparison", "lhs", "rhs", "pairs", "clusters", "mean_diff",
                "better", "tie", "worse", "ci95_cluster_bootstrap", "cluster_diffs",
            ],
        )
        _write_csv(
            out_path / "usage_summary.csv",
            usage_table,
            [
                "role", "requests", "successful_requests", "failed_requests",
                "input_tokens", "output_tokens", "reasoning_tokens", "cost_usd",
            ],
        )
        _write_csv(
            out_path / "decision_audit.csv",
            decision_audit_rows,
            [
                "record_key", "pair_key", "arm", "arm_alias", "turn_idx", "seat_name",
                "smoke_probe", "bash_calls", "over_preview_limit", "script_reused",
                "input_tokens", "output_tokens", "reasoning_tokens", "tool_reasoning_tokens",
                "last_request_reasoning_tokens",
                "visible_evidence_summary", "explicit_judgment_or_prediction",
                "proposed_action", "submitted_action", "observed_feedback",
                "terminal_feedback", "post_feedback_updated", "offline_ground_truth",
            ],
        )

    return result
