"""Offline regressions using published data and synthetic budget events."""
import json
from math import isclose
from types import SimpleNamespace
import pytest

from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p49.audit import price_log
from reports.SocialExec_20261220.p49.nearby import nearby
from reports.SocialExec_20261220.p49.run import HERE, A, V, price_cap, stop
from socialrsi.runtime.accounting import _empty


def data(name):
    return rows(HERE/(name+".csv"))


def request(usd=0.01, tokens=900):
    return dict(ok=True, status_code=200, cost_origin="provider_reported", cost_usd=usd, latency_s=1,
                usage=dict(input_tokens=tokens-100, output_tokens=100, cached_input_tokens=0, reasoning_tokens=70))


def test_budget_guard_and_prior_admission_are_both_enforced():
    usage = _empty()
    gate = SimpleNamespace(admission=lambda:None, snapshot=lambda:usage)
    original = gate.admission
    with price_cap(gate):
        assert gate.admission() is None
        usage.update(requests=1, cost_usd=0.04, provider_reported_usd=0.04)
        assert gate.admission()=="provider_price_reached"
        usage.update(requests=20)
        assert gate.admission()=="request_limit_reached"
    assert gate.admission is original
    gate.admission = lambda:"token_budget_reached"
    with price_cap(gate):
        assert gate.admission()=="token_budget_reached"


def test_count_dispatches_after_threshold_and_refuse_next_request():
    usage, after = price_log([request(tokens=80000), request(usd=0.03)])
    assert after==1 and stop(usage)=="provider_price_reached"
    for burst in ([request(usd=0.04)], [request(tokens=160000)], [request(usd=0)]*20):
        with pytest.raises(ValueError,match="dispatched past"):
            price_log([*burst,request()])


def test_unknown_cost_and_unknown_usage_stop_scheduling():
    for q in (dict(request(),usage={}), dict(request(),cost_origin="unknown",cost_usd=None),
              dict(request(),cost_origin="rejected_no_reported_charge",cost_usd=None),
              dict(request(),cost_origin="configured_estimate")):
        usage,_ = price_log([q])
        assert stop(usage)=="missing_price_or_usage"
        with pytest.raises(ValueError,match="dispatched past"):
            price_log([q,request()])


def test_each_ledger_budget_starts_from_zero():
    events = data("dispatch")
    assert len(events)==27
    for ledger,result in zip(data("ledgers"),data("episodes"),strict=True):
        block = [r for r in events if r["folder"]==ledger["folder"]]
        assert len(block)==int(result["requests"])
        total,price = 0,0.0
        for i,row in enumerate(block,1):
            assert int(row["request"])==i<=20
            assert total==int(row["tokens_before"])<80000 and row["blocked_under_80k"]=="0"
            assert price==float(row["usd_before"])<0.04
            total+=int(row["input_tokens"])+int(row["output_tokens"])
            price+=float(row["reported_usd"])
            assert total==int(row["tokens_after"]) and price==float(row["usd_after"])
        assert total==int(result["tokens"])<80000
        assert isclose(price,float(result["reported_usd"]),abs_tol=1e-9)
    assert [r["arm"] for r in data("episodes")]==[A,V,V,A]
    assert [r["delta"] for r in data("pairs")]==["0","0"]


def test_batch_billing_keeps_missing_attempts_separate():
    per_run=data("cost_per_run")
    assert len(per_run)==16
    assert sum(int(r["requests"]) for r in per_run)==77
    assert sum(int(r["tokens"]) for r in per_run)==579341
    assert sum(int(r["unknown_price"]) for r in per_run)==sum(int(r["unknown_usage"]) for r in per_run)==1
    assert {r["study"] for r in per_run if not r["score"]}=={"p47"}
    assert len([r for r in per_run if r["complete"]=="0" and r["score"]==""])==2
    for r in data("cost_by_condition"):
        group=[o for o in per_run if all(r[k]==o[k] for k in ("study","item","arm"))]
        assert len(group)==int(r["attempted"])==2
        for key in ("requests","tokens","complete","unknown_price","unknown_usage"):
            assert sum(int(o[key]) for o in group)==int(r[key])
        assert isclose(sum(float(o["reported_usd"]) for o in group),float(r["reported_usd"]),abs_tol=6e-9)


