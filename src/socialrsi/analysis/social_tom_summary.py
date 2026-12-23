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

from socialrsi.agents.social_tom.methods import (
    ALIAS_TO_METHOD, METHOD_DOMAIN_TOOLS, METHOD_TEXT_BASE, TEXT_VARIANTS, TRIAL_METHODS,
    UNIFIED_METHODS, WORKSPACE_METHODS,
)
from socialrsi.agents.social_tom.workspace_c import domain_metrics, summarize_bash_audit, workspace_episode_metrics
from socialrsi.analysis.program_submissions import submission_kind
from socialrsi.analysis.loader import (
    BatchValidationError,
    EpisodeConflictError,
    load_episode_report,
    load_manifest,
)
from socialrsi.runtime.accounting import usage_report
from socialrsi.runtime.storage import read_jsonl


DOMAIN_FIELDS = tuple(domain_metrics([]))
JOURNAL_FIELDS = (
    "requests", "successful_requests", "failed_requests", "input_tokens", "output_tokens",
    "cached_input_tokens", "uncached_input_tokens", "cache_reported_requests", "cache_reported_input_tokens",
    "reasoning_tokens", "cost_usd", "rate_limits", "unknown_usage", "failed_unknown_usage",
    "accepted_unknown_usage", "accepted_failed_unknown_usage", "sum_request_latency_s",
    "missing_latency", "provider_reported_usd", "estimated_usd", "accounted_usd",
    "unpriced_requests", "unpriced_successes", "rejected_unreported",
)


FORECAST_COUNTS = (
    "forecast_written", "forecast_opportunities", "forecast_received", "forecast_expired_auto",
    "forecast_mismatches",
)


def _forecast_counts(previous, audit, automatic):
    prior = previous.get("forecast_out") or ""
    delivered = audit.get("forecast_in") or ""
    return {
        "forecast_written": int(bool(audit.get("forecast_out"))),
        "forecast_opportunities": int(bool(prior)),
        "forecast_received": int(bool(prior) and not automatic and prior == delivered),
        "forecast_expired_auto": int(bool(prior) and automatic and not delivered),
        "forecast_mismatches": int(delivered != ("" if automatic else prior)),
    }


def _forecast_contrast(arms, pairs, by_pair_arm):
    return _four_way(arms, pairs, by_pair_arm, ("S0", "S4", "S5", "S6"))


def _four_way(arms, pairs, by_pair_arm, aliases):
    """Interaction on the same complete four-arm units, never subtract unmatched pair means."""
    methods = [ALIAS_TO_METHOD[a] for a in aliases]
    if not set(methods).issubset(arms):
        return None
    groups = {}
    for key in pairs:
        rows = [by_pair_arm.get((key, a)) for a in methods]
        if any(not r or r.get("parse_failed") or r.get("primary_score") is None for r in rows):
            continue
        base, first, second, both = (float(r["primary_score"]) for r in rows)
        group = groups.setdefault(str(rows[0].get("cluster_key") or key), [])
        group.append((second - base, both - first, first - base, both - second, (both - first) - (second - base)))
    rows = [v for group in groups.values() for v in group]
    a, b, c, d = aliases
    columns = (f"{c}-{a}", f"{d}-{b}", f"{b}-{a}", f"{d}-{c}", f"({d}-{b})-({c}-{a})")
    return {"units": len(rows), "clusters": len(groups),
            "mean_differences": {k: round(fmean(v[i] for v in rows), 6) if rows else None
                                 for i, k in enumerate(columns)}}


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
        if role not in ("seeker", "hider"):
            return None
        total = 0.0
        rounds = 0
        for ev in events:
            if ev.get("kind") == "rhs_round":
                rounds += 1
                seeker_act = ev.get("seeker_action")
                hider_act = ev.get("hider_action")
                if any(type(bit) is not int or bit not in (0, 1) for bit in (seeker_act, hider_act)):
                    return None
                seeker_payoff = 1.0 if seeker_act == hider_act else -1.0
                total += seeker_payoff if role == "seeker" else -seeker_payoff
        return total if rounds > 0 else None

    if bench == "enact":
        for ev in reversed(events):
            if ev.get("kind") == "enact_terminal":
                if isinstance(ev.get("functional_success"), bool):
                    return float(ev["functional_success"])
        return None

    return None


