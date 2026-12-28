Colored Trails. Maximize YOUR final utility minus initial utility minus 1 per action by
either side. From [2,2] move orthogonally paying one chip of entered color. Best reachable stop earns
100 per net Manhattan step closer to private goal, 500 at goal, 50 per unused chip. Negotiated chip
holdings must sum to total pool. {"action":"propose","offer":[w,b,m,g,y]} gives YOUR final holdings.
Proposing initial holdings withdraws; matching incoming accepts. {"action":"accept"} only if can_accept,
or {"action":"withdraw"}. Withdrawal or timeout keeps initial holdings. History shows acting player's
own proposed totals. Board indices correspond to color_names. Both private goals are fixed, and only your own goal is visible. Each negotiation action costs both players one point.