"""Synthetic before-action cases for self-review, separate from the hidden screening decks."""
from strategy import Candidate, context


def comparisons():
    rows = []
    for built, rank in ((0,0), (0,1), (1,3), (3,0), (2,4)):
        appearances = ("unseen","held_by_partner","known_other","discarded") if rank < 4 else ("unique",)
        for place in appearances:
            def card(c, r):
                return {"color":c, "rank":r}
            def known(c=None, r=None):
                return dict(color=c, rank=r, plausible_colors=[c] if c else list("RYGWB"),
                            plausible_ranks=[r] if r is not None else list(range(5)))
            active = [dict(action_type="DISCARD", card_index=i) for i in range(5)]
            partner = [card("G",0),card("Y",2),card("Y",3),card("B",0),card("B",2)]
            mine = [known("W",rank)] + [known() for _ in range(4)]
            if place == "held_by_partner":
                partner[-1] = card("W",rank)
            if place == "known_other":
                mine[-1] = known("W",rank)
            state = dict(seat="P0", round=9, people=["P0","P1"], rank_copies=[3,2,2,2,1],
                         deck_size=38-built-int(place=="discarded"),
                         life_tokens=3, information_tokens=2, fireworks=dict(R=2,Y=0,G=0,W=built,B=0),
                         partner_hand=partner, own_card_knowledge=mine, partner_card_knowledge=[known() for _ in range(5)],
                         discard_pile=([card("W",rank)] if place=="discarded" else []),legal_moves=active)
            value = Candidate().value(context(state,active), "identity", active[0], ("W",rank))
            rows.append(dict(color="W", progress=built, native_rank=rank, other_copy=place,
                             utility_if_discarded=value))
    return rows