def _check_hanabi_moves(events: list[dict[str, Any]]) -> None:
    """Reconcile the native two-player game's counters with the scoring terminal."""
    moves = [ev for ev in events if ev["kind"] == "hanabi_move"]
    lives, points = 3, 0
    for i, move in enumerate(moves, 1):
        lost = move["life_lost"]
        played = move["move"]["action_type"] == "PLAY"
        if lives <= 0 or move["turn"] != i or type(lost) is not bool or (lost and not played):
            raise ValueError(f"invalid Hanabi move at turn {i}")
        lives -= int(lost)
        points += int(played and not lost)
        if lives != move["life_tokens"] or points != sum(move["fireworks"].values()):
            raise ValueError(f"inconsistent Hanabi counters at turn {i}")
    end = events[-1]
    if not moves or moves[-1]["fireworks"] != end["fireworks"] or (lives == 0) != end["life_exhausted"]:
        raise ValueError("inconsistent Hanabi terminal")
    if end.get("end_of_game_status") == "NOT_FINISHED":
        raise ValueError("nonterminal Hanabi game")
    if "deck_size" in end:
        if end["deck_size"] != moves[-1].get("deck_size"):
            raise ValueError("inconsistent Hanabi terminal deck")
        if lives > 0 and points != 25 and end["deck_size"] != 0:
            raise ValueError("premature Hanabi terminal")


_PAIRED_FIELDS = (
    "cluster_key", "benchmark", "protocol_version", "split", "item_id", "evaluated_seat",
    "other_roles", "env_seed", "repeat", "model", "reasoning_effort", "opening_sha256",
)


def _validate_manifest_and_tasks(manifest: dict[str, Any], valid_rows: dict[str, dict[str, Any]]) -> None:
    tasks = manifest.get("tasks") or []
    arms = set(manifest.get("arms") or [])
    if not tasks or not arms:
        raise BatchValidationError("Missing frozen tasks or arms in manifest")
    if len(arms) != len(manifest["arms"]):
        raise BatchValidationError("Duplicate arm in frozen manifest")
    groups: dict[str, dict[str, Any]] = {}
    seen: set[tuple[str, str]] = set()
    for task in tasks:
        key = str(task["record_key"])
        pair_key = str(task["pair_key"])
        arm = str(task["arm"])
        if arm not in arms or (pair_key, arm) in seen:
            raise BatchValidationError(f"Unexpected or duplicate pair/arm in manifest for {key}")
        if arm == "frozen_policy" and (not task.get("program_sha256") or
                                       task["program_sha256"] != manifest.get("frozen_program_sha256")):
            raise BatchValidationError(f"Missing or mixed frozen policy for {key}")
        expected = manifest.get("initial_workspace_sha256") if arm == "socialexec" else None
        if task.get("initial_workspace_sha256") != expected:
            raise BatchValidationError(f"Missing or mixed initial workspace for {key}")
        seen.add((pair_key, arm))
        first = groups.setdefault(pair_key, task)
        for field in _PAIRED_FIELDS:
            if field not in task or task[field] != first[field]:
                raise BatchValidationError(f"Missing or unpaired {field} for {key}")
        if not task.get("run_mode") or task["run_mode"] != manifest.get("run_mode"):
            raise BatchValidationError(f"Missing or inconsistent run_mode for {key}")
        row = valid_rows.get(key)
        if row is None:
            continue
        if row.get("run_mode") != manifest.get("run_mode"):
            raise BatchValidationError(
                f"Mixed run_mode for {key}: manifest={manifest.get('run_mode')!r}, row={row.get('run_mode')!r}"
            )
        if task.get("model_free") and (row.get("model_calls") != 0 or row.get("model_free") is not True):
            raise BatchValidationError(f"Invalid model-free episode accounting for {key}")
        if row.get("program_sha256") != task.get("program_sha256"):
            raise BatchValidationError(f"Frozen policy differs from episode for {key}")
        if row.get("initial_workspace_sha256") != task.get("initial_workspace_sha256"):
            raise BatchValidationError(f"Initial workspace differs from episode for {key}")
        for field in (*_PAIRED_FIELDS, "record_key", "pair_key", "smoke_probe_bash", "arm", "arm_alias"):
            if field not in task or field not in row or row[field] != task[field]:
                raise BatchValidationError(
                    f"Episode {key} differs from frozen task on {field}: {row.get(field)!r} != {task.get(field)!r}"
                )
    # Missing results are normal for paused jobs. Missing planned arms would
    # change the comparison population even after a successful resume.
    if len(seen) != len(groups) * len(arms):
        raise BatchValidationError("Incomplete pair/arm grid in frozen manifest")


