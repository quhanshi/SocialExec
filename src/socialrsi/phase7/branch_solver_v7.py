"""Frozen, stdlib-only Phase 7 branch solver supporting exact payoffs, profile-aware intervals, and incomparable/unknown actions."""

import itertools
import json
import sys
from pathlib import Path


def _dominates(cand_a, cand_b):
    """Return True iff scored candidate A strictly dominates scored candidate B across all consistent profiles."""
    pa = cand_a["payoff"]
    pb = cand_b["payoff"]
    ka = pa.get("kind")
    kb = pb.get("kind")
    if ka == "unknown" or kb == "unknown":
        return False

    profs_a = pa.get("profile_scores") or {}
    profs_b = pb.get("profile_scores") or {}
    if profs_a and profs_b and set(profs_a) == set(profs_b):
        vals_a = [profs_a[k] for k in profs_a]
        vals_b = [profs_b[k] for k in profs_a]
        return all(va >= vb for va, vb in zip(vals_a, vals_b)) and any(va > vb for va, vb in zip(vals_a, vals_b))

    if ka == "exact" and kb == "exact":
        return pa["value"] > pb["value"]

    low_a = pa["value"] if ka == "exact" else pa["low"]
    high_b = pb["value"] if kb == "exact" else pb["high"]
    return low_a > high_b


def _branch_nondominated(feasible):
    scored = [c for c in feasible if (c.get("payoff") or {}).get("kind") != "unknown"]
    unscored = [c for c in feasible if (c.get("payoff") or {}).get("kind") == "unknown"]

    nondom_scored = []
    for cand in scored:
        if not any(_dominates(other, cand) for other in scored if other["key"] != cand["key"]):
            nondom_scored.append(cand["key"])
    nondom_scored.sort()
    unscored_keys = sorted(c["key"] for c in unscored)

    if not feasible:
        status = "no_feasible_action"
        comparable_best = []
    elif unscored_keys:
        status = "has_unscored_candidates"
        comparable_best = []
    elif len(nondom_scored) == 1:
        status = "unique_dominant"
        comparable_best = list(nondom_scored)
    elif all((c.get("payoff") or {}).get("kind") == "exact" for c in scored if c["key"] in nondom_scored):
        status = "tied_exact"
        comparable_best = list(nondom_scored)
    else:
        status = "incomparable_interval"
        comparable_best = []

    return {
        "nondominated_scored": nondom_scored,
        "unscored": unscored_keys,
        "comparison_status": status,
        "comparable_best": comparable_best,
    }


def solve(problem):
    evidence = {item["key"]: item for item in problem["evidence"]}
    candidates = problem["candidates"]
    trusted = problem["observed"]
    referenced = sorted({key for action in candidates for key in action["requires"]})
    missing = sorted(set(referenced) - evidence.keys())
    if missing:
        return {"status": "missing_evidence", "keys": missing}

    known = {}
    unbound = []
    for key in referenced:
        item = evidence[key]
        observed = trusted.get(key)
        if observed is not None and observed["text"] == item["text"]:
            known[key] = observed["value"]
        elif item["grade"] == "verified":
            unbound.append(key)
    unknown = sorted(set(referenced) - known.keys())
    if len(unknown) > 5:
        return {"status": "too_many_unknowns", "keys": unknown, "unbound_verified": unbound}

    possible = []
    common_best = {action["key"] for action in candidates}
    nondom_scored_common = {action["key"] for action in candidates}
    unscored_common = {action["key"] for action in candidates}
    optimum = set()
    feasible_count = dict.fromkeys(common_best, 0)
    branches_without_action = 0
    incomparable_branches = 0
    decisive = {}

    for values in itertools.product((False, True), repeat=len(unknown)):
        world = {**known, **dict(zip(unknown, values))}
        feasible = [
            action for action in candidates
            if all(world[key] == value for key, value in action["requires"].items())
        ]
        for action in feasible:
            feasible_count[action["key"]] += 1
        outcome = _branch_nondominated(feasible)
        if not feasible:
            branches_without_action += 1
        if outcome["comparison_status"] in ("incomparable_interval", "has_unscored_candidates"):
            incomparable_branches += 1
        common_best.intersection_update(set(outcome["comparable_best"]))
        nondom_scored_common.intersection_update(set(outcome["nondominated_scored"]))
        unscored_common.intersection_update(set(outcome["unscored"]))
        optimum.update(outcome["nondominated_scored"])
        optimum.update(outcome["unscored"])
        possible.append((values, outcome))

    by_assignment = dict(possible)
    for values, out in possible:
        sig_a = (tuple(out["nondominated_scored"]), tuple(out["unscored"]), out["comparison_status"])
        for index, key in enumerate(unknown):
            if values[index] or key in decisive:
                continue
            opposite = values[:index] + (True,) + values[index + 1:]
            other = by_assignment[opposite]
            sig_b = (tuple(other["nondominated_scored"]), tuple(other["unscored"]), other["comparison_status"])
            if sig_a != sig_b:
                decisive[key] = {
                    "other_unknowns": {k: v for k, v in zip(unknown, values) if k != key},
                    "best_if_false": sorted(out["nondominated_scored"] + [f"?{u}" for u in out["unscored"]]),
                    "best_if_true": sorted(other["nondominated_scored"] + [f"?{u}" for u in other["unscored"]]),
                    "status_if_false": out["comparison_status"],
                    "status_if_true": other["comparison_status"],
                }

    uncertainty_sources = []
    for c in candidates:
        p = c.get("payoff") or {}
        if p.get("kind") == "interval":
            uncertainty_sources.append({
                "candidate": c["key"],
                "kind": "interval",
                "bounds": [p["low"], p["high"]],
                "basis": p.get("basis"),
            })
        elif p.get("kind") == "unknown":
            uncertainty_sources.append({
                "candidate": c["key"],
                "kind": "unknown",
                "reason": p.get("reason"),
            })

    return {
        "status": "ok",
        "candidate_basis": problem.get("candidate_basis", "phase7_rule_recomputed"),
        "domain_coverage": problem.get("domain_coverage", "supported"),
        "branches": len(possible),
        "bound_observations": known,
        "unbound_verified": unbound,
        "unknown_grades": {key: evidence[key]["grade"] for key in unknown},
        "decisive_unknowns": sorted(decisive),
        "branch_examples": decisive,
        "common_best": sorted(common_best),
        "nondominated_scored_common": sorted(nondom_scored_common),
        "unscored_candidates": sorted(unscored_common),
        "incomparable_branches": incomparable_branches,
        "possibly_best": sorted(optimum),
        "feasible_branch_counts": feasible_count,
        "branches_without_action": branches_without_action,
        "uncertainty_sources": uncertainty_sources,
        "tentative_action": problem["tentative_action"],
    }


if __name__ == "__main__":
    problem = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    print(json.dumps(solve(problem), ensure_ascii=True, sort_keys=True))
