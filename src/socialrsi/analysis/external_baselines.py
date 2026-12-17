"""Offline read-only summary and paired comparison for Chapter 5 external baselines.

Strictly offline: never imports agents, experiments, model adapters, or SDKs.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Sequence

from socialrsi.analysis.loader import load_manifest, load_valid_episodes
from socialrsi.analysis.stats import paired_contingency, scenario_cluster_summary, workspace_action_totals
from socialrsi.runtime.accounting import usage_report

DEFAULT_REFERENCE_ARMS = ("base", "skill", "notes", "exec")


def summarize_external_baselines(
    run_dir: Path,
    *,
    baseline_arm: str | None = None,
    reference_arms: Sequence[str] = DEFAULT_REFERENCE_ARMS,
) -> dict[str, Any]:
    """Summarize completed episodes, per-arm/dimension/environment rates, diagnostics, and paired comparisons."""
    run_dir = Path(run_dir)
    manifest = load_manifest(run_dir) or {}
    valid = load_valid_episodes(run_dir)
    rows = list(valid.values())

    by_arm: dict[str, dict[str, int | float | None]] = {}
    by_dimension: dict[str, dict[str, dict[str, int | float | None]]] = defaultdict(dict)
    by_environment: dict[str, dict[str, dict[str, int | float | None]]] = defaultdict(dict)
    process_metrics: dict[str, dict[str, Any]] = {}

    grouped_arm: dict[str, list[dict[str, Any]]] = defaultdict(list)
    grouped_dim_arm: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    grouped_env_arm: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)

    for row in rows:
        arm = str(row.get("arm") or "unknown")
        dim = str(row.get("dimension") or "unknown")
        env = str(row.get("environment") or "unknown")
        grouped_arm[arm].append(row)
        grouped_dim_arm[(dim, arm)].append(row)
        grouped_env_arm[(env, arm)].append(row)

    def _rate(items: list[dict[str, Any]]) -> dict[str, int | float | None]:
        n = len(items)
        passed = sum(bool(r.get("pass")) for r in items)
        return {
            "episodes": n,
            "passed": passed,
            "pass_rate": round(passed / n, 4) if n else None,
        }

    for arm, items in sorted(grouped_arm.items()):
        by_arm[arm] = _rate(items)
        by_arm[arm].update(workspace_action_totals(items))
        n = len(items)
        turns = max(1, sum(int(r.get("method_turns") or 0) for r in items))

        step_kinds: Counter[str] = Counter()
        first_failures: Counter[str] = Counter()
        voi_fb_reasons: dict[str, int] = defaultdict(int)
        for r in items:
            step_kinds.update(r.get("codeact_step_kinds") or {})
            first_failures.update(r.get("voi_first_failure_reasons") or {})
            for k, v in (r.get("voi_fallback_reasons") or {}).items():
                voi_fb_reasons[str(k)] += int(v)

        sr_gen = sum(int(r.get("sr_generate_count") or 0) for r in items)
        sr_fb = sum(int(r.get("sr_feedback_count") or 0) for r in items)
        sr_acc = sum(int(r.get("sr_accept_count") or 0) for r in items)
        sr_rev_sug = sum(int(r.get("sr_revise_suggested_count") or 0) for r in items)
        sr_ref = sum(int(r.get("sr_refine_count") or 0) for r in items)
        sr_chg = sum(int(r.get("sr_refine_changed_count") or 0) for r in items)
        sr_skip = sum(int(r.get("sr_refine_skipped_count") or 0) for r in items)

        ca_zero = sum(int(r.get("codeact_zero_code_turns") or 0) for r in items)
        ca_act = sum(int(r.get("codeact_code_action_turns") or 0) for r in items)
        ca_fin = sum(int(r.get("codeact_code_final_turns") or 0) for r in items)
        ca_plain = sum(int(r.get("codeact_plain_text_turns") or 0) for r in items)
        ca_fail = sum(int(r.get("codeact_exec_failure_turns") or 0) for r in items)
        ca_fall = sum(int(r.get("codeact_fallback_turns") or 0) for r in items)

        voi_elicit_ok = sum(int(r.get("voi_elicit_ok_turns") or 0) for r in items)
        voi_val_fail = sum(int(r.get("voi_validation_failed_turns") or 0) for r in items)
        voi_eval_ok = sum(int(r.get("voi_eval_ok_turns") or 0) for r in items)
        voi_gather = sum(int(r.get("voi_gather_info_turns") or 0) for r in items)
        # Earlier exports included fallback turns in act_directly. Count only valid decisions.
        voi_direct = voi_eval_ok - voi_gather
        value_n = sum(int(r.get("voi_value_count", r.get("voi_eval_ok_turns")) or 0) for r in items)
        cost_n = sum(int(r.get("voi_cost_count", r.get("voi_eval_ok_turns")) or 0) for r in items)
        value_sum = sum(float(r.get("voi_expected_voi_sum") or 0) for r in items)
        cost_sum = sum(float(r.get("voi_cost_sum") or 0) for r in items)
        voi_fall = sum(int(r.get("voi_fallback_turns") or 0) for r in items)
        voi_over = sum(int(r.get("voi_override_turns") or 0) for r in items)

        process_metrics[arm] = {
            "mean_method_turns": round(sum(float(r.get("method_turns") or 0) for r in items) / n, 3),
            "truncated_calls": (
                sum(r["method_truncated_calls"] for r in items)
                if all("method_truncated_calls" in r for r in items) else None
            ),
            "mean_model_calls": round(sum(float(r.get("method_model_calls") or 0) for r in items) / n, 3),
            "mean_input_tokens": round(sum(float(r.get("method_input_tokens") or 0) for r in items) / n, 1),
            "mean_output_tokens": round(sum(float(r.get("method_output_tokens") or 0) for r in items) / n, 1),
            "mean_tool_calls": round(sum(float(r.get("method_tool_calls") or 0) for r in items) / n, 3),
            "mean_budget_rejections": round(sum(float(r.get("method_budget_rejections") or 0) for r in items) / n, 3),
            "mean_python_exec_calls": round(sum(float(r.get("python_exec_calls") or 0) for r in items) / n, 3),
            "mean_wall_clock_s": round(sum(float(r.get("wall_clock_s") or 0) for r in items) / n, 3),
            "self_refine": {
                "generate_count": sr_gen,
                "feedback_count": sr_fb,
                "accept_count": sr_acc,
                "revise_suggested_count": sr_rev_sug,
                "refine_count": sr_ref,
                "refine_changed_count": sr_chg,
                "refine_skipped_count": sr_skip,
            },
            "codeact": {
                "classified_steps": sum(step_kinds.values()),
                "computation_steps": step_kinds["computation"] if step_kinds else None,
                "action_only_steps": step_kinds["action_only"] if step_kinds else None,
                "step_kinds": dict(step_kinds),
                "mean_code_steps": round(sum(float(r.get("codeact_exec_steps") or 0) for r in items) / n, 3),
                "mean_env_actions": round(sum(float(r.get("codeact_env_actions") or 0) for r in items) / n, 3),
                "zero_code_rate": round(ca_zero / turns, 4),
                "code_action_rate": round(ca_act / turns, 4),
                "code_final_action_rate": round(ca_fin / turns, 4),
                "plain_text_finish_rate": round(ca_plain / turns, 4),
                "execution_failure_rate": round(ca_fail / turns, 4),
                "fallback_rate": round(ca_fall / turns, 4),
            },
            "voi": {
                "first_failure_reasons": dict(first_failures),
                "retry_turns": sum(int(r.get("voi_retry_turns") or 0) for r in items),
                "retry_recovered_turns": sum(int(r.get("voi_retry_recovered_turns") or 0) for r in items),
                "modeling_success_rate": round(voi_elicit_ok / turns, 4),
                "validation_failure_rate": round(voi_val_fail / turns, 4),
                "voi_eval_success_rate": round(voi_eval_ok / turns, 4),
                "valid_recommendations": voi_eval_ok,
                "recommend_gather_rate": round(voi_gather / voi_eval_ok, 4) if voi_eval_ok else None,
                "recommend_direct_rate": round(voi_direct / voi_eval_ok, 4) if voi_eval_ok else None,
                "fallback_rate": round(voi_fall / turns, 4),
                "override_rate": round(voi_over / turns, 4),
                "expected_voi_count": value_n,
                "selected_cost_count": cost_n,
                "mean_expected_voi": round(value_sum / value_n, 4) if value_n else None,
                "mean_selected_cost": round(cost_sum / cost_n, 4) if cost_n else None,
                "fallback_reasons": dict(voi_fb_reasons),
            },
        }

    for (dim, arm), items in sorted(grouped_dim_arm.items()):
        by_dimension[dim][arm] = _rate(items)

    for (env, arm), items in sorted(grouped_env_arm.items()):
        by_environment[env][arm] = _rate(items)

    indexed: dict[tuple[str, Any, str, str, str], dict[str, Any]] = {}
    for r in rows:
        key = (
            str(r.get("arm") or ""),
            r.get("seed"),
            str(r.get("scenario") or ""),
            str(r.get("model") or ""),
            str(r.get("reasoning_effort") or ""),
        )
        indexed[key] = r

    refs = [baseline_arm] if baseline_arm is not None else list(reference_arms)
    comparisons: dict[str, dict[str, Any]] = {}
    for ref_arm in refs:
        if ref_arm not in grouped_arm:
            continue
        for arm in sorted(grouped_arm):
            if arm == ref_arm:
                continue
            pairs: list[tuple[bool, bool]] = []
            diffs: dict[str, list[int]] = defaultdict(list)
            for (r_arm, seed, scenario, model, effort), row in indexed.items():
                if r_arm != arm:
                    continue
                other = indexed.get((ref_arm, seed, scenario, model, effort))
                if other is None:
                    continue
                a_pass = bool(row.get("pass"))
                b_pass = bool(other.get("pass"))
                pairs.append((a_pass, b_pass))
                diffs[scenario].append(int(a_pass) - int(b_pass))
            if pairs:
                comparisons[f"{arm}_vs_{ref_arm}"] = {
                    **paired_contingency(pairs),
                    **scenario_cluster_summary(diffs),
                }

    return {
        "experiment_id": manifest.get("experiment_id", "baselines/external_methods"),
        "run_dir": str(run_dir),
        "fixed_openings": bool(manifest.get("fixed_openings")),
        "valid_episodes": len(rows),
        "by_arm": by_arm,
        "by_dimension": dict(by_dimension),
        "by_environment": dict(by_environment),
        "process_metrics": process_metrics,
        "comparisons": comparisons,
        "usage": usage_report(run_dir),
    }


__all__ = ["DEFAULT_REFERENCE_ARMS", "summarize_external_baselines"]
