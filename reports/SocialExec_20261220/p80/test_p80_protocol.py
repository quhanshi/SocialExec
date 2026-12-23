"""Protocol checks using synthetic cases and archived replies. Never run a guest or call a model."""
from copy import deepcopy

import pytest

from reports.SocialExec_20261220.p80 import author, develop, protocol, provenance, trial
from reports.SocialExec_20261220.p80.report import divergence


def test_sampling():
    batches=protocol.batches()
    assert protocol.seal()["plan"]==author.sha256_file(author.HERE/"PLAN.md")
    assert len({ts[0].env_seed for ts in batches.values()})==len(batches)
    assert len({ts[0].opening_sha256 for s,ts in batches.items() if s in ("A","B","C","oldB","oldC")})==5
    assert all(len(ts)==2 and tuple((t.evaluated_seat,t.other_roles) for t in ts)==protocol.SEATS
               for ts in batches.values())
    known=set(author.read(protocol.PRIOR/"holdout.json")["rhs"]["exclude_from_formal_evaluation"])
    assert all(t.item_id not in known for s in ("B","C") for t in batches[s])
    for s in protocol.VALIDATION[1:]:
        for task in batches[s]:
            original,=[old for panel in ("oldB","oldC") for old in batches[panel]
                       if old.item_id==task.item_id and old.evaluated_seat==task.evaluated_seat]
            assert original.opening_sha256==task.opening_sha256 and original.repeat==0
            assert task.repeat>0 and task.env_seed==original.env_seed+1000*task.repeat
            assert task.pair_key!=original.pair_key
    assert trial.screens("B2")==("A","B")


def test_gate_is_strict_paired_and_ordered():
    rows=[dict(seat=a,other=b,text=0,score=x) for (a,b),x in zip(protocol.SEATS,[10,-10])]
    assert not protocol.passed(rows)
    rows[-1]["score"]=-8
    assert protocol.passed(rows)
    assert not protocol.passed(rows[:1]) and not protocol.passed([rows[0],rows[0]])
    rows[1]["score"]=None
    assert not protocol.passed(rows)
    calls=[]
    def evaluate(name,stage):
        calls.append((name,stage))
        return dict(positive=(name,stage) in {("second","A"),("third","A"),("third","B")})
    winner,attempts=trial.select(["first","second","third","ignored"],"B2",evaluate)
    assert winner=="third" and len(attempts)==5
    assert calls==[("first","A"),("second","A"),("second","B"),("third","A"),("third","B")]


def test_balancing_and_incomplete_panel():
    rows=[dict(pair=t["pair_key"],seat=t["evaluated_seat"],other=t["other_roles"],
               score=40 if t["other_roles"]=="WSLS" else 0) for t in develop.development()]
    assert develop.grade(rows)[0]==20
    assert develop.grade(rows[:-1]) is None
    assert develop.ranking(dict(b=rows,a=rows))==["a","b"]
    rows[-1]["error"]="invalid"
    assert develop.ranking(dict(a=rows))==[]


def test_standalone_checks_only():
    packet=author.read(author.HERE/"authors/g01/response.json")
    for filename in ("strategy.py","signals.py","checks.py"):
        modified=deepcopy(packet)
        tag="@@FILE "+filename+"\n"
        assert tag in modified["text"]
        modified["text"]=modified["text"].replace(tag,tag+"import random\nrandom.seed(1)\n")
        if filename=="checks.py":
            assert provenance.rebuild(modified)[1]["test_seed"]
        else:
            with pytest.raises(ValueError,match="reset random"):
                provenance.rebuild(modified)


def test_reject_truncation_or_mismatched_body():
    packet=author.read(author.HERE/"authors/g06/response.json")
    with pytest.raises(ValueError,match="truncated"):
        provenance.rebuild(packet)
    packet=author.read(author.HERE/"authors/g01/response.json")
    packet["text"]="@@FILE auto.py\npass\n"+packet["text"]
    with pytest.raises(ValueError,match="entrypoint"):
        provenance.rebuild(packet)


def test_divergence_is_only_same_history_at_first_change():
    left=dict(pair="p",opening="a",score=1,moves=[0,1,1],info=[dict(payoff=r) for r in (1,-1,1)])
    right=dict(pair="p",opening="a",score=1,moves=[0,0,1],info=[dict(payoff=r) for r in (1,1,-1)])
    assert divergence(left,right)==dict(first=2,changed=1,initial_delta=-2,after_delta=2)
    assert divergence(left,left)==dict(first="",changed=0,initial_delta=0,after_delta=0)
    with pytest.raises(AssertionError):
        divergence(left,dict(right,pair="other"))
