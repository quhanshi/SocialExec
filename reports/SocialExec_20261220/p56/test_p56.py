"""Public P56 fixtures and accounting invariants. Does not require Docker or credentials."""
from copy import deepcopy
from collections import Counter
from decimal import Decimal

import pytest

from reports.SocialExec_20261220.p47.select import rows
from socialrsi.runtime.accounting import _empty
from socialrsi.workspace.reference import render
from reports.SocialExec_20261220.p56 import run, stats
from reports.SocialExec_20261220.p56.audit import utility_rows


def test_ct_tuple_detection_distinguishes_own_and_other_holdings():
    vec = [1,0,1,0,1]
    line = "mineU 800 P0U 850 P0 (1, 3, 0, 0, 1) mine (1, 0, 1, 0, 1)"
    assert utility_rows(line+"\n"+line,vec,800)==2
    assert utility_rows(line,[1,3,0,0,1],850)==0
    assert utility_rows("800 (1, 0, 1, 0, 1)",vec,800)==1
    assert utility_rows("800 (1, 0, 1, 0, 1)",vec,300)==0
    assert not utility_rows(line[:-2],vec,800)


def test_preflight_matches_selected_decisions():
    report = rows(run.HERE/"preflight.csv")
    prior = {(r["game"],r["slot"],r["turn"]):r for r in rows(run.base.HERE/"turns.csv")}
    selection = run.read(run.HERE/"selection.json")
    assert len(report)==6
    assert Counter(r["first_revision"] for r in report)=={"12":3,"13":3}
    assert Counter((r["game"],int(r["p55_inspections"])>0) for r in report)=={
        ("rhs",True):2, ("rhs",False):2, ("ct",True):1, ("ct",False):1}
    assert len({r["user_sha256"] for r in report})==5
    assert sum(int(r["estimated_extra_first"]) for r in report)==2166
    assert sum(int(r["estimated_extra_if_same_calls"]) for r in report)==7645
    assert sum(int(r["p55_inspections"]) for r in report)==5
    for r in report:
        spec = selection[r["game"]][int(r["pair"])-1]
        before = prior[r["game"],str(spec["p55_slot"]),str(spec["decision"])]
        assert before["opening_sha256"]==spec["opening"]==r["r12_sha256"]!=r["r13_sha256"]
        assert before["visible_sha256"]==spec["visible"]
        assert len(render(r["game"],domain=r["arm"]==run.SD))==int(r["guide_chars"])


@pytest.mark.parametrize("game",run.GAMES)
def test_admission_caps(game):
    limit = run.LIMITS[game]
    start = _empty()
    def stop(**delta):
        usage = dict(start,requests=1,cost_usd=0.0)
        usage.update(delta)
        return run.base.b32.stop(usage,start,limits=limit)
    assert not stop()
    assert stop(requests=6)=="request_limit_reached"
    assert stop(input_tokens=79500,output_tokens=500)=="token_budget_reached"
    assert stop(provider_reported_usd=0.04)=="provider_price_reached"
    assert stop(unknown_usage=1)=="missing_price_or_usage"
    assert stop(unpriced_requests=1)=="missing_price_or_usage"
    assert stop(requests=limit["max_requests"])=="request_limit_reached"


def example(pair,case="ToM2"):
    result = []
    for r in (13,12):
        row = dict.fromkeys(stats.SUMS,0)
        row.update(game="rhs",pair=pair,revision=r,arm="SocialExec",case=case,decision=13,first_revision=13,
                   p55_inspections=1,hit=1,score=1,status="complete",unknown_price=0,unknown_usage=0,
                   reported_usd="0.0017" if r==12 else "0.0016",tokens=123 if r==12 else 120)
        result.append(row)
    return result


def test_incomplete_pair_excluded_but_a_wrong_choice_still_counts():
    rows = example(1)+example(2,"WSLS")
    rows[2].update(status="partial",score=None,tokens=40)
    rows[0].update(hit=0,score=-1)
    paired = stats.paired(rows)
    assert paired[0]["delta_score"]==-2 and paired[0]["delta_tokens"]==-3
    assert Decimal(paired[0]["delta_reported_usd"])==Decimal("-0.0001")
    assert paired[1]["delta_score"] is None and paired[1]["delta_tokens"] is None
    summary = stats.summarize(rows)
    assert all(r["decisions"]==1 for r in summary)
    assert all(r["score"] is None for r in summary if r["scope"]=="all")
    assert [r["hits"] for r in summary if r["scope"]=="rhs"] == [1,0]
    missing = example(3)
    missing[0]["unknown_usage"]=1
    assert not stats.paired(missing)[0]["complete"]


def test_reject_duplicate_or_unmatched_pairs():
    bad = example(1)
    with pytest.raises(ValueError,match="invalid pair"):
        stats.paired(bad+[deepcopy(bad[0])])
    bad[0]["arm"] = "SocialExec + Domain"
    with pytest.raises(ValueError,match="invalid pair"):
        stats.paired(bad)


def test_leave_out_context_not_just_one_arm():
    rows = example(1)+example(2)+example(3,"WSLS")
    for r in rows[2:4]:
        r["arm"]="SocialExec + Domain"
    out = stats.sensitivity(stats.paired(rows))
    assert {r["omitted"]:r["pairs"] for r in out}=={"none":3,"rhs_ToM2_13":1,"rhs_WSLS_13":2}
