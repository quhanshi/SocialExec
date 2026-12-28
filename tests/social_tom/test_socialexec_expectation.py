"""Offline expectation arithmetic and SocialExec workspace integration."""
import json
import math
from itertools import product
from random import Random

import pytest

from socialrsi.experiments.socialexec_main import action_comparison, author, batch, controller, native
from socialrsi.experiments.socialexec_main.expectation import expected_value, compare_values
from socialrsi.experiments.socialexec_main.policy import Policy
from socialrsi.workspace.policy_file import FileError


def branch(label,p,gain,*,cost=0,future=0,terminal=True):
    return dict(condition=label,p=p,gain=gain,cost=cost,continuation=future,terminal=terminal)


def sure(x):
    return [branch("certain",1,x)]


def test_break_even_keeps_success_fixed_and_includes_later_return():
    alt = [branch("success",.2,550,cost=3),
           branch("another opportunity",.78,0,cost=3,future=499,terminal=False),
           branch("lost opportunity",.02,0,cost=3)]
    out = compare_values([sure(498),alt])
    assert out["values"][1]["expected"]==pytest.approx(496.22)
    assert out["comparisons"][0]["delta_bounds"]==pytest.approx([-1.78,-1.78])
    t = next(x for x in out["thresholds"] if x["branch"]==2 and x["balancing_branch"]==1)
    assert t["p_at_tie"]==pytest.approx(8.2/499)
    for shift in (-.001,0,.001):
        p = t["p_at_tie"]+shift
        v=expected_value([alt[0],dict(alt[1],p=.8-p),dict(alt[2],p=p)])
        assert v["expected"]==pytest.approx(498-499*shift)
    assert compare_values([alt,sure(498)])["thresholds"][-1]["action"]==0


def test_unknown_continuation_is_never_filled_with_zero():
    alt = [branch("success",.2,547),branch("other",.8,0,future=None,terminal=False)]
    r=compare_values([sure(498),alt])
    assert r["values"][1]==dict(expected=None,bounds=None,missing_values=[1])
    assert r["comparisons"][0]["delta_bounds"] is None and not r["thresholds"]
    assert r["missing_returns"][0]["net_at_tie"]==pytest.approx(485.75)
    assert expected_value([branch("a",1,5),dict(alt[1],p=0)])["expected"]==5
    assert not compare_values([sure(498),[dict(alt[0],p=None),dict(alt[1],p=None)]])["missing_returns"]


def test_partial_probabilities_and_feasible_bounds():
    opts = [branch("ok",.2,547),branch("later",None,496),branch("end",None,-3)]
    out=compare_values([sure(498),opts])
    assert out["values"][1]["expected"] is None
    assert out["values"][1]["bounds"]==pytest.approx([107,506.2])
    assert len(out["thresholds"])==1 and out["thresholds"][0]["p_at_tie"]==pytest.approx(8.2/499)
    opts[2]["p"]=[.02,.15]
    out=compare_values([sure(498),opts])
    assert not out["thresholds"] and out["comparisons"][0]["delta_bounds"][1]<0
    assert expected_value([branch("a",.4,10),branch("b",None,20)])["expected"]==16


def test_intervals_are_optimized_with_shared_probability_mass():
    r=expected_value([branch("a",[.1,.8],[-1,2],cost=[.5,2],future=[-5,1],terminal=False),
                      branch("b",[.4,.7],10)])
    assert r["bounds"]==pytest.approx([.6*(-8)+.4*10,.3*2.5+.7*10])
    assert r["expected"] is None
    assert expected_value([branch("a",None,1),branch("b",None,1)])["expected"]==1


def test_linear_bounds_agree_with_exhaustive_grid():
    rand=Random(8751)
    grid=[q for q in product(range(11),repeat=3) if sum(q)==10]
    for _ in range(200):
        point=rand.choice(grid)
        limits=[(rand.randint(0,n),rand.randint(n,10)) for n in point]
        gains=[rand.randint(-500,500) for _ in point]
        branches=[branch(str(i),[l/10,h/10],g) for i,((l,h),g) in enumerate(zip(limits,gains))]
        scores=[sum(n*g for n,g in zip(q,gains))/10 for q in grid if
                all(l<=n<=h for (l,h),n in zip(limits,q))]
        assert expected_value(branches)["bounds"]==pytest.approx([min(scores),max(scores)],abs=1e-10)


@pytest.mark.parametrize("bad",[
    [],[branch("a",1.1,1)],[branch("a",-.1,0)],[branch("a",.5,1)],[branch("a",.9,0),branch("b",.2,1)],
    [branch("a",1,0,future=1)],[branch("a",1,True)],[branch("a",1,math.nan)],[branch("a",1,math.inf)],
    [branch("a",False,1)],[branch("a",[.7,.2],1)],[branch("a",.5,1),branch("a",.5,2)],
    [branch("a",1,1,terminal=1)], [{"p":1}], [branch("",1,2)]
])
def test_invalid_contract(bad):
    with pytest.raises(ValueError):
        expected_value(bad)


