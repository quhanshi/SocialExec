"""No account, server, game results or benchmark policy required."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest
from reports.SocialExec_20261228.ct_expected_value import study, repeat
from socialrsi.experiments.socialexec_main.expectation import compare_values


@pytest.fixture
def alternate(tmp_path,monkeypatch):
    monkeypatch.setattr(study,"ROOT",tmp_path)
    branches=[dict(condition="end",p=.25,gain=4,cost=1,terminal=True,continuation=0),
              dict(condition="continue",p=.75,gain=0,cost=1,terminal=False,continuation=None)]
    row=dict(move={"action":"a"},branches=branches,branch_assumptions="uncertain")
    raw=dict(data=dict(view={},history=[],program={},draft={}),
             evidence=dict(version="original",actions=[row],valuation=compare_values([branches])))
    root=tmp_path/"preflight1"
    study.save(root/"packets"/"primary"/"A.json",raw)
    study.save(root/"ready.json",{"packets":{"primary/A":study.sha(study.dump(raw))}})
    case=deepcopy(raw)
    case["evidence"]["version"]="hypothesis"
    alt=case["evidence"]["actions"][0]
    alt["branch_assumptions"]="one cycle"
    alt["branches"][1]["continuation"]=6
    case["evidence"]["valuation"]=compare_values([alt["branches"]])
    return case


def test_arms_share_the_scenario_but_only_one_sees_aggregates(alternate):
    case=study.add_scenario("primary","A",alternate)
    a,b=[study.messages(case,arm) for arm in study.ARMS]
    assert a[0]==b[0]
    left,right=[json.loads(x[1]["content"]) for x in (a,b)]
    values=right["comparison"].pop("valuation")
    assert left==right
    row=left["comparison"]["actions"][0]
    assert row["branches"][1]["continuation"] is None
    assert row["hypothetical_only"]==dict(assumptions="one cycle",estimates=[dict(branch=1,continuation=6)])
    assert values["values"][0]["expected"] is None
    assert values["if_assumed"]["values"][0]["expected"]==4.5


@pytest.mark.parametrize("index,field,value",[
    (0,"p",.75),(0,"gain",0),(0,"continuation",5),(0,"terminal",False),
    (1,"cost",0),(1,"condition","another event"),(1,"continuation",None),(1,"continuation",True)])
def test_cannot_replace_known_fields_or_omit_an_estimate(alternate,index,field,value):
    alternate["evidence"]["actions"][0]["branches"][index][field]=value
    with pytest.raises(RuntimeError):
        study.add_scenario("primary","A",alternate)


def test_cannot_replace_original_visible_input(alternate):
    alternate["data"]["history"].append("additional information")
    with pytest.raises(RuntimeError,match="visible input drift"):
        study.add_scenario("primary","A",alternate)


def test_repeat_matches_both_original_inputs_before_dispatch(alternate,monkeypatch):
    packet=study.add_scenario("primary","A",alternate)
    for arm in study.ARMS:
        digest=study.sha(study.dump(study.messages(packet,arm)))
        study.save(study.ROOT/"choices"/"primary"/arm/"A.json",
                   dict(input_sha=study.sha(study.dump(packet)),attempts=[dict(prompt=digest)]))
    monkeypatch.setattr(study,"packets",lambda _:{"A":packet})
    seen=[]
    monkeypatch.setattr(study.runner,"run",lambda jobs,work,n:seen.extend(jobs))
    args=SimpleNamespace(task="smoke",arms=study.ARMS,workers=1,tag="primary_repeat")
    study.decisions(args)
    assert seen==[("A",a) for a in reversed(study.ARMS)]
    packet["data"]["history"].append("changed")
    with pytest.raises(RuntimeError,match="repeat input drift"):
        study.decisions(args)
    assert len(seen)==2


def test_repeat_keeps_conditions_and_board_weights():
    rows=[]
    for opening,a,b in (("x",0,4),("x",6,2),("y",-1,3)):
        rows.append(dict(opening=opening,program=0,branches_first=0,branches_repeat=0,branches_average=0,
                         expected_value_first=a,expected_value_repeat=b,expected_value_average=(a+b)/2))
    r=next(x for x in repeat.estimates("scope",rows) if x["draw"]=="average" and x["ref"]=="branches")
    assert (r["conditions"],r["boards"])==(3,2)
    assert r["condition_delta"]==pytest.approx(7/3)
    assert r["board_delta"]==2
