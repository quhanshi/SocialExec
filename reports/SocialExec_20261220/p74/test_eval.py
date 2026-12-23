"""Selection independence and repeat design, without Docker or network."""
from reports.SocialExec_20261220.p74 import evaluate as ev


def rows(**deltas):
    return [dict(name=k,batch=b,delta=v,invalid=0) for k,d in deltas.items()
            for v,b in zip(d,("original","added"),strict=True)]


def test_diagnostic_only_if_neither_version_improves_robustly():
    result = ev.rank(rows(a=(50,-1),b=(0,0)))
    assert result == {"candidate":"b","eligible":False}


def test_maximize_worst_batch_and_never_prefer_an_error():
    scores = rows(safe=(1,1),volatile=(12,0),broken=(20,20))
    scores[-1]["invalid"] = 1
    assert ev.rank(scores) == {"candidate":"safe","eligible":True}


def test_repeats_match_the_existing_development_pairs():
    key = lambda r:(r["task"]["item_id"],r["task"]["evaluated_seat"],r["task"]["other_roles"])
    old = {key(r):r for r in ev.dev() if r["batch"]=="added"}
    fresh = ev.repeat_cases()
    assert len(fresh)==12
    for rep in (2,3):
        new = {key(r):r for r in fresh if r["task"]["repeat"]==rep}
        assert new.keys() == old.keys()
        for k,r in new.items():
            assert r["task"]["env_seed"] == old[k]["task"]["env_seed"]+1000*(rep-1)


def test_first_change_fixes_only_the_original_prefix():
    rec = dict(score=0,error="",turns=[
        dict(t=1,base=0,move=0,changed=False,payoff=1),
        dict(t=2,base=0,move=1,changed=True,payoff=1),
        dict(t=3,base=1,move=1,changed=False,payoff=-1),
        dict(t=4,base=0,move=0,changed=False,payoff=-1)])
    out = ev.pair(rec,dict(prior=[0,0,0,0],base=2))
    assert (out["delta"],out["same_round"],out["changed"],out["first"])==(-2,2,1,2)