def test_no_spurious_thresholds():
    assert not compare_values([sure(1),sure(2)])["thresholds"]
    assert not compare_values([sure(2),[branch("a",.5,5),branch("b",.5,5)]])["thresholds"]
    assert not compare_values([sure(9),[branch("a",.5,3),branch("b",.5,7)]])["thresholds"]
    assert len(compare_values([sure(1),sure(2),sure(3)])["comparisons"])==2


# A task-neutral integration fixture. It never selects actions and is not used for scored runs.
FIXTURE = """def value_branches(self,c,move):
    rows = [dict(condition='x',p=.25,gain=3,cost=1,terminal=True,continuation=0),
            dict(condition='y',p=.75,gain=0,cost=1,terminal=False,continuation=5)]
    assert expected_value(rows)['expected']==3.5
    assert compare_values([rows,rows])['comparisons'][0]['delta_bounds']==[0,0]
    return dict(branches=rows,assumptions='arithmetic test only')"""


def test_extension_preserves_policy_and_tests():
    f=batch.selected("rhs")
    raw=json.dumps({"method":FIXTURE})
    new=action_comparison.extend(f,raw,method_name="value_branches")
    assert new["rules.py"].startswith(f["rules.py"]) and new["tests.py"]==f["tests.py"]
    with pytest.raises(FileError):
        action_comparison.extend(f,raw)
    with pytest.raises(RuntimeError):
        action_comparison.extend(new,raw,method_name="value_branches")


@pytest.mark.parametrize("game",["ct","rhs","hanabi"])
def test_docker_initial_stage_and_live_receipt(game):
    from socialrsi.experiments import social_tom_suite
    if not social_tom_suite._docker_image_id(native.plan.IMAGE):
        pytest.skip("Requires the isolated workspace image")
    base=batch.selected(game)
    def fake_generation(label,turn,msg):
        assert label=="valuation/"+game and turn==0
        assert json.loads(msg[1]["content"])["rules.py"]==base["rules.py"]
        return json.dumps(dict(method=FIXTURE))
    files=author.value_workspace(game,base,fake_generation)
    case=next(x for x in batch.conditions().values() if x["benchmark"]==game)
    with native.opening(case) as (env,state):
        obs=native.prompt.observation(env,state,case["evaluated_seat"],1)
    view=obs["state"]
    with Policy(game,files,after_move=native.AFTER_MOVE[game]) as policy:
        policy.selftest()
        before=policy.propose(view,obs)
        actions=[before["move"]]
        evidence=action_comparison.compare(policy,view,obs,actions,mode="branches")
        assert "valuation" not in evidence
        def ask(t,i,msg):
            assert t==1 and i<=1
            if i==0:
                assert "CompareActions" in msg[0]["content"]
                return json.dumps(dict(tool="CompareActions",actions=actions))
            receipt=json.loads(msg[1]["content"])["operations"][0]
            assert receipt.pop("valuation")["values"][0]["expected"]==3.5 and receipt==evidence
            return json.dumps(dict(move="run",auto=True))
        agent=controller.SocialExec(game,files,author.docs(game),ask,options=controller.Options(comparison="expected_value"))
        try:
            pending=agent.decide(obs,view,policy,[])
            move,info=pending.move,pending.info
            assert move==before["move"] and info["auto"] and info["requests"]==2
            assert info["version"]==info["version_before"] and info["program_p"]==before["p"]
            assert policy.propose(view,obs)==before
        finally:
            agent.close()


def test_one_time_scenario_can_change_ranking_without_changing_forecast():
    class P:
        has_evaluator=False
        after_move=True
        game="rhs"
        version="v0"
        def forecast(self,initial,obs,move):
            return .52
        def value_branches(self,initial,obs,move):
            return {"branches":sure(2),"assumptions":"initial"}
    p=P()
    actions=[dict(action=0),dict(action=1)]
    obs=dict(state={},history=[])
    a=action_comparison.compare(p,{},obs,actions,mode="expected_value")
    reports=[dict(branches=sure(2),assumptions="visible"),dict(
        branches=[branch("yes",.2,5),branch("other",.8,0)],assumptions="revised")]
    b=action_comparison.compare(p,{},obs,actions,mode="expected_value",scenarios=reports)
    assert b["actions"][1]["forecast"]==.52
    assert b["valuation"]["values"][1]["expected"]==1
    assert b["valuation"]["thresholds"][0]["p_at_tie"]==pytest.approx(.6)
    assert a==action_comparison.compare(p,{},obs,actions,mode="expected_value")
    with pytest.raises(FileError):
        action_comparison.compare(p,{},obs,actions,mode="expected_value",scenarios=reports[:1])
    with pytest.raises(FileError):
        action_comparison.compare(p,{},obs,actions,scenarios=reports)
    with pytest.raises(RuntimeError,match="nonpublic"):
        action_comparison.compare(p,{},obs,actions,mode="expected_value",
                                  scenarios=[reports[0],dict(reports[1],assumptions=[{"q_truth":0.2}])])
