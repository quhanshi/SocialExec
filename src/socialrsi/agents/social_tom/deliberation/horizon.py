"""R17. Compare an immediate agreement to one further concession and detect repeated demands."""
from .negotiation import Negotiation, complement, preferences


def second_offer(viable, masks, meta, fee):
    """Stress-test a second offer. Never count a goal twice or assume access to actual replies."""
    n, decline = meta["scenarios"], meta["decline"]
    rows = [r for r in viable if r["net"] > meta["fixed"] and not r["countered"] and r["better"]]
    if len(rows)<2:
        return []
    def one(r):
        return decline + (r["net"]-decline)*r["better"]/n
    sure = max(meta["fixed"], max(map(one, rows)))
    plans = []
    for first in rows:
        miss = n-first["better"]
        if not miss:
            continue
        used = masks[tuple(first["holding"])]
        best = None
        for alt in rows:
            if alt["net"]>first["net"] or alt is first:
                continue
            more = (masks[tuple(alt["holding"])] & ~used).bit_count()
            if not more:
                continue
            # First accepted: price includes both actions. Another proposal & response cost two more.
            gain = ((alt["net"]-decline)*more - 2*fee*miss)/n
            if gain<=0 or best is not None and gain<=best["gain"]:
                continue
            best = dict(backup=alt["holding"], backup_net=alt["net"]-2*fee, extra=more, gain=gain)
        if not best:
            continue
        now = one(first)
        improvement = best.pop("gain")
        later = now+improvement
        if later <= sure:
            continue
        plans.append(dict(first=first["holding"], first_net=first["net"], covered=first["better"],
                          one=round(now,2), two=round(later,2),
                          need_counter=round(max(0., (sure-now)/improvement),4), **best))
    return sorted(plans, key=lambda x:(x["two"],x["one"]), reverse=True)[:3]


def opening_plans(view, moves, seat, meta, rows):
    """Only before our first offer. The incoming demand, if any, is the sole revealed preference."""
    if (any(m["player"] == seat for m in moves) or len(moves)>1 or
            view["actions_elapsed"]+4 > view["max_actions"]):
        return []
    rules = view["rules"]
    pool = tuple(view["total_chip_pool"])
    prior = preferences(tuple(map(tuple, view["board"])), pool, tuple(rules["start"]),
                        rules["net_step_points"], rules["goal_bonus"], rules["unused_chip_points"])
    other = complement(pool, view["own_initial_chips"])
    active = [u for u in prior if not moves or u[tuple(moves[0]["offer_for_actor"])] >= u[other]] or prior
    if len(active) != meta["scenarios"]:
        raise ValueError("Inconsistent hypothetical preferences")
    masks = {}
    for h,r in rows.items():
        theirs = complement(pool,h)
        mask = sum(1 << i for i,u in enumerate(active) if u[theirs]>u[other])
        if mask.bit_count() != r["better"]:
            raise ValueError("Inconsistent support counts")
        masks[h] = mask
    return second_offer(rows.values(), masks, meta, rules["action_cost"])


def persistence(moves, seat):
    """Count consecutive identical asks across the other participant's public replies."""
    requests = [tuple(m["offer_for_actor"]) for m in moves if m["player"] != seat and m["action"]=="propose"]
    run = 0
    for request in reversed(requests):
        if request != requests[-1]:
            break
        run += 1
    return run


class BargainingHorizon(Negotiation):
    def __init__(self, view, moves, seat, catalogue):
        super().__init__(view, moves, seat, catalogue)
        self.repeat = persistence(moves, seat)
        plans = opening_plans(view, moves, seat, self.meta, self.rows)
        self.audit.update(same_demand=self.repeat, plans=plans)
        fee = view["rules"]["action_cost"]
        lines = []
        if self.repeat >= 2:
            lines.append(f"They have made the same demand {self.repeat} times in a row despite counteroffers. "
                         f"Another exchange costs {2*fee} more. Best certain net now {self.meta['fixed']}. "
                         "A new vector alone is not evidence they will move. Prefer closing now unless you "
                         "can identify a meaningful concession with concrete evidence of progress.")
        elif plans:
            lines.append("Opening options with room for ONE later concession. Hypothesis only: they take a "
                         "strict gain over their starting chips, otherwise either exit or counter. On a counter "
                         "we may offer the fallback once. Values average hypothetical goals, not actual replies.")
            lines.append("First holding (net) -> fallback (net after extra fees) | mean if they exit on refusal "
                         "/ mean if they counter | chance of counter on refusal needed to beat the best single "
                         "offer or certain option under this hypothesis.")
            for r in plans:
                lines.append(f"{r['first']} ({r['first_net']}) -> {r['backup']} ({r['backup_net']}) | "
                             f"{r['one']} / {r['two']} | {r['need_counter']:.1%}")
            lines.append("When opening, a profitable but ambitious demand can preserve room to compromise. "
                         "Keep a credible concession in reserve when a counteroffer is plausible. "
                         "If the other participant makes a counteroffer, re-evaluate from that new evidence.")
        elif moves:
            lines.append("Compare substantive concessions to the last rejected offer. Search for a small "
                         "mutual gain before giving up. Factor in all additional fees and the risk of exit.")
        self.note = "\n".join([self.note,*lines])

    def reason(self, action):
        if self.repeat>=2:
            if action["action"]=="propose":
                return "unmoved_demand", ("They repeated the same terms after your counter. Recheck the cost "
                                          "of delay and whether the new offer addresses the impasse.")
            if self.meta[action["action"]] == self.meta["fixed"]:
                return "", ""
        return super().reason(action)
