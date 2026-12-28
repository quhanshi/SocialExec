"""No credentials, archive files or guest required."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch
import sqlite3
import pytest

from reports.SocialExec_20261228.disagreement import meter, outcomes, sensitivity
from reports.SocialExec_20261228.shadow import runner
from reports.SocialExec_20261228.shadow.inputs import dump


def test_extra_review_may_only_hide_the_action_panel_and_reason():
    def wire(payload):
        return dict(messages=[dict(content="unchanged"),dict(content=dump(payload))],max_tokens=32768)
    visible = wire(dict(reasons=["disagreement"],action_comparison=dict(active=1,preview=0),view=[1,0]))
    plain = wire(dict(reasons=["additional_review"],view=[1,0]))
    outcomes.check_control(visible,plain)
    with pytest.raises(RuntimeError,match="unmatched evidence"):
        outcomes.check_control(visible,wire(dict(reasons=["additional_review"],view=[1])))
    different = deepcopy(plain)
    different["messages"][0]["content"] = "changed"
    with pytest.raises(RuntimeError,match="unmatched control"):
        outcomes.check_control(visible,different)


def test_per_opening_and_per_intervention_are_distinct_and_control_not_pooled():
    def sample(tag,key,x):
        return dict(group=tag,opening=key,active_score=0,one_change=x,switch_program=x,current_only=x,decision=x)
    rows = [sample("observed","x",2),sample("observed","x",4),sample("observed","y",-3),
            sample("replay","z",0),sample("review","x",-9)]
    summary = {(r["group"],r["outcome"]):r for r in outcomes.aggregate(rows)}
    observed = summary["observed","decision"]
    assert observed["delta"]==1 and observed["opening_delta"]==0
    assert observed["n"]==3 and observed["openings"]==2
    assert summary["all","decision"]["n"]==4 and summary["all","decision"]["delta"]==.75


def test_budget_includes_the_original_holds(tmp_path):
    old = tmp_path/"prior"
    old.mkdir()
    account = SimpleNamespace(api_key="fake")
    db = runner.ledger.open_db(old)
    runner.ledger.pin(db,"account",runner.ledger.binding(account))
    runner.ledger.pin(db,"closed",True)
    runner.ledger.pin(db,"provider_delta",dict(usd="4.50"))
    db.execute("INSERT INTO req(state,reserved) VALUES('ok',?)",(4690000000,))
    db.execute("INSERT INTO req(state,reserved) VALUES('unresolved_held',?)",(100000000,))
    new = sqlite3.connect(":memory:")
    new.execute("CREATE TABLE pin(k TEXT PRIMARY KEY,v TEXT)")
    try:
        with patch.object(runner,"SITE",old),patch.object(runner,"bind",return_value=account):
            assert meter.Followup.bind_account(new)==account
            db.execute("UPDATE req SET reserved=reserved+1 WHERE state='ok'")
            with pytest.raises(RuntimeError,match="combined budget"):
                meter.Followup.bind_account(new)
    finally:
        db.close()
        new.close()


def test_expected_reward_respects_opposite_goals_and_does_not_infer_from_one_draw():
    assert sensitivity.value(1,.75,"seeker")==.5
    assert sensitivity.value(1,.75,"hider")==-.5
    assert sensitivity.value(0,.75,"hider")==.5
    assert sensitivity.value(0,.5,"seeker")==sensitivity.value(1,.5,"seeker")==0


def test_repeated_draws_do_not_inflate_the_number_of_decisions():
    def sample(group,key,selected,control,n,delta):
        return dict(group=group,opening=key,selected=selected,control_selected=control,draws=n,
                    original_delta=6,expected_immediate=-1,sampled_final=delta,mc_se=.2,
                    matching_current=1,matching_final=delta)
    rows = [sample("observed","a",1,0,512,-2),sample("observed","a",0,0,128,-9),
            sample("observed","b",0,1,512,2),sample("replay","c",1,None,512,-1)]
    r = {(d["group"],d["contrast"]):d for d in sensitivity.report(rows)}
    assert r["all","selected"]["n"]==4 and r["all","selected"]["openings"]==3
    assert r["all","selected"]["sampled_final"]==-.75
    assert r["all","selected"]["opening_delta"]==-2/3
    assert r["observed","vs_extra_review"]["sampled_final"]==-4/3
    assert r["observed","vs_extra_review"]["changes"]==2