_PAIR_COUNTS = ("planned_pairs", "lhs_only", "rhs_only", "neither_valid")
_PAIR_COSTS = ("lhs_input_tokens", "lhs_output_tokens", "rhs_input_tokens", "rhs_output_tokens",
               "weighted_ratio_4", "weighted_ratio_5")


def _pair_costs(matches):
    """Episode totals on this contrast's intersection, excluding aborted attempts."""
    result = {}
    for i, side in enumerate(("lhs", "rhs")):
        for field in ("input_tokens", "output_tokens"):
            values = [pair[i].get(field) for pair in matches]
            result[f"{side}_{field}"] = sum(values) if values and None not in values else None
    if None not in result.values():
        for weight in (4, 5):
            lhs = result["lhs_input_tokens"] + weight * result["lhs_output_tokens"]
            rhs = result["rhs_input_tokens"] + weight * result["rhs_output_tokens"]
            result[f"weighted_ratio_{weight}"] = round(lhs / rhs, 6) if rhs else None
    return {field: result.get(field) for field in _PAIR_COSTS}


_LOGICAL_FIELDS = ("model_calls", "input_tokens", "output_tokens", "reasoning_tokens", "tool_calls")
_RESUMED_FIELDS = ("resumed_decisions", *("resumed_" + k for k in _LOGICAL_FIELDS))


def _episode_usage(tasks, completed, verified, matched_pairs, receipts):
    """One row per planned key, plus any unassigned transport usage.

    A resumed decision is already included in the logical episode. It is
    never a new physical request and should not be added to either total.
    """
    for key in dict.fromkeys([*tasks, *receipts]):
        task, entry, journal = tasks.get(key), completed.get(key), receipts.get(key)
        if task is None:
            status = "unmapped"
        elif key in verified:
            status = "matched" if task["pair_key"] in matched_pairs else "valid_unmatched"
        else:
            status = "unscorable" if entry else "unfinished"
        row = dict(record_key=key, status=status,
                   **{k: (task or {}).get(k) for k in ("pair_key", "arm", "arm_alias", "other_roles")})
        row.update({k: (entry or {}).get(k) for k in _LOGICAL_FIELDS})
        row.update({k: entry.get(k, 0) if entry else None for k in _RESUMED_FIELDS})
        row.update({"journal_" + k: (journal or {}).get(k) for k in JOURNAL_FIELDS})
        if entry and journal and journal["requests"] and not journal["unknown_usage"]:
            for field in ("input_tokens", "output_tokens"):
                if row[field] is not None:
                    row["journal_minus_episode_" + field] = journal[field] - row[field]
        yield row


def _matched_profiles(tasks, by_pair_arm, arms):
    """Compare cost and score on the same units, including in a running job."""
    groups: dict[str | None, set[str]] = {None: set()}
    for task in tasks:
        groups[None].add(task["pair_key"])
        groups.setdefault(str(task["other_roles"]), set()).add(task["pair_key"])
    result = []
    for other, planned in groups.items():
        keys = sorted(p for p in planned if all((p, arm) in by_pair_arm for arm in arms))
        for arm in arms:
            rows = [by_pair_arm[p, arm] for p in keys]
            profile = dict(arm=arm, other_roles=other, scope="overall" if other is None else "by_partner",
                           planned=len(planned), pairs=len(keys))
            for field in ("primary_score", "model_calls", "input_tokens", "output_tokens",
                          "reasoning_tokens", "effective_decisions", "elapsed_s"):
                values = [r.get(field) for r in rows]
                profile["mean_" + field] = (
                    round(fmean(values), 4) if values and None not in values else None
                )
            result.append(profile)
    return result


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
    result, _ = _summarize_snapshot(run_dir, expected_experiment_id=expected_experiment_id,
                                    strict=strict, out_dir=out_dir)
    return result


