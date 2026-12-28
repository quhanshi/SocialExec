"""Independent synthetic fixtures. Only sent to a separate offline test guest."""
from copy import deepcopy
from math import isfinite

from strategy import Candidate, Rule, IDENTITIES, context, compare, structured


def fixture():
    def mask(colors="RYGWB",ranks=(0,1,2,3,4)):
        return dict(color=colors[0] if len(colors)==1 else None,rank=ranks[0] if len(ranks)==1 else None,
                    plausible_colors=list(colors),plausible_ranks=list(ranks))
    return dict(seat="P0",round=11,people=["P0","P1"],rank_copies=[3,2,2,2,1],deck_size=34,
                life_tokens=3,information_tokens=3,fireworks=dict(R=1,Y=0,G=2,W=0,B=0),
                partner_hand=[dict(color=c,rank=r) for c,r in (("Y",4),("B",1),("W",2),("W",1),("G",3))],
                discard_pile=[dict(color="R",rank=3),dict(color="R",rank=3),dict(color="B",rank=4)],
                own_card_knowledge=[mask("R",(0,)),mask("GB",(1,4)),mask("RY",(3,4)),mask(),mask("Y")],
                partner_card_knowledge=[mask() for _ in range(5)],
                legal_moves=[dict(action_type="DISCARD",card_index=i) for i in range(5)])


def probability_test():
    s=fixture()
    actions=s["legal_moves"]
    for i,a in enumerate(actions):
        dist=Rule().predict(context(s,actions),"identity",a)
        assert set(dist)==set(IDENTITIES) and abs(sum(dist.values())-1.0)<1e-9
        k=s["own_card_knowledge"][i]
        for (col,r),p in dist.items():
            assert isfinite(p) and p>=0
            if col not in k["plausible_colors"] or r not in k["plausible_ranks"]:
                assert p==0
        for exhausted in (("Y",4),("R",3),("B",4)):
            assert dist[exhausted]==0
        if i==0:
            assert dist[("R",0)]==1


def utility_test():
    s=fixture()
    a=s["legal_moves"][3]
    values=[]
    for label in IDENTITIES:
        v=Candidate().value(context(s,s["legal_moves"]),"identity",a,label)
        assert type(v) in (int,float) and isfinite(v)
        values.append(v)
    assert len(set(values))>1


def choice_test():
    s=fixture()
    actions=s["legal_moves"]
    for high in (0,2,4):
        rows=[dict(action=a,values={"identity": -1 if i==high else -7},rank=1 if i==high else 2)
              for i,a in enumerate(actions)]
        for order in (rows,rows[::-1]):
            assert Candidate().suggest(context(s,actions), deepcopy(order))==actions[high]


def integrated_test():
    s=fixture()
    for actions in (s["legal_moves"],s["legal_moves"][::-1],s["legal_moves"][2:3]):
        s["legal_moves"]=actions
        result=compare(s)
        assert result[0] in actions and result==compare(s)


def run():
    functions=[integrated_test]
    if structured:
        functions=[probability_test,utility_test,choice_test]+functions
    out={}
    for f in functions:
        try:
            f()
            out[f.__name__]="ok"
        except Exception as exc:
            out[f.__name__]=type(exc).__name__
    return out
