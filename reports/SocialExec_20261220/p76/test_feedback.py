"""Binary outcomes, neutral voting, identity of model programs, and withholding future feedback."""
from fractions import Fraction

import pytest

from reports.SocialExec_20261220.p74 import evaluate as earlier
from reports.SocialExec_20261220.p76 import study
from socialrsi.agents.socialexec_feedback.votes import recommend, resolve, support


@pytest.mark.parametrize("w,l,expected",[
    (0,0,1),(1,0,Fraction(3,2)),(0,1,Fraction(1,2)),(2,0,Fraction(7,3)),
    (0,2,Fraction(1,3)),(1,1,Fraction(2,3)),
])
def test_likelihood(w,l,expected):
    assert support(w,l)==expected


def test_one_game_settlement_and_no_update_without_a_challenge():
    previous = dict(step=0,base=0,votes={"a":True,"b":False})
    stats = {"a":[0,0],"b":[0,0]}
    resolve(previous,stats,1,1)
    assert stats == {"a":[1,0],"b":[0,0]}
    resolve(dict(previous,step=1),stats,2,0)
    assert stats == {"a":[1,1],"b":[0,0]}
    with pytest.raises(ValueError):
        resolve(previous,stats,2,0)


def test_equal_prior_ties_keep_the_original_even_with_unanimous_challenge():
    stats = {"a":[0,0],"b":[0,0]}
    votes = {"a":True,"b":True}
    assert recommend(stats,votes,True) == (False,0.5)
    assert recommend(stats,votes,False) == (True,0.5)
    resolve(dict(step=0,base=0,votes=votes),stats,1,1)
    assert recommend(stats,votes,True)[0]
    assert not recommend(stats,{"a":True,"b":False},True)[0]


def test_changing_the_previous_action_does_not_invert_the_reward_label():
    for switched in (True,False):
        stats = {"a":[0,0]}
        data = dict(resolved_through=0,prior_wins_losses={"a":[0,0]},votes={"a":switched},
                    weight=0.5 if switched else 0.0,use_history=False)
        study.settle(stats,dict(comparison=data),1,1,switched,"vote")
        assert stats["a"]==[int(switched),0]


def test_ledger_condition_is_checked_before_current_result():
    stats = {"a":[0,0]}
    future = {"resolved_through":1,"prior_wins_losses":{"a":[1,0]},"votes":{"a":True},
              "use_history":True,"weight":0.6}
    with pytest.raises(AssertionError):
        study.settle(stats,dict(comparison=future),1,1,True,"feedback")


def test_four_sources_are_the_same_for_both_policies():
    templates = study.templates()
    src = {a:v.export()["files"]["strategy.py"] for a,v in templates.items()}
    assert src["vote"].replace("_use_history = False","_use_history = True")==src["feedback"]
    assert all(src["base"] in text for text in src.values())
    assert "memory.json" not in templates["feedback"].export()["files"]


def test_disjoint_predeclared_repetitions():
    past = {r["pair"] for r in earlier.dev()+earlier.repeat_cases()}
    current = study.more()
    assert len(current)==12 and {r["task"]["repeat"] for r in current}=={4,5}
    assert not past.intersection(r["pair"] for r in current)
