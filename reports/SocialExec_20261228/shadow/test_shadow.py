"""Data-independent checks for the forked judgement and accounting logic."""
import json
from copy import deepcopy
import pytest
from reports.SocialExec_20261228.shadow import fixed, score
from reports.SocialExec_20261228.shadow.inputs import dump, sha


def sample():
    pair, cache = [], ({},{})
    for switch in (False,True):
        path = dict(pair="K",matching_round=15,noise=.1,role="hider",switch=switch,
                    focal=[0]*50,other=[0]*14+[int(switch)]*36,q=[.1]*14+[.9 if switch else .1]*36)
        pair.append(path)
        for k in range(33):
            public = fixed.rhs.visible(path,k,{},False).facts["public"]
            key = sha(dump(["hider",public]))
            cache[0][key],cache[1][key] = .25,.75
    return pair,cache


def run_fake(arm):
    pair,cache = sample()
    log = {}
    def ask(label,k,msg):
        side = label.split("/")[2]
        data = json.loads(msg[1]["content"])
        log[side,k] = data
        assert len(data["public"])==k and len(data["program_p1"])==k+1
        assert not set(data)&{"branch","matching_round","pair","noise","switch","q","other"}
        assert all(x["k"]<k for x in data["forecasts"])
        obj = dict(p1=.25,basis="observed",changed=side=="switch" and k==18)
        if k==14:
            obj["shadow"] = True
        elif side=="stable" and k==16:
            obj["shadow"] = False
        return dump(obj)
    return pair,log,fixed.one(pair,arm,"K",cache,ask)


def test_shadow_is_prospective_and_forks_cannot_affect_each_other():
    pair,log,result = run_fake("shadow")
    assert len(log)==len(result["calls"])==fixed.rhs.request_count(pair[0])
    assert "shadow_comparison" not in log["common",14]
    stable = log["stable",16]["shadow_comparison"]
    changed = log["switch",16]["shadow_comparison"]
    assert stable==dict(first_forecast_round=15,eligible=2,total=2,current_brier=.0625,
                        other_brier=.5625,other_next_p1=.75)
    assert changed==dict(stable,current_brier=.5625,other_brier=.0625)
    assert not log["stable",18]["shadow_active"]
    assert log["switch",18]["shadow_comparison"]["eligible"]==4
    row = score.path_scores(pair,"shadow","K",result["data"])
    assert row["starts"]==row["stops"]==row["stable_shown"]==1
    assert row["switch_shown"]==4 and row["switch_first"]==4 and row["only_switch"]==1
    assert row["switch_mse"]==pytest.approx(.65**2)
    assert row["stable_mse"]==pytest.approx(.15**2)


def test_contrast_does_not_expose_passive_forecasts():
    pair,log,result = run_fake("contrast")
    assert all("shadow_active" not in m and "shadow_comparison" not in m for m in log.values())
    assert all(set(r["response"])=={"basis","p1","changed"} for r in result["data"])
    bad = deepcopy(result["data"])
    bad[0]["q"] = 0
    with pytest.raises((ValueError,RuntimeError,AssertionError)):
        score.path_scores(pair,"contrast","K",bad)


def test_no_future_evidence_and_no_observation_at_activation():
    pair,memo = sample()
    def public(path):
        return fixed.rhs.visible(path,16,{},True)
    clone = deepcopy(pair[0])
    clone["other"][16:] = [1]*34
    clone["focal"][16:] = [1]*34
    clone["q"] = [.5]*50
    assert fixed.visible(public(pair[0]),"shadow",14,memo)==fixed.visible(public(clone),"shadow",14,memo)
    with pytest.raises((ValueError,RuntimeError,AssertionError)):
        fixed.visible(public(pair[0]),"shadow",16,memo)


def test_settle_only_after_matching_counters_and_keep_unknown(tmp_path):
    from contextlib import closing
    from reports.SocialExec_20261228.shadow import runner
    with closing(runner.ledger.open_db(tmp_path)) as db:
        db.execute("""INSERT INTO req(scenario,turn,trial,sig,body,state,reserved,model,usd,ni,no)
            VALUES('shadow/K',16,3,'same','identical','ok',12500000,?,'0.01',1400,3000)""",
            (runner.gateway.ALIASES[1],))
        db.execute("""INSERT INTO req(scenario,turn,trial,sig,body,state,reserved)
            VALUES('shadow/K',16,3,'same','identical','unresolved_held',?)""",(runner.gateway.RESERVE,))
        counters = dict(requests="2",ni="2800",no="5440",usd=".018")
        for invalid in (dict(ni="4000"),dict(usd=".15"),dict(requests="3"),dict(no="36000")):
            with pytest.raises(RuntimeError,match="provider"):
                runner.settle(db,{**counters,**invalid})
            assert runner.budget.status(db)["protected"]==.1125
        runner.settle(db,counters)
        runner.settle(db,counters)
        assert dict(db.execute("SELECT state,reserved FROM req"))==dict(ok=10_000_000,unresolved_held=100_000_000)
