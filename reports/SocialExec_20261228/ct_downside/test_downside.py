"""Offline regression checks. No live journal, credentials or native states."""
from copy import deepcopy
import json
import pytest

from reports.SocialExec_20261228.ct_downside.downside import compare
from reports.SocialExec_20261228.ct_downside import study,inputs
from reports.SocialExec_20261228.ct_downside.score import realized


def case(p,x,y):
    return dict(p=p,success_net=x,failure_net=y)


def test_realized_returns_use_only_costs_after_the_decision():
    action=case(.6,498,-2)
    def trace(actual,score,more=False):
        return dict(score=score,turns=[dict(actual=actual)]+([{}] if more else []))
    assert realized(action,trace(1,497),1)==("accepted",None)
    assert realized(case(1,499,None),trace(None,498),1)==("fixed",None)
    assert realized(action,trace(0,-3),1)==("ended",0)
    assert realized(action,trace(0,546,True),1)==("continued",549)
    assert realized(action,trace(0,-7,True),1)==("continued",-4)
    with pytest.raises(RuntimeError):
        realized(action,trace(0,-4),1)


def test_reference_and_critical_probability():
    a=case(1,499,None)
    b=case(.35,548,-2)
    result=compare(a,b)
    assert result["p_at_tie"]==pytest.approx(501/550)
    assert result["alternative_value"]==pytest.approx(190.5)
    assert not result["improves"]
    assert not compare(a,dict(b,p=result["p_at_tie"]))["improves"]
    assert compare(a,dict(b,p=.92))["improves"]


def test_knows_when_an_event_is_bad():
    r=compare(case(.5,1,5),case(.1,-5,5))
    assert r["improves"] and r["improves_if_probability"]=="below"
    assert r["p_at_tie"]==pytest.approx(.2)


@pytest.mark.parametrize("draft",[case(1,1,None),case(0,None,-1),case(.2,1,1),case(.2,2,3)])
def test_fixed_or_out_of_range(draft):
    r=compare(case(1,4,None),draft)
    assert "p_at_tie" not in r and not r["improves"]


@pytest.mark.parametrize("draft",[case(None,2,1),case(.4,None,0),case(.4,2,None)])
def test_no_unstated_zero_assumption(draft):
    assert compare(case(1,4,None),draft) is None


@pytest.mark.parametrize("p",[-.01,1.01,True,float("nan"),float("inf")])
def test_reject_invalid_probability(p):
    with pytest.raises(ValueError):
        compare(case(1,4,None),case(p,2,4))


def packet():
    a=dict(case(1,10,None),move=dict(action="accept"),event="certain")
    b=dict(case(.2,14,-2),move=dict(action="withdraw"),event="hypothetical")
    return dict(request=dict(view=dict(can_accept=True),history=[],program=a,draft=b),
                status="review",comparison=compare(a,b))


def test_only_derived_evidence_differs():
    req=packet()
    before=deepcopy(req)
    a,b=[study.messages(req,x) for x in inputs.ARMS]
    left,right=[json.loads(m[1]["content"]) for m in (a,b)]
    assert right.pop("no_recovery_calculation")["p_at_tie"]==.75
    assert left==right and a[0]==b[0] and req==before
    assert "p_at_tie" not in a[1]["content"]
    for status in ("pass","same","unknown"):
        with pytest.raises(RuntimeError):
            study.messages(dict(req,status=status),"threshold")


def test_never_send_outcomes_or_privileged_state():
    req=packet()
    req["request"]["view"]["opponent_goal"]="private"
    with pytest.raises(RuntimeError):
        study.messages(req,"plain")
    req=packet()
    req["request"]["program"]["score"]=7
    with pytest.raises(RuntimeError):
        study.messages(req,"threshold")


def test_revision_has_to_pick_a_supplied_action():
    iterator=iter([{"choice":"third"},{"choice":"program","prediction":.4}])
    r=study.one(lambda *args:json.dumps(next(iterator)),"primary","x","plain",packet())
    assert r["move"]=={"action":"accept"} and len(r["attempts"])==2
    assert r["p"] is None


def test_no_result_from_past_action_used_in_current_forecast():
    req=packet()
    req["request"]["draft"]["move"]={"action":"propose","offer":[0,1,0,0,1]}
    req["request"]["view"]["total_chip_pool"]=[2,2,2,2,2]
    iterator=iter([{"choice":"draft","prediction":None},{"choice":"draft","prediction":.8}])
    r=study.one(lambda *args:json.dumps(next(iterator)),"primary","x","threshold",req)
    assert len(r["attempts"])==2 and r["p"]==.8
    assert req["request"]["draft"]["p"]==.2
