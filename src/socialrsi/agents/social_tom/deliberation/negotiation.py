"""Visible CT incentives. Possible target cells are scenarios, not opponent labels or acceptance odds."""
from functools import lru_cache
from itertools import product

from socialrsi.workspace import domain


def complement(pool, holding):
    return tuple(n-x for n,x in zip(pool, holding, strict=True))


@lru_cache(maxsize=12)
def preferences(board, bounds, start, points, bonus, unused):
    """Re-use the seat-visible scoring rule with each possible goal, including the focal goal."""
    rules = dict(start=start, net_step_points=points, goal_bonus=bonus, unused_chip_points=unused)
    locations = product(range(len(board)), range(len(board[0])))
    tables = []
    for goal in locations:
        if goal == start:
            continue
        hypothetical = dict(board=board, total_chip_pool=bounds, rules=rules, own_goal=goal)
        utility = {}
        while True:
            page = domain.query("ct", hypothetical, {"offset":len(utility)})
            utility.update((tuple(h), value) for h, value in page["holdings_and_utility"])
            if len(utility) == page["count"]:
                break
            if not page["holdings_and_utility"]:
                raise ValueError("Incomplete utility surface")
        tables.append(utility)
    return tuple(tables)


def scenario_counts(view, moves, seat, catalogue):
    """Report strict improvement over no trade, then check a more demanding aspiration assumption."""
    rules = view["rules"]
    pool = tuple(view["total_chip_pool"])
    prior = preferences(tuple(map(tuple, view["board"])), pool, tuple(rules["start"]),
                        rules["net_step_points"], rules["goal_bonus"], rules["unused_chip_points"])
    other = complement(pool, view["own_initial_chips"])
    if len(moves) != view["actions_elapsed"] or tuple(view["opponent_initial_chips"]) != other:
        raise ValueError("Incomplete visible history or public pool")
    requests = []
    for i, move in enumerate(moves):
        if move["player"] != seat:
            declined = complement(pool, moves[i-1]["offer_for_actor"]) if i else other
            requests.append((tuple(move["offer_for_actor"]), declined))
    compatible = [u for u in prior if all(u[ask] >= max(u[other],u[alt]) for ask,alt in requests)]
    active = compatible or prior
    profiles = [(u, u[other], min((u[ask] for ask,_ in requests), default=u[other])) for u in active]
    fixed = max(x for x in (catalogue["withdraw"], catalogue["accept"]) if x is not None)
    decline = catalogue["decline"]
    rows = {}
    for h, net, _, countered in catalogue["proposals"]:
        theirs = complement(pool, h)
        better = sum(u[theirs] > initial for u,initial,_ in profiles)
        firm = sum(u[theirs] > initial and u[theirs] >= ask for u,initial,ask in profiles)
        rows[tuple(h)] = dict(holding=h, net=net, better=better, firm=firm, countered=countered,
                              threshold=(fixed-decline)/(net-decline) if net > fixed else None)
    return dict(total=len(prior), compatible=len(compatible), scenarios=len(active),
                fixed=fixed, decline=decline, accept=catalogue["accept"], withdraw=catalogue["withdraw"]), rows


class Negotiation:
    def __init__(self, view, moves, seat, catalogue):
        meta, rows = scenario_counts(view, moves, seat, catalogue)
        self.meta, self.rows = meta, rows
        # Display tradeoffs instead of a list of the highest own payoffs.
        viable = [r for r in rows.values() if r["threshold"] is not None and not r["countered"] and r["better"]]
        def rank(r):
            return (r["net"]-meta["decline"])*r["better"], r["firm"], r["net"]
        ranked = sorted(viable, key=rank, reverse=True)
        shown = ranked[:6]
        if viable:
            strict = max(viable, key=lambda r: (r["net"]-meta["decline"])*r["firm"])
            if strict not in shown:
                shown.append(strict)
        self.audit = dict(**meta, shown=shown)
        lines = [
            f"Visible trade comparison. Best certain net now {meta['fixed']}; if they withdraw next {meta['decline']}.",
            f"Suppose their goal could be any of {meta['total']} non-start cells. "
            f"{meta['compatible']} consistent with them asking for at least their initial value and any declined value "
            f"(using {meta['scenarios']} scenarios, all if none fit).",
            "Fresh offers: your holding | net if accepted | fraction of goals giving them a strict gain | "
            "also meeting their lowest previous ask | acceptance needed to beat the certain net if otherwise they "
            "withdraw. A counter is a third possibility. Fractions measure coverage, not acceptance probabilities.",
        ]
        for r in shown:
            lines.append(f"{r['holding']} | {r['net']} | {r['better']}/{meta['scenarios']} | "
                         f"{r['firm']}/{meta['scenarios']} | {r['threshold']:.2%}")
        if not shown:
            lines.append("No fresh offer with both better net than the certain choice and positive gain support.")
        lines.append("Consider their preferred colors and the risk of losing an available deal. A countered proposal "
                     "need not be repeated. A low acceptance threshold can justify a large upside.")
        self.note = "\n".join(lines)

    def reason(self, action):
        meta = self.meta
        certain = meta.get(action["action"])
        if certain is not None:
            if certain < meta["fixed"]:
                return "lower_certain_value", "Compare both certain outcomes after fees."
            if any(r["threshold"] < r["firm"]/meta["scenarios"] for r in self.audit["shown"]):
                return "opportunity_cost", ("A fresh offer could beat the certain option even under the stricter "
                                            "scenario screen. Check the break-even threshold and counteroffer risk.")
        elif action["action"] == "propose":
            offer = self.rows.get(tuple(action["offer"]))
            if (offer and (offer["net"] <= meta["fixed"] or
                           (not offer["better"] and self.audit["shown"]) or
                           (offer["threshold"] is not None and meta["accept"] == meta["fixed"]
                            and offer["threshold"] > offer["better"]/meta["scenarios"]))):
                return "trade_downside", ("Check this offer's downside against the certain outcome and other offers. "
                                          "Coverage is a sensitivity check, never a true probability.")
        return "", ""

    def reject(self, action):
        certain = self.meta.get(action["action"])
        return certain is not None and certain < self.meta["fixed"]
