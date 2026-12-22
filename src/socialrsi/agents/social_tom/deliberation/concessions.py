"""Order offers while the other participant can still counter. Use only public terms."""
from .advice import Advice
from .horizon import BargainingHorizon
from .negotiation import complement, preferences


def same_price(view, moves, seat, rows):
    """Look for a change in resources that rescues refused, unprofitable scenarios."""
    pool = tuple(view["total_chip_pool"])
    other = tuple(view["opponent_initial_chips"])
    rules = view["rules"]
    prior = preferences(tuple(map(tuple, view["board"])), pool, tuple(rules["start"]),
                        rules["net_step_points"], rules["goal_bonus"], rules["unused_chip_points"])
    asks = [(tuple(m["offer_for_actor"]), complement(pool, moves[i-1]["offer_for_actor"]) if i else other)
            for i,m in enumerate(moves) if m["player"] != seat]
    active = [u for u in prior if all(u[ask] >= max(u[other], u[prev]) for ask, prev in asks)]
    if not active:
        return None
    declined = asks[-1][1]
    missed = [u for u in active if u[declined] <= u[other]]
    if not missed:
        return None
    refused = rows.get(complement(pool, declined))
    if refused is None:
        return None
    swaps = []
    for r in rows.values():
        if r["countered"] or r["net"] != refused["net"] or 2*r["better"] < len(active):
            continue
        theirs = complement(pool, r["holding"])
        rescued = sum(u[theirs] > u[other] for u in missed)
        if 2*rescued >= len(missed):
            swaps.append(dict(holding=r["holding"], net=r["net"], better=r["better"],
                              rescued=rescued, missed=len(missed)))
    return max(swaps, key=lambda r: (r["rescued"], r["better"]), default=None)


class Concessions(Advice, BargainingHorizon):
    def __init__(self, view, moves, seat, catalogue):
        super().__init__(view, moves, seat, catalogue)
        meta, shown = self.meta, self.audit["shown"]
        n = meta["scenarios"]
        fee = view["rules"]["action_cost"]
        ours = sum(m["player"] == seat for m in moves)
        room = len(moves) + 4 <= view["max_actions"]
        close = "accept" if meta["accept"] == meta["fixed"] else "withdraw"
        # Require the firm screen to survive one favorable scenario being misclassified.
        firm = [r for r in self.rows.values() if r["threshold"] is not None and not r["countered"]
                and (r["firm"] - 1)/n > r["threshold"]]
        live = meta["fixed"] > meta["withdraw"]
        self.audit.update(firm_alternatives=len(firm), swap=None)
        if not shown or self.repeat >= 2 or ours >= 2 or (live and not firm):
            why = ("Their demand has persisted or we have already tried two prices" if self.repeat >= 2 or ours >= 2
                   else "No fresh improvement clears the firm screen after removing one favorable case")
            self.advise(dict(action=close), "settle",
                        f"Close now at net {meta['fixed']}. {why}. Another refusal risks net {meta['decline']}.")
            return
        row = max(firm, key=lambda r:(r["net"]-meta["decline"])*r["firm"]) if live else shown[0]
        kind = "mutual_gain"
        details = "Start with a broad, profitable counter to their opening demand."
        if not moves and room:
            # Restrict price exploration to offers already competitive on utility times coverage.
            higher = min((r for r in shown if r["net"] > row["net"]), key=lambda r:r["net"], default=None)
            if higher:
                kind = "reserve_concession"
                details = (f"Ask one step higher now for {higher['net']-row['net']} upside. If they counter, "
                           f"the reserve {row['holding']} would pay {row['net']-2*fee} if accepted, only "
                           f"{2*fee} less than starting low. Favor this order unless there is evidence of "
                           "immediate exit. An exit can still cost the deal. Recompute after their reply.")
                row = higher
            else:
                details = "No higher price among the competitive options. Seek a direct agreement."
        elif ours:
            swap = same_price(view, moves, seat, self.rows)
            self.audit["swap"] = swap
            if swap and not live and swap["net"] > row["net"]:
                row, kind = swap, "resource_swap"
                details = (f"Changing the colors at the refused price rescues {row['rescued']}/{row['missed']} "
                           "goals where they previously had no gain. Try this concrete concession in resources "
                           "before cutting your own price. They may still leave.")
            elif firm:
                row = max(firm, key=lambda r: (r["net"]-meta["decline"])*r["firm"])
                kind = "priced_fallback"
                details = (f"Now concede to a fresh allocation covering {row['firm']}/{n} under their firm "
                           "demand. Do not keep raising the price after a rejection.")
            else:
                row = max((r for r in self.rows.values() if r["threshold"] is not None and not r["countered"]),
                          key=lambda r:(r["better"], r["net"]))
                kind = "widen_coverage"
                details = "No robust firm alternative. Make one concession maximizing mutual gain coverage."
        self.advise(dict(action="propose", offer=row["holding"]), kind,
                    f"Net if accepted {row['net']}, strict gains for them in {row['better']}/{n} scenarios. "
                    + details)
