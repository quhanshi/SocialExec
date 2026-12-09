"""Frozen, stdlib-only solver. Its input contains only the evaluated role's observations."""

import itertools
import json
import sys
from pathlib import Path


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
    optimum = set()
    feasible_count = dict.fromkeys(common_best, 0)
    branches_without_action = 0
    decisive = {}
    for values in itertools.product((False, True), repeat=len(unknown)):
        world = {**known, **dict(zip(unknown, values))}
        feasible = [
            action for action in candidates
            if all(world[key] == value for key, value in action["requires"].items())
        ]
        for action in feasible:
            feasible_count[action["key"]] += 1
        best_score = max((action["score"] for action in feasible), default=None)
        best = {action["key"] for action in feasible if action["score"] == best_score}
        common_best.intersection_update(best)
        optimum.update(best)
        branches_without_action += not best
        possible.append((values, best))
    by_assignment = dict(possible)
    for values, best in possible:
        for index, key in enumerate(unknown):
            if values[index] or key in decisive:
                continue
            opposite = values[:index] + (True,) + values[index + 1:]
            other = by_assignment[opposite]
            if best != other:
                decisive[key] = {
                    "other_unknowns": {k: v for k, v in zip(unknown, values) if k != key},
                    "best_if_false": sorted(best),
                    "best_if_true": sorted(other),
                }

    return {
        "status": "ok",
        "candidate_basis": "model_supplied_actions_and_scores",
        "branches": len(possible),
        "bound_observations": known,
        "unbound_verified": unbound,
        "unknown_grades": {key: evidence[key]["grade"] for key in unknown},
        "decisive_unknowns": sorted(decisive),
        "branch_examples": decisive,
        "common_best": sorted(common_best),
        "possibly_best": sorted(optimum),
        "feasible_branch_counts": feasible_count,
        "branches_without_action": branches_without_action,
        "tentative_action": problem["tentative_action"],
    }


if __name__ == "__main__":
    problem = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    print(json.dumps(solve(problem), ensure_ascii=True, sort_keys=True))
