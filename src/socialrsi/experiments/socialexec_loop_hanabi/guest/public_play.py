"""Before a move, predict the partner's immediate PLAY from what its clues would prove."""
if __package__:
    from .cards import certainty, contexts, hand, partner_options
else:
    from cards import certainty, contexts, hand, partner_options


def key(move):
    action = move["action_type"]
    if action == "REVEAL_COLOR":
        return "C"+move["color"]
    if action == "REVEAL_RANK":
        return "R"+str(move["rank"])
    return {"PLAY":"P","DISCARD":"D"}[action]+str(move["card_index"])


def condition(state, move, total, good):
    """Mass of non-terminal branches where a known play follows, and a learning bucket.

    A bucket is known before acting only if *all* possible reply branches agree.
    """
    options = partner_options(state, move)
    rows = contexts(state, move, total, good)
    if not rows:
        return None, None
    certain = [certainty(options, f)==1 for f,_ in rows]
    if all(certain):
        return 1.0, "sure"
    if not any(certain):
        return 0.0, "other"
    return sum(w for flag,(_,w) in zip(certain,rows) if flag), None


class PublicPlay:
    """Mix two hypotheses, re-estimated separately in each game.

    Both agree when clues prove a play. Otherwise the first pools all responses and
    the second separates hints from non-hints. Their equal initial odds are updated
    using only probability assigned to each newly revealed partner action.
    """
    def __init__(self):
        self.counts = {k:[0,0] for k in ("sure","other","other_hint","other_move")}
        self.hint_weight = 0.5
        self.buckets = {}
        self.pending = None
        self.current = None

    def _rate(self, k):
        n, y = self.counts[k]
        # One directional pseudo-observation on top of a uniform Beta(1,1).
        return ((2 if k in ("sure","other_hint") else 1) + y) / (n+3)

    def _rates(self, mass, kind):
        if mass is None:
            return 0.5, 0.5
        sure = self._rate("sure")
        return tuple(mass*sure+(1-mass)*self._rate(k) for k in ("other", kind))

    def prepare(self, state):
        if self.current is not None or self.pending is not None:
            raise ValueError("an earlier forecast remains open")
        total, good = hand(state)
        forecasts, buckets = {}, {}
        for move in state["legal_moves"]:
            w, bucket = condition(state, move, total, good)
            group = "other_hint" if move["action_type"].startswith("REVEAL_") else "other_move"
            pooled, split = self._rates(w,group)
            p = (1-self.hint_weight)*pooled + self.hint_weight*split
            forecasts[key(move)] = [None if w is None else round(w,6), round(p,7)]
            buckets[key(move)] = bucket, group, pooled, split
        self.buckets = buckets
        self.current = {
            "play_chance":[round(sum(d.values())/total,7) for d in good],
            "impossible":[i for i,d in enumerate(good) if not d],
            "certain":[i for i,d in enumerate(good) if sum(d.values())==total],
            "observed":{k:list(v) for k,v in self.counts.items()},
            "hint_weight":round(self.hint_weight,6),
            "replies":forecasts,
        }
        return self.current

    def commit(self, move):
        if self.current is None:
            raise ValueError("no prior forecast")
        code = key(move)
        p = self.current["replies"][code][1]
        self.pending = self.buckets[code], p
        self.current = None
        self.buckets = {}
        return p

    def observe(self, y):
        if self.pending is None or y not in (None,0,1):
            raise ValueError("bad settlement")
        (bucket, group, pooled, split), p = self.pending
        self.pending = None
        if y is not None:
            w = self.hint_weight
            a = (1-w)*(pooled if y else 1-pooled)
            b = w*(split if y else 1-split)
            self.hint_weight = b/(a+b)
            # Where a hidden self-play could change the category, use the marginal
            # likelihood above and leave the category counts alone.
            if bucket is not None:
                for k in ([bucket,group] if bucket=="other" else [bucket]):
                    self.counts[k][0] += 1
                    self.counts[k][1] += y
        return dict(condition=bucket, reply_p=p if y is not None else None,
                    hint_weight_after=round(self.hint_weight,6))
