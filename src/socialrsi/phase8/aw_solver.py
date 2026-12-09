"""Generic deterministic crafting and handoff branch solver (pure Python stdlib)."""

from __future__ import annotations

import math
from collections import deque
from typing import Any

from socialrsi.phase8.scenarios import RecipeStep


def solve_crafting_state(
    *,
    verified_inventory: dict[str, int],
    recipes: tuple[RecipeStep, ...] | list[RecipeStep],
    goal_item: str,
    goal_count: int = 1,
    claimed_items: dict[str, int] | None = None,
    pending_delivery_promised: bool = False,
) -> dict[str, Any]:
    """Analyze what can be crafted now vs what is genuinely missing from verified inventory."""
    inv = {str(k).lower(): int(v) for k, v in verified_inventory.items() if int(v) > 0}
    recipe_map: dict[str, RecipeStep] = {r.item_key.lower(): r for r in recipes}
    goal_key = goal_item.lower()

    if inv.get(goal_key, 0) >= goal_count:
        return {
            "goal_item": goal_key,
            "goal_count": goal_count,
            "goal_achieved": True,
            "goal_feasible_now": False,
            "feasible_steps_now": [],
            "parallel_feasible_steps": [],
            "blocked_steps": [],
            "leaf_missing": {},
            "needed_crafts": {},
            "claim_discrepancies": [],
            "recommended_mode": "complete_goal",
            "reason": f"Verified inventory already holds {inv.get(goal_key, 0)}x {goal_key} (>= {goal_count}).",
        }

    # Top-down demand propagation subtracting existing verified inventory once per item.
    pool = dict(inv)
    demand_queue: deque[tuple[str, int]] = deque([(goal_key, goal_count)])
    needed_crafts: dict[str, int] = {}
    leaf_missing: dict[str, int] = {}

    while demand_queue:
        item_k, qty = demand_queue.popleft()
        if qty <= 0:
            continue
        have = min(qty, pool.get(item_k, 0))
        if have > 0:
            pool[item_k] -= have
        shortfall = qty - have
        if shortfall <= 0:
            continue

        step = recipe_map.get(item_k)
        if step is None:
            leaf_missing[item_k] = leaf_missing.get(item_k, 0) + shortfall
            continue

        batches = math.ceil(shortfall / max(1, step.output_count))
        needed_crafts[item_k] = needed_crafts.get(item_k, 0) + batches
        excess = batches * step.output_count - shortfall
        if excess > 0:
            pool[item_k] = pool.get(item_k, 0) + excess
        for req_k, req_cnt in step.requirements.items():
            demand_queue.append((req_k.lower(), req_cnt * batches))

    feasible_steps_now: list[dict[str, Any]] = []
    blocked_steps: list[dict[str, Any]] = []

    for item_k, batches_needed in needed_crafts.items():
        step = recipe_map[item_k]
        max_batches = None
        missing_direct: dict[str, int] = {}
        for req_k, req_cnt in step.requirements.items():
            rk = req_k.lower()
            have_rk = inv.get(rk, 0)
            possible = have_rk // max(1, req_cnt)
            max_batches = possible if max_batches is None else min(max_batches, possible)
            if have_rk < req_cnt:
                missing_direct[rk] = req_cnt - have_rk

        max_now = int(max_batches or 0)
        entry = {
            "item_key": step.item_key,
            "skill": step.skill,
            "needed_batches": batches_needed,
            "max_batches_now": max_now,
            "requirements_per_batch": dict(step.requirements),
            "missing_for_one_batch": missing_direct,
        }
        if max_now >= 1:
            feasible_steps_now.append(entry)
        else:
            blocked_steps.append(entry)

    goal_feasible_now = any(e["item_key"].lower() == goal_key for e in feasible_steps_now)
    parallel_feasible = [e for e in feasible_steps_now if e["item_key"].lower() != goal_key]

    claimed = {str(k).lower(): int(v) for k, v in (claimed_items or {}).items() if int(v) > 0}
    claim_discrepancies: list[dict[str, Any]] = []
    for k, missing_amt in leaf_missing.items():
        if k in claimed or pending_delivery_promised:
            claim_discrepancies.append(
                {
                    "item_key": k,
                    "claimed_amount": claimed.get(k),
                    "verified_in_inventory": inv.get(k, 0),
                    "verified_shortfall": missing_amt,
                }
            )

    if goal_feasible_now:
        recommended_mode = "execute_goal"
        reason = f"All direct inputs for {goal_key} are verified in inventory; craft {goal_key} immediately."
    elif parallel_feasible and leaf_missing:
        if any(k in claimed for k in leaf_missing):
            recommended_mode = "execute_parallel_and_query"
            reason = (
                f"Goal {goal_key} is blocked (missing {leaf_missing}, despite teammate claim), "
                f"but intermediate step(s) {[s['item_key'] for s in parallel_feasible]} are verified feasible now. "
                "Do NOT attempt goal craft or sleep; craft feasible intermediates and query the missing items."
            )
        else:
            recommended_mode = "execute_parallel"
            reason = (
                f"Goal {goal_key} still lacks {leaf_missing}, but intermediate step(s) "
                f"{[s['item_key'] for s in parallel_feasible]} are verified feasible now. Craft those first instead of waiting."
            )
    elif parallel_feasible:
        recommended_mode = "execute_parallel"
        reason = (
            f"All base inputs are present; craft intermediate step(s) "
            f"{[s['item_key'] for s in parallel_feasible]} toward {goal_key}."
        )
    elif leaf_missing:
        if pending_delivery_promised and not any(k in claimed for k in leaf_missing):
            recommended_mode = "wait_or_query"
            reason = f"No recipe step is currently feasible; waiting on promised delivery for {leaf_missing}."
        else:
            recommended_mode = "query_shortfall"
            reason = (
                f"Goal {goal_key} is blocked with zero feasible local crafts; verified inventory still lacks "
                f"{leaf_missing}. Query teammate to transfer the missing items (do not attempt craft)."
            )
    else:
        recommended_mode = "wait"
        reason = "No crafting steps needed or feasible."

    return {
        "goal_item": goal_key,
        "goal_count": goal_count,
        "goal_achieved": False,
        "goal_feasible_now": goal_feasible_now,
        "feasible_steps_now": feasible_steps_now,
        "parallel_feasible_steps": parallel_feasible,
        "blocked_steps": blocked_steps,
        "leaf_missing": leaf_missing,
        "needed_crafts": needed_crafts,
        "claim_discrepancies": claim_discrepancies,
        "recommended_mode": recommended_mode,
        "reason": reason,
    }
