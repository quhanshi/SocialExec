"""Post-selection CT evaluation only. Never imported by the sampler or provided to either agent."""
from hashlib import sha256
from itertools import product
from types import SimpleNamespace

from reports.SocialExec_20261220.audit import csv_report
from socialrsi.adapters.benchmarks.ct.upstream import UPSTREAM_ROOT, load_upstream_modules
from socialrsi.workspace import domain
from .run import A, ct, initialize
from .groups import HERE, check, locked, rows, identify


def check_rule():
    # Under the pinned policy get_value rejects non-positive gains. get_valid_offers
    # starts at zero and withdraws if the best retained value is below tolerance.
    # This excludes proposals and acceptances with non-positive gross own gain.
    load_upstream_modules()
    files = {"agents/tom_agent.py": "7caac13777c2c7d135b8e5d11410ffd9469a33d266b47248876a7056de42b5ae",
             "game/colored_trails.py": "96a73becf050fa04acfc46e93e652d2080e086fa070b448ad4b7236e7eb8ecb4"}
    for file, expected in files.items():
        raw = (UPSTREAM_ROOT / file).read_bytes().replace(b"\r\n", b"\n")
        check(sha256(raw).hexdigest() == expected, "re-check fixed opponent and score assumptions")


def gains(adapter, state, pid):
    # Independently reconstruct each player's utility from that player's own projection.
    game = state.game
    params = adapter.shell_projection(state, f"P{pid}", 1)["parameters"]
    holdings = list(product(*(range(n+1) for n in params["total_chip_pool"])))
    convert = load_upstream_modules()["Game_ct"].convert_chips
    points = {}
    for i in range(0, len(holdings), 8):
        query = dict(holdings=[list(h) for h in holdings[i:i+8]])
        for r in domain.query("ct", params, query)["rows"]:
            code = int(convert(r["holding"], game.bin_max))
            check(code not in points and r["gain"] == int(game.utility_function[game.locations[pid]][code])
                  - state.initial_utilities[pid], "native or path score drift")
            points[code] = int(r["gain"])
    check(set(points) == set(range(len(game.flip_array))), "incomplete enumeration")
    return points


def opportunity():
    locked()
    check_rule()
    reference = {identify(r): r for r in rows(HERE / "recheck.csv") if r["benchmark"] == "ct"}
    tasks = ct.plan(SimpleNamespace(arms=[A], split="screen"))
    result = []
    for task in tasks:
        key = ("ct", task.item_id, task.evaluated_seat, task.other_roles, task.env_seed)
        r = reference.pop(key)
        check(task.other_roles in ("ToM0", "ToM1"), "not a fixed CT opponent")
        adapter, state = initialize(task)
        pid = state.evaluated_seat_id
        mine, other = (gains(adapter, state, i) for i in (pid, 1-pid))
        joint = [u for code, u in mine.items() if u > 0 and other[state.game.flip_array[code]] > 0]
        if pid == 1:
            adapter.advance_non_evaluated(state, None)
        check(adapter.current_actor(state) == task.evaluated_seat, "no first decision")
        action, error, _ = adapter.parse_action(state, task.evaluated_seat, '{"action":"withdraw"}')
        check(not error and action, "cannot withdraw")
        adapter.execute_action(state, action)
        withdrawal = int(adapter.score(state)["primary_score"])
        # Agreement needs two moves at a minimum. Optimistic, unless attained.
        upper = max([withdrawal] + [u - 2 for u in joint])
        observed = max(int(r[k]) for k in ("p3", "p4", "recheck"))
        check(upper >= observed, "historical score exceeds ceiling")
        result.append(dict(item=task.item_id, seat=task.evaluated_seat, other=task.other_roles, group=r["group"],
                           allocations=len(mine), mutual_positive=len(joint), withdrawal=withdrawal,
                           upper=upper, best_observed=observed, tight=int(max(observed, withdrawal) == upper),
                           hist_mean=r["mean"], upper_minus_hist=upper-float(r["mean"])))
    check(not reference and len(result) == 24, "CT coverage")
    return result


if __name__ == "__main__":
    data = opportunity()
    csv_report(HERE / "ct_opportunity.csv", data)
    for side in ("low", "high", "middle"):
        part = [r for r in data if r["group"] == side]
        print(side, len(part), "no joint gain", sum(not r["mutual_positive"] for r in part),
              "tight", sum(r["tight"] for r in part))
