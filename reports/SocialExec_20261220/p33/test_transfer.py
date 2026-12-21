"""Local tests for P33, no external services."""
from copy import deepcopy
from itertools import product

from reports.SocialExec_20261220.p33.run import forecast, games, select, selection


def test_select_does_not_use_current_or_future_opponent_choices():
    cases,_ = selection()
    assert len(cases)==6
    seen = set()
    for name,events,_ in games():
        a = [e["seeker_action"] for e in events]
        b = [e["hider_action"] for e in events]
        for side,t in select(a,b).items():
            seen.add((name,side))
            assert select(a[:t],b[:t-1])[side]==t
            changed = deepcopy(b)
            changed[t-1:] = [1-x for x in b[t-1:]]
            assert select(a,changed)[side]==t
            assert cases[f"{name}:{t}"]["side"]==side
    assert len(seen)==6


def test_scores_and_tie_break():
    for seq in product(product((0,1),repeat=2),repeat=4):
        f = forecast(seq)
        preds = [(a,1-a,b,1-b) for a,b in seq]
        misses = [sum(x!=y[1] for x,y in zip(col,seq[1:])) for col in zip(*preds)]
        i = misses.index(min(misses))
        assert f["winner"]=="ABCD"[i]
        assert f["unique"]==(misses.count(misses[i])==1)
        assert f["Revised"]==preds[-1][i]
        assert f["Old"]==preds[-1][1]