def _summarize_snapshot(
    run_dir: Path,
    *,
    expected_experiment_id: str | None = None,
    strict: bool = True,
    out_dir: Path | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Keep the same completed rows for summary and workspace analysis during live writes."""
    # audit_run uses this validator. Only call its lower-level turn reader here.
    from socialrsi.analysis.social_tom_work import CHECKS, POLICY, TRIALS, audit_turns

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

    # Even a diagnostic report cannot pick the winner of duplicate attempts.
    report = load_episode_report(run_path)
    if report.duplicate_identical_valid > 0:
        raise EpisodeConflictError(
            f"Duplicate valid episode records ({report.duplicate_identical_valid}) in {run_path / 'episodes.jsonl'}"
        )

    error_keys = {str(r.get("record_key")) for r in report.error_rows}
    unexpected = (set(report.valid) | error_keys) - set(manifest_keys)
    if unexpected:
        raise BatchValidationError(f"Unexpected episode keys outside manifest: {sorted(unexpected)[:5]}")

    _validate_manifest_and_tasks(manifest, report.valid)

    rows = [dict(report.valid[k]) for k in manifest_keys if k in report.valid]
    # Several failed attempts may refer to a single planned episode. Count it
    # once until it succeeds, and retain attempt totals separately.
    failed_attempts = Counter(str(r["record_key"]) for r in report.error_rows)
    last_errors = {str(r["record_key"]): r["error"] for r in report.error_rows}
    unresolved_errors = [
        {"record_key": key, "error": error, "attempts": failed_attempts[key]}
        for key, error in last_errors.items() if key not in report.valid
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
            if r.get("program_sha256") and any(
                turn.get("audit", {}).get("policy_sha256") != r["program_sha256"]
                for turn in candidate["turns"]
            ):
                raise ValueError("Trace uses a different frozen program")
            if any(turn.get("audit", {}).get("initial_workspace_sha256") != r.get("initial_workspace_sha256")
                   for turn in candidate["turns"]):
                raise ValueError("Trace uses a different initial workspace")
            bench = r["benchmark"]
            term = f"{bench}_terminal"
            if not events or events[-1]["kind"] != term or sum(e["kind"] == term for e in events) != 1:
                raise ValueError("expected one final terminal event")
            if bool(events[-1].get("parse_failed")) != bool(r.get("parse_failed")):
                raise ValueError("parse status mismatch")
            if not r.get("parse_failed"):
                if bench == "rhs" and [e["round"] for e in events if e["kind"] == "rhs_round"] != list(range(1, 51)):
                    raise ValueError("incomplete 50-round match")
                if bench == "ct":
                    actions = [e["action_idx"] for e in events if e["kind"] == "ct_action"]
                    if not actions or actions != list(range(1, events[-1]["actions_count"] + 1)):
                        raise ValueError("incomplete negotiation")
                if bench == "hanabi":
                    _check_hanabi_moves(events)
                if bench == "craft" and not any(e["kind"] == "craft_builder" for e in events):
                    raise ValueError("missing game actions")
                recomputed = _recompute_primary_from_trace(r, candidate)
                if bench == "rhs" and recomputed != events[-1]["cumulative_payoff"]:
                    raise ValueError("inconsistent game payoff")
                if any(v is None or not math.isfinite(float(v)) for v in (stored_score, recomputed)):
                    raise ValueError("missing or nonfinite score")
                if abs(float(recomputed) - float(stored_score)) > 1e-5:
                    raise ValueError("score mismatch")
                verified.add(r["record_key"])
            trace_data = candidate
        except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError) as exc:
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
        # Trial-only episodes and pre-dispatch policy errors may have no policy_event.
        needs_work_audit = r.get("arm") in (*TRIAL_METHODS, *UNIFIED_METHODS) or any(
            audit.get("policy_rejections") or any(
                e.get("policy_event") or "trials.json" in (e.get("input_sha256") or {})
                or "trials" in (e.get("command") or "") for e in audit.get("bash_audit") or []
            ) for audit in (t.get("audit") or {} for t in turns)
        )
        policy_rows = audit_turns(turns) if needs_work_audit else None
        model_turns = []
        replay_count = 0
        saved_files = set()
        for idx, t in enumerate(turns):
            audit = t.get("audit") or {}
            calls = t.get("call_records") or []
            entries = audit.get("bash_audit") or []
            waits = [e.get("docker_queue_wait_s") for e in entries]
            waits = [v for v in waits if type(v) in (int, float) and math.isfinite(v) and v >= 0]
            policy = next(policy_rows) if policy_rows is not None else {}
            automatic = bool(policy.get("policy_auto_accepted"))
            # A scheduled rule can abstain or fail and then be replaced in the
            # same decision. Only the replay itself is outside model control.
            replay = [e for e in entries if e.get("policy_event") == "replay"]
            bash = [e for e in entries if e.get("policy_event") != "replay"]
            replay_count += len(replay)
            replay_reuse = bool(replay and summarize_bash_audit(
                replay, prior_written_files=saved_files
            )["cross_turn_script_reuse"])
            for event in replay:
                saved_files.difference_update(event.get("deleted") or [])
                saved_files.update(event.get("changed") or {})
            evidence = summarize_bash_audit(bash, prior_written_files=saved_files)
            has_script = not automatic and any(path.endswith((".py", ".sh")) for path in saved_files)
            for event in bash:
                saved_files.difference_update(event.get("deleted") or [])
                saved_files.update(event.get("changed") or {})
            if not automatic:
                model_turns.append({"audit": {**audit, "bash_summary": evidence}} if "bash_audit" in audit else t)
            kind = submission_kind(bash)
            if kind is None and audit.get("program_submitted") and not automatic:
                kind = "unknown"
            classes = evidence["classifications"]
            first_tool = next((i for i, c in enumerate(calls) if c.get("finish_reason") == "tool_calls"), None)
            followups = calls[first_tool + 1:] if first_tool is not None else []
            fb_updates = audit.get("feedback_updates") or []
            post_updated = any(u.get("status") == "observed" and u.get("score_before") != u.get("score_after") for u in fb_updates)
            dec_row = {
                "record_key": r["record_key"],
                "pair_key": r["pair_key"],
                "arm": r["arm"],
                "arm_alias": r.get("arm_alias", ""),
                "turn_idx": t.get("turn_idx", idx + 1),
                "smoke_probe": bool(audit.get("smoke_probe")),
                "bash_calls": evidence["bash_calls"],
                "total_bash_calls": len(entries),
                **domain_metrics(audit.get("domain_audit", [])),
                "docker_queue_measured_calls": len(waits),
                "docker_queue_wait_s": math.fsum(waits) if waits else None,
                **{key: policy.get(key, 0) for key in (*POLICY, *TRIALS, *CHECKS)},
                "policy_auto_action_origin": policy.get("policy_auto_action_origin"),
                "policy_replay_script_reused": replay_reuse,
                "decision_elapsed_s": t.get("decision_elapsed_s"),
                "soft_output_target": audit.get("soft_output_target"),
                "model_calls": len(calls),
                "program_submitted": False if automatic else audit.get("program_submitted"),
                "submission_kind": kind,
                "prior_computation": any(
                    c in ("task_computation", "script_execution") for c in classes[:-1]
                ) if kind else None,
                "read_only_calls": classes.count("print_history_only"),
                "computation_calls": classes.count("task_computation"),
                "script_calls": classes.count("script_execution"),
                "prior_script_available": has_script if "bash_audit" in audit else None,
                "program_rejections": sum(e.get("submission") == "rejected" for e in bash),
                "requested_efforts": ",".join(c.get("requested_effort") or "unknown" for c in calls),
                "post_tool_model_calls": len(followups),
                "post_tool_input_tokens": sum(c.get("input_tokens") or 0 for c in followups),
                "post_tool_output_tokens": sum(c.get("output_tokens") or 0 for c in followups),
                "post_tool_reasoning_tokens": sum(c.get("reasoning_tokens") or 0 for c in followups),
                "over_preview_limit": sum(b.get("preview_clipped", len(b.get("stdout") or "") > 1600
                                                  or len(b.get("stderr") or "") > 960) for b in entries),
                "script_reused": (evidence if "bash_audit" in audit else audit.get("bash_summary") or {}).get("cross_turn_script_reuse"),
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
            previous = (turns[idx - 1].get("audit") or {}) if idx else {}
            dec_row.update(_forecast_counts(previous, audit, automatic))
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

        if r["arm"] in WORKSPACE_METHODS or r["arm"] == METHOD_DOMAIN_TOOLS:
            # Reuse the reclassified model commands, keeping resource totals inclusive.
            r.update(workspace_episode_metrics(model_turns))
            r["total_bash_calls"] += replay_count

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
    # Keep episode totals separate from physical attempts, including retries
    # and requests for episodes that have not produced a trace.
    uj = usage_report(run_path, arm_by_key={key: t["arm"] for key, t in task_by_key.items()},
                      include_records=out_dir is not None)
    receipts = uj.pop("by_record", {})

    for arm in manifest_arms:
        journal = uj.get("by_arm", {}).get(arm, {})
        cost = journal.get("cost_usd")
        if not journal.get("requests") and manifest.get("run_mode") == "offline_scripted":
            cost = 0.0
        group = [r for r in rows if r["arm"] == arm]
        decisions = [d for d in decision_audit_rows if d["arm"] == arm]
        seconds = [d["decision_elapsed_s"] for d in decisions if d["decision_elapsed_s"] is not None]
        waits = [d["docker_queue_wait_s"] for d in decisions if d["docker_queue_wait_s"] is not None]
        targeted = [d for d in decisions if d["soft_output_target"] is not None]
        voluntary = [d for d in decisions if not d["smoke_probe"] and not d["policy_auto_accepted"]]
        scorable_vals = [float(r["primary_score"]) for r in group if r["record_key"] in verified]
        alias = group[0].get("arm_alias", "") if group else next((t.get("arm_alias", "") for t in manifest["tasks"] if t["arm"] == arm), "")
        entry = {
            "benchmark": manifest.get("benchmark", ""),
            "run_mode": manifest.get("run_mode", ""),
            "arm": arm,
            "arm_alias": alias,
            "planned": planned_by_arm.get(arm, 0),
            "completed": len(group),
            "resumed_episodes": sum(bool(r.get("resumed_decisions")) for r in group),
            **{k: sum(int(r.get(k) or 0) for r in group) for k in _RESUMED_FIELDS},
            "scorable": len(scorable_vals),
            "technical_failures": err_by_arm.get(arm, 0) + sum(
                r["record_key"] not in verified and not r.get("parse_failed") for r in group),
            "parse_failures": sum(1 for r in group if r.get("parse_failed")),
            "no_opportunity": sum(1 for r in group if r.get("no_action_opportunity")),
            "primary_mean": round(fmean(scorable_vals), 4) if scorable_vals else None,
            "primary_std": round(pstdev(scorable_vals), 4) if len(scorable_vals) > 1 else (0.0 if scorable_vals else None),
            "primary_median": round(median(scorable_vals), 4) if scorable_vals else None,
            "mean_decisions": round(fmean(float(r.get("effective_decisions") or 0) for r in group), 4) if group else None,
            "mean_decision_s": round(fmean(seconds), 3) if seconds else None,
            "median_decision_s": round(median(seconds), 3) if seconds else None,
            "program_submissions": sum(bool(d["program_submitted"]) for d in decisions),
            "total_program_submissions": sum(bool(d["program_submitted"]) + d["policy_auto_accepted"] for d in decisions),
            **{k: sum(d[k] for d in decisions) for k in FORECAST_COUNTS},
            "total_program_rejections": sum(d["program_rejections"] + d["policy_auto_failures"] for d in decisions),
            "voluntary_turns": len(voluntary),
            **{key: sum(d[key] for d in decisions) for key in (*POLICY, *CHECKS)},
            **{key: sum(d[key] for d in voluntary) for key in TRIALS},
            "policy_replay_script_reuse_turns": sum(d["policy_replay_script_reused"] for d in decisions),
            "submission_kinds": dict(Counter(d["submission_kind"] for d in decisions if d["submission_kind"])),
            "submissions_after_computation": sum(bool(d["prior_computation"]) for d in decisions),
            "script_available_turns": sum(bool(d["prior_script_available"]) for d in voluntary),
            "script_reuse_turns": sum(bool(d["script_reused"]) for d in voluntary),
            "decisions_over_soft_target": sum(
                d["output_tokens"] > d["soft_output_target"] for d in targeted
            ) if targeted else None,
            "program_rejections": sum(d["program_rejections"] for d in decisions),
            "post_tool_model_calls": sum(d["post_tool_model_calls"] for d in decisions),
            "docker_queue_measured_calls": sum(d["docker_queue_measured_calls"] for d in decisions),
            "docker_queue_wait_s": math.fsum(waits) if waits else None,
            "post_tool_input_tokens": sum(d["post_tool_input_tokens"] for d in decisions),
            "post_tool_output_tokens": sum(d["post_tool_output_tokens"] for d in decisions),
            "post_tool_reasoning_tokens": sum(d["post_tool_reasoning_tokens"] for d in decisions),
            "model_calls": sum(int(r.get("model_calls") or 0) for r in group),
            "input_tokens": sum(int(r.get("input_tokens") or 0) for r in group),
            "output_tokens": sum(int(r.get("output_tokens") or 0) for r in group),
            "reasoning_tokens": sum(int(r.get("reasoning_tokens") or 0) for r in group),
            "bash_calls": sum(int(r.get("bash_calls") or 0) for r in group),
            "smoke_probe_bash_calls": sum(r.get("smoke_probe_bash_calls", 0) for r in group),
            "total_bash_calls": sum(r.get("total_bash_calls", 0) for r in group),
            **{k: sum(d[k] for d in decisions) for k in DOMAIN_FIELDS},
            "cost_usd": cost,
            **{f"journal_{k}": journal.get(k) for k in JOURNAL_FIELDS if k != "cost_usd"},
        }
        arm_rows.append({**entry, "submission_kinds": json.dumps(entry["submission_kinds"], sort_keys=True)})
        arms_dict[arm] = entry

    # Paired comparisons: C vs H, C vs T, (C vs CAC for hanabi), and each non-A arm vs A.
    by_pair_arm = {(r["pair_key"], r["arm"]): r for r in rows if r["record_key"] in verified}
    exclusions = []
    for task in manifest["tasks"]:
        key = task["record_key"]
        if key in verified:
            continue
        if key in report.valid:
            reason = "parse_failed" if report.valid[key].get("parse_failed") else "unverified_result"
        else:
            reason = "unresolved_error" if key in last_errors else "pending"
        exclusions.append({k: task.get(k) for k in ("pair_key", "record_key", "arm", "other_roles")} |
                          {"reason": reason})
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

    # Pair text variants and workspace arms with earlier controls, independent of CLI ordering.
    variants = (*TEXT_VARIANTS, METHOD_DOMAIN_TOOLS, *WORKSPACE_METHODS)
    for index, lhs in enumerate(variants):
        for rhs in (METHOD_TEXT_BASE, *variants[:index]):
            if lhs in arm_set and rhs in arm_set and (lhs, rhs) not in target_pairs:
                target_pairs.append((lhs, rhs))

    paired_rows: list[dict[str, Any]] = []
    paired_dict: dict[str, Any] = {}
    for lhs, rhs in target_pairs:
        diffs: list[float] = []
        cluster_diffs: dict[str, list[float]] = {}
        per_cluster_summary: list[dict[str, Any]] = []
        better = tie = worse = 0
        matches = []
        lhs_only = rhs_only = neither = 0
        for pk in all_pairs:
            lr = by_pair_arm.get((pk, lhs))
            rr = by_pair_arm.get((pk, rhs))
            if lr is None or rr is None:
                lhs_only += int(lr is not None)
                rhs_only += int(rr is not None)
                neither += int(lr is None and rr is None)
                continue
            # by_pair_arm contains only verified native scores.
            matches.append((lr, rr))
            lv, rv = lr["primary_score"], rr["primary_score"]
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
            "planned_pairs": len(all_pairs),
            "lhs_only": lhs_only,
            "rhs_only": rhs_only,
            "neither_valid": neither,
            **_pair_costs(matches),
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
    matched_pairs = {pk for pk, s in seen_by_pair.items() if arm_set.issubset(s)}
    complete_pairs = len(matched_pairs)
    profiles = _matched_profiles(manifest["tasks"], by_pair_arm, manifest_arms)
    incomplete_pairs = [
        {"pair_key": pk, "missing_arms": sorted(arm_set - seen)}
        for pk, seen in sorted(seen_by_pair.items())
        if not arm_set.issubset(seen)
    ]

    workspace_stats = {
        arm: {**_workspace_behavior([r for r in rows if r["arm"] == arm]),
              **{k: arms_dict[arm][k] for k in (*POLICY, *TRIALS, "policy_replay_script_reuse_turns")}}
        for arm in manifest_arms if arm in WORKSPACE_METHODS
    }

    usage_table = [{"role": role, **data} for role, data in sorted(uj.get("by_role", {}).items())]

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
        "forecast_contrast": _forecast_contrast(arm_set, all_pairs, by_pair_arm),
        "socialexec_contrast": _four_way(arm_set, all_pairs, by_pair_arm,
                                         ("A", "DomainTools", "SocialExec", "SocialExec+Domain")),
        "expected_paired_units": len(all_pairs),
        "incomplete_pair_units": incomplete_pairs,
        "missingness_by_arm": {
            arm: planned_by_arm.get(arm, 0) - arms_dict[arm]["scorable"]
            for arm in manifest_arms
        },
        "unresolved_errors": unresolved_errors,
        # Legacy field counts final scheduler error rows, not every worker exception.
        "failed_episode_attempts": len(report.error_rows),
        "episode_error_rows": len(report.error_rows),
        "logged_failed_worker_attempts": (
            sum(1 for _ in read_jsonl(run_path / "attempt_errors.jsonl"))
            if (run_path / "attempt_errors.jsonl").is_file() else None
        ),
        "matched_profiles": profiles,
        "scoring_exclusions": exclusions,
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
        _write_csv(out_path / "matched_profiles.csv", profiles, list(profiles[0]))
        _write_csv(out_path / "episode_usage.csv",
                   list(_episode_usage(task_by_key, report.valid, verified, matched_pairs, receipts)),
                   ["record_key", "pair_key", "arm", "arm_alias", "other_roles", "status",
                    *_LOGICAL_FIELDS, *_RESUMED_FIELDS, *("journal_" + k for k in JOURNAL_FIELDS),
                    "journal_minus_episode_input_tokens", "journal_minus_episode_output_tokens"])
        _write_csv(out_path / "scoring_exclusions.csv", exclusions,
                   ["pair_key", "record_key", "arm", "other_roles", "reason"])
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
                "resumed_episodes", *_RESUMED_FIELDS,
                "technical_failures", "parse_failures", "no_opportunity", "primary_mean", "primary_std",
                "primary_median", "mean_decisions", "model_calls", "input_tokens", "output_tokens",
                "mean_decision_s", "median_decision_s", "program_submissions", "program_rejections", "decisions_over_soft_target",
                "submission_kinds", "submissions_after_computation", "script_available_turns", "script_reuse_turns",
                "total_program_submissions", "total_program_rejections", "voluntary_turns",
                *POLICY, *TRIALS, *CHECKS, *FORECAST_COUNTS, "policy_replay_script_reuse_turns",
                "post_tool_model_calls", "post_tool_input_tokens", "post_tool_output_tokens", "post_tool_reasoning_tokens",
                "reasoning_tokens", "bash_calls", "smoke_probe_bash_calls", "total_bash_calls", *DOMAIN_FIELDS, "cost_usd",
                "docker_queue_measured_calls", "docker_queue_wait_s",
                *(f"journal_{k}" for k in JOURNAL_FIELDS if k != "cost_usd"),
            ],
        )
        _write_csv(
            out_path / "paired_comparisons.csv",
            paired_rows,
            [
                "comparison", "lhs", "rhs", "pairs", "clusters", "mean_diff",
                "better", "tie", "worse", "ci95_cluster_bootstrap", "cluster_diffs",
                *_PAIR_COUNTS, *_PAIR_COSTS,
            ],
        )
        _write_csv(
            out_path / "usage_summary.csv",
            usage_table,
            ["role", *JOURNAL_FIELDS],
        )
        _write_csv(
            out_path / "decision_audit.csv",
            decision_audit_rows,
            [
                "record_key", "pair_key", "arm", "arm_alias", "turn_idx", "seat_name",
                "smoke_probe", "bash_calls", *DOMAIN_FIELDS, "over_preview_limit", "script_reused",
                "total_bash_calls", *POLICY, *TRIALS, *CHECKS, *FORECAST_COUNTS, "policy_auto_action_origin", "policy_replay_script_reused",
                "docker_queue_measured_calls", "docker_queue_wait_s",
                "decision_elapsed_s", "soft_output_target", "model_calls", "program_submitted", "program_rejections", "requested_efforts",
                "submission_kind", "prior_computation", "read_only_calls", "computation_calls", "script_calls", "prior_script_available",
                "post_tool_model_calls", "post_tool_input_tokens", "post_tool_output_tokens", "post_tool_reasoning_tokens",
                "input_tokens", "output_tokens", "reasoning_tokens", "tool_reasoning_tokens",
                "last_request_reasoning_tokens",
                "visible_evidence_summary", "explicit_judgment_or_prediction",
                "proposed_action", "submitted_action", "observed_feedback",
                "terminal_feedback", "post_feedback_updated", "offline_ground_truth",
            ],
        )

    return result, rows
