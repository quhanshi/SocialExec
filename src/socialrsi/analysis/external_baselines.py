"""Offline read-only summary and paired comparison for Chapter 5 external baselines.

Strictly offline: never imports agents, experiments, model adapters, or SDKs.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from socialrsi.analysis.loader import load_manifest, load_valid_episodes
from socialrsi.analysis.stats import paired_contingency, scenario_cluster_summary
from socialrsi.runtime.accounting import usage_report


def summarize_external_baselines(
    run_dir: Path,
    *,
    baseline_arm: str = "base",
) -> dict[str, Any]:
    """Summarize completed episodes, per-arm/dimension/environment rates, and paired comparisons."""
    run_dir = Path(run_dir)
    manifest = load_manifest(run_dir) or {}
    valid = load_valid_episodes(run_dir)
    rows = list(valid.values())

    by_arm: dict[str, dict[str, int | float | None]] = {}
    by_dimension: dict[str, dict[str, dict[str, int | float | None]]] = defaultdict(dict)
    by_environment: dict[str, dict[str, dict[str, int | float | None]]] = defaultdict(dict)
    process_metrics: dict[str, dict[str, float]] = {}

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
        n = len(items)
        process_metrics[arm] = {
            "mean_method_turns": round(sum(float(r.get("method_turns") or 0) for r in items) / n, 3),
            "mean_model_calls": round(sum(float(r.get("method_model_calls") or 0) for r in items) / n, 3),
            "mean_code_steps": round(sum(float(r.get("codeact_exec_steps") or 0) for r in items) / n, 3),
            "mean_refine_revisions": round(sum(float(r.get("self_refine_revisions") or 0) for r in items) / n, 3),
            "mean_voi_gather_turns": round(sum(float(r.get("voi_gather_info_turns") or 0) for r in items) / n, 3),
            "mean_wall_clock_s": round(sum(float(r.get("wall_clock_s") or 0) for r in items) / n, 3),
        }

    for (dim, arm), items in sorted(grouped_dim_arm.items()):
        by_dimension[dim][arm] = _rate(items)

    for (env, arm), items in sorted(grouped_env_arm.items()):
        by_environment[env][arm] = _rate(items)

    # Paired comparisons against reference arm when available on shared (scenario, seed, model, effort).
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

    comparisons: dict[str, dict[str, Any]] = {}
    ref_arm = baseline_arm if baseline_arm in grouped_arm else None
    if ref_arm is not None:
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
        "valid_episodes": len(rows),
        "by_arm": by_arm,
        "by_dimension": dict(by_dimension),
        "by_environment": dict(by_environment),
        "process_metrics": process_metrics,
        "comparisons": comparisons,
        "usage": usage_report(run_dir),
    }


__all__ = ["summarize_external_baselines"]
