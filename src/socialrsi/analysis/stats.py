"""Shared pure statistical helpers for paired evaluation and cluster resampling."""
from __future__ import annotations

from random import Random
from statistics import fmean
from typing import Mapping, Sequence


def workspace_action_totals(rows):
    """Include non-users in the denominator, keeping registrations distinct from actual runs."""
    counts = [r["workspace_actions"] for r in rows if "workspace_actions" in r]
    if not counts:
        return {}
    return {"workspace_actions": {
        k: {"calls": sum(c[k] for c in counts), "episodes": sum(c[k] > 0 for c in counts)}
        for k in counts[0]
    }}


def paired_contingency(pairs: Sequence[tuple[bool, bool]]) -> dict[str, int | float | None]:
    """Compute exact 2x2 contingency counts and percentage-point net delta for paired outcomes."""
    both_pass = sum(a and b for a, b in pairs)
    both_fail = sum((not a) and (not b) for a, b in pairs)
    left_only = sum(a and (not b) for a, b in pairs)
    right_only = sum((not a) and b for a, b in pairs)
    n = len(pairs)
    delta_pp = round(100.0 * (left_only - right_only) / n, 3) if n else None
    return {
        "pairs": n,
        "both_pass": both_pass,
        "left_only": left_only,
        "right_only": right_only,
        "both_fail": both_fail,
        "delta_pp": delta_pp,
    }


def scenario_cluster_summary(
    differences: Mapping[str, Sequence[int | float]],
    *,
    seed: int = 1701,
    n_boot: int = 2000,
) -> dict[str, int | float | list[float] | None]:
    """Scenario-level mean delta, leave-one-out range, and cluster bootstrap 95% interval."""
    means = [fmean(differences[k]) * 100 for k in sorted(differences)]
    result: dict[str, int | float | list[float] | None] = {
        "scenarios": len(means),
        "scenario_mean_delta_pp": round(fmean(means), 3) if means else None,
        "leave_one_out_range_pp": None,
        "cluster_bootstrap_95_pp": None,
    }
    if len(means) >= 2:
        n = len(means)
        leave_one = [(sum(means) - v) / (n - 1) for v in means]
        result["leave_one_out_range_pp"] = [round(min(leave_one), 3), round(max(leave_one), 3)]
        rng = Random(seed)
        draws = sorted(fmean(rng.choices(means, k=n)) for _ in range(n_boot))
        lo_idx = max(0, int(0.025 * n_boot) - 1)
        hi_idx = min(n_boot - 1, int(0.975 * n_boot) - 1)
        result["cluster_bootstrap_95_pp"] = [round(draws[lo_idx], 3), round(draws[hi_idx], 3)]
    return result
