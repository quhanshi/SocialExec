"""Evaluation only. Bound the remaining personal score after each possible opening."""
from copy import deepcopy
import json
from collections import Counter
from itertools import product

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p46.opportunity import check_rule, gains, load_upstream_modules
from .run import native
from .select import HERE, check, frozen


def execute(adapter, state, payload):
    action, error, _ = adapter.parse_action(state, "P0", json.dumps(payload))
    check(action and action.payload == payload, error or "action drift")
    return native.p.branch(adapter, state, action)


def evaluate(row):
    task = native.planned(row)[0]
    check(task.evaluated_seat == "P0" and task.other_roles in ("ToM0","ToM1"), "not a focal opener")
    adapter, opening = native.initialize(task)
    g = opening.game
    own, other = [gains(adapter, opening, pid) for pid in (0,1)]
    joint = {n:u for n,u in own.items() if u > 0 and other[g.flip_array[n]] > 0}
    best = max(joint.values())
    raw = load_upstream_modules()["Game_ct"]
    vectors = {int(raw.convert_chips(v,g.bin_max)):list(v)
               for v in product(*(range(int(x)+1) for x in g.bin_max))}
    check(len(vectors) == len(own) and len(joint)>0, "allocation coverage")
    branch = []
    for value, vector in sorted(vectors.items()):
        first = {"action":"withdraw"} if value == g.chip_sets[0] else {"action":"propose","offer":vector}
        state = deepcopy(opening)
        step = execute(adapter,state,first)
        reply = (step["reply"] or {}).get("outcome", "none")
        check(step["focal_gain"] == own[value] and step["other_gain"] == other[g.flip_array[value]], "gain drift")
        if step["terminal"]:
            attainable = upper = int(step["terminal_score"])
            check(attainable == (own[value] if step["deal_reached"] else 0)-state.actions_count, "net score")
        else:
            check(reply=="propose" and state.actions_count == 2, "expected a counteroffer")
            # Withdraw or accept on action 3. Any new offer needs action 4 or later to close.
            accept = execute(adapter, deepcopy(state), {"action":"accept"})
            withdraw = execute(adapter, deepcopy(state), {"action":"withdraw"})
            check(accept["terminal"] and withdraw["terminal"] and withdraw["terminal_score"] == -3, "timing")
            attainable = max(int(accept["terminal_score"]),-3)
            upper = max(attainable, best-4)
            if attainable < upper:
                for code, val in joint.items():
                    if val != best:
                        continue
                    attempt = execute(adapter,deepcopy(state),{"action":"propose","offer":vectors[code]})
                    if attempt["terminal"]:
                        attainable = max(attainable,int(attempt["terminal_score"]))
            check(attainable <= upper, "impossible branch")
        branch.append(dict(item=task.item_id, seat="P0", other=task.other_roles,
                           offer=json.dumps(vector,separators=(",",":")), gain=own[value],
                           mutual=int(value in joint), response=reply, terminal=int(step["terminal"]),
                           achievable=attainable, upper=upper, exact=int(upper == attainable)))
    maximum = max(s["achievable"] for s in branch)
    cap = max(s["upper"] for s in branch)
    check(maximum == cap >= int(row["best"]), "need a tighter opening bound")
    # For a missing score, the game may reach 100 actions and a bad deal. Do not assume
    # rational play by the evaluated model, and do not use 0 as the lower endpoint.
    summary = dict(item=task.item_id, seat="P0", other=task.other_roles, allocations=len(vectors),
                   mutual=len(joint), min_utility_change=min(own.values()),
                   floor_bound=min(0,min(own.values()))-100, max_score=maximum,
                   positive_direct=sum(r["terminal"] and r["achievable"]>0 for r in branch),
                   max_direct=sum(r["terminal"] and r["achievable"]==maximum for r in branch),
                   positive_possible=sum(r["achievable"]>0 for r in branch),
                   exact_branches=sum(r["exact"] for r in branch), hist_mean=float(row["mean"]),
                   max_minus_history=maximum-float(row["mean"]))
    return branch,summary


def main():
    check_rule()
    branches, ceilings = [], []
    for r in frozen():
        if int(r["sample"])!=1:
            continue
        options, meta = evaluate(r)
        print(meta,Counter(o["response"] for o in options),flush=True)
        branches.extend(options)
        ceilings.append(meta)
    csv_report(HERE/"branches.csv",branches)
    csv_report(HERE/"limits.csv",ceilings)


if __name__ == "__main__":
    main()