def test_reuse_does_not_imply_changed_assumptions():
    receipts=json.loads((HERE/"receipts.json").read_bytes())
    assert len(receipts)==4
    scheduled,=[r for r in receipts if r["auto"]]
    assert scheduled["cursor"]==2 and scheduled["prior_counters"]==1
    assert scheduled["unchanged_reported"]==scheduled["rows"]==6
    assert scheduled["rows_same_as_first"]==scheduled["code_same_as_first"]==1
    again,=[r for r in receipts if r["slot"]==scheduled["slot"] and r["decision"]==2 and r["committed"]]
    assert again["version"]==scheduled["version"] and again["rows_same_as_first"]==1
    moves=[r for r in data("choices") if r["decision"]=="2"]
    assert [r["reply"] for r in moves]==["accept","withdraw","withdraw","withdraw"]
    assert all(r["score"]=="-4" for r in moves)
    assert all(r["chose_model_top"]=="1" and r["lost_outside_candidates"]=="49"
               and r["lost_within_candidates"]=="1" for r in data("coverage"))
    assert [r["realized_max"] for r in data("sensitivity") if r["ranking"]=="fixed_probability_score"]==["-4","-4"]


def test_nearby_uses_only_visible_inputs_and_excludes_withdrawal():
    view=dict(can_accept=True, incoming_offer_for_me=[1]*5, own_initial_chips=[2,1,1,1,1],
              color_names=list("ABCDE"), total_chip_pool=[2]*5, board=[[0,1],[2,3]], own_goal=[1,1],
              rules=dict(start=[0,0], action_cost=1, unused_chip_points=50, net_step_points=100, goal_bonus=500),
              actions_elapsed=2, max_actions=100, own_initial_utility=300)
    options=nearby(view)
    assert len({tuple(o["offer"]) for o in options})==len(options)==9
    assert all(o["offer"]!=view["own_initial_chips"] and o["net_if_accepted"]==o["own_gain"]-4 for o in options)
    assert nearby(dict(view,actions_elapsed=99))==nearby(dict(view,can_accept=False))==[]
    with pytest.raises(ValueError,match="chip vector"):
        nearby(dict(view,incoming_offer_for_me=[3]*5))


def test_visible_candidates_do_not_encode_the_opponent_reply():
    visible=json.loads((HERE/"nearby_visible.json").read_bytes())
    assert len(visible)==7
    assert all(set(r)=={"offer","change","color","own_gain","net_if_accepted"} for r in visible)
    positive=[r for r in visible if r["net_if_accepted"]>0]
    assert len(positive)==2 and {r["color"] for r in positive}=={"White","Black"}
    assert {r["net_if_accepted"] for r in positive}=={46}
    assert {r["score"] for r in data("nearby_outcomes") if int(r["net_if_accepted"])>0}=={"46","-4"}


def test_receiver_coverage_counts_open_branches_separately():
    options=data("receiver_options")
    assert len(options)==len({(r["item"],r["other"],r["offer"]) for r in options})==944
    assert all((r["terminal"]=="0")== (r["score"]=="") for r in options)
    assert sum(not r["score"] for r in options)==364
    assert len(data("receiver_coverage"))==12
    proposals=[r for r in options if r["action"]=="propose"]
    assert len(proposals)==920
    for r in proposals:
        dist=sum(abs(x-y) for x,y in zip(json.loads(r["offer"]),json.loads(r["incoming"]),strict=True))
        assert dist==int(r["distance"]) and (dist==1)==(r["one_chip"]=="1")
    curve=data("distance")
    for row in curve:
        block=[r for r in proposals if int(r["distance"])<=int(row["max_chip_changes"]) and int(r["net_if_accepted"])>0]
        hits=[r for r in block if r["score"] and int(r["score"])>0]
        assert len(block)==int(row["positive_if_accepted"])==sum(int(row[k]) for k in ("actual_accept","actual_withdraw","still_open"))
        assert len(hits)==int(row["actual_accept"])
        assert len({(r["item"],r["other"]) for r in hits})==int(row["conditions_covered"])
    assert (curve[0]["conditions_covered"],curve[-1]["conditions_covered"])==("6","7")
