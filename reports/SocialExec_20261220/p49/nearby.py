"""Proposals one chip from a visible counteroffer. No opponent estimates or action selection."""
from socialrsi.workspace import domain


def nearby(view):
    if not view["can_accept"] or view["actions_elapsed"]+2>view["max_actions"]:
        return []
    origin = view["incoming_offer_for_me"]
    pool = view["total_chip_pool"]
    if len(origin) != len(pool) or any(not 0 <= n <= b for n,b in zip(origin,pool)):
        raise ValueError("Unexpected chip vector")
    candidates = []
    for i,limit in enumerate(pool):
        for change in (-1,1):
            vec = list(origin)
            vec[i] += change
            if 0 <= vec[i] <= limit and vec != view["own_initial_chips"]:
                candidates.append((i,change,vec))
    rows = []
    fees = (view["actions_elapsed"]+2) * view["rules"]["action_cost"]
    # The existing domain interface accepts up to eight holdings per query.
    for start in range(0,len(candidates),8):
        batch = candidates[start:start+8]
        result = domain.query("ct",view,{"holdings":[vec for _,_,vec in batch]})
        for (i,change,vec),value in zip(batch,result["rows"],strict=True):
            if value["holding"] != vec:
                raise ValueError("Mismatched domain result")
            rows.append(dict(offer=vec,color=view["color_names"][i],change=change,
                             own_gain=value["gain"],net_if_accepted=value["gain"]-fees))
    return rows
