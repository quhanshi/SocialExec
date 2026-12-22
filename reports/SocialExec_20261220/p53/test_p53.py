"""P53 offline checks. No gateway, credentials, native game execution or Docker."""
from decimal import Decimal
import json
from types import SimpleNamespace

import pytest

from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p52 import run as fixed
from reports.SocialExec_20261220.p53 import continuation
from reports.SocialExec_20261220.p53.run import FIRST, HERE, LIMITS, ORDER, caps, read
from reports.SocialExec_20261220.p53.stats import paired, sensitivity
from socialrsi.runtime.accounting import _empty


def data(name):
    return rows(HERE/(name+".csv"))


def test_order_is_adjacent_counterbalanced_and_fresh():
    assert FIRST>=len(fixed.ORDER)
    assert len(ORDER)==10
    assert all(set(ORDER[i:i+2])=={"near","expanded"} for i in range(0,10,2))
    assert ORDER[::2]==("near","expanded","near","expanded","near")
    assert LIMITS["per_decision"]==fixed.RECHECK_LIMITS["per_decision"]


def test_admission_enforces_per_decision_and_joint_caps():
    totals=dict(_empty(),requests=11,provider_reported_usd=0.10,cost_usd=0.10)
    guard=SimpleNamespace(admission=lambda:None,snapshot=lambda:totals.copy())
    original=guard.admission
    with caps(guard):
        assert guard.admission() is None
        totals.update(requests=12,provider_reported_usd=0.14)
        assert guard.admission()=="provider_price_reached"
        totals.update(provider_reported_usd=0.13,input_tokens=80000)
        assert guard.admission()=="token_budget_reached"
        totals.update(input_tokens=0,requests=17)
        assert guard.admission()=="request_limit_reached"
    assert guard.admission is original
    totals.update(requests=59,provider_reported_usd=0.299)
    with caps(guard):
        totals.update(provider_reported_usd=0.30)
        assert guard.admission()=="provider_price_reached"
        totals.update(unknown_usage=1)
        assert guard.admission()=="missing_price_or_usage"
    guard.admission=lambda:"prior_stop"
    with caps(guard):
        assert guard.admission()=="prior_stop"


def test_delta_is_always_expanded_minus_near_and_missing_pairs_are_excluded():
    def entry(i,v):
        return dict(pair=1+i//2,mode=ORDER[i],slot=i+1,score=v,offer="holding" if v is not None else None,
                    status="complete" if v is not None else "partial",tokens=100,reported_usd="0.01")
    trials=[entry(i,v) for i,v in enumerate([-5,595,-5,45,-5,None])]
    pairs=paired(trials)
    assert [r["delta"] for r in pairs]==[600,-50,None]
    full,drop_one,drop_two=sensitivity(pairs)
    assert full["n"]==2 and full["mean_delta"]==275
    assert drop_one["mean_delta"]==-50 and drop_two["mean_delta"]==600
    with pytest.raises(ValueError,match="replacement"):
        paired([*trials,trials[0]])


def test_exact_initial_messages_and_version():
    inputs=read(HERE/"inputs.json")
    assert inputs==read(fixed.HERE/"technical/inputs.json")
    assert inputs["near"]["tools"]==inputs["expanded"]["tools"]
    assert inputs["near"]["system"]==inputs["expanded"]["system"]
    assert inputs["expanded"]["user"].startswith(inputs["near"]["user"]+"\n")
    assert not any(k in json.dumps(inputs) for k in ("ToM0","env_seed","opponent_goal","terminal_score"))
    assert [r["revision"] for r in data("ledger")]==["11","11"]


def test_native_results_are_individually_checkable_and_match_pairs():
    truth={r["offer"]:int(r["score"]) for r in rows(fixed.old.HERE/"b32_options.csv") if r["decision"]=="2"}
    assert len(truth)==72 and max(truth.values())==595
    records=data("decisions")
    assert tuple(r["mode"] for r in records)==ORDER[:6]+continuation.ORDER and len(data("pairs"))==6
    for record in records:
        assert record["preview_rows"]==("6" if record["mode"]=="expanded" else "3")
        if record["status"]=="complete":
            assert int(record["score"])==truth[record["offer"]]
            assert record["regular_preview_rows"]=="3" and int(record["tools"])<=4
            assert (record["chosen_best"]=="1")== (record["score"]=="595")
        else:
            assert record["score"]==""
    for result in data("pairs"):
        if result["complete"]=="1":
            assert int(result["delta"])==int(result["expanded"])-int(result["near"])
        else:
            assert not result["delta"]
    assert len(data("sensitivity"))==1+sum(int(r["complete"]) for r in data("pairs"))


def test_request_log_has_no_whole_task_retries_and_balances_token_subsets():
    dispatch=data("dispatch")
    assert len(dispatch)<=LIMITS["max_requests"]
    for r in data("decisions"):
        group=[e for e in dispatch if e["slot"]==r["slot"]]
        assert len(group)==int(r["requests"])<=6
        assert all(e["mode"]==r["mode"] and e["attempt"]=="1" and e["over_slot_requests"]=="0" for e in group)
        assert sum(int(e["tokens"]) for e in group)==int(r["tokens"])
        assert int(r["input_tokens"])==int(r["uncached_input_tokens"])+int(r["cached_input_tokens"])
        assert int(r["output_tokens"])>=int(r["reasoning_tokens"])
        total=sum((Decimal(e["reported_usd"] or "0") for e in group),Decimal(0))
        assert total==Decimal(r["reported_usd"])
    for summary in data("summary"):
        group=[r for r in data("decisions") if r["mode"]==summary["mode"] and r["included"]=="1"]
        assert len(group)==5 and int(summary["tokens"])==sum(int(r["tokens"]) for r in group)
        assert int(summary["terminal"])==sum(r["status"]=="complete" for r in group)
        assert sum(Decimal(r["reported_usd"]) for r in group).quantize(Decimal("1e-9"))==Decimal(summary["reported_usd"])


def test_interrupted_pair_stays_in_costs_and_out_of_the_paired_estimate():
    left,right=data("decisions")[4:6]
    assert left["status"]=="complete" and right["status"]=="partial"
    assert left["included"]==right["included"]=="0" and right["score"]==""
    assert right["unknown_price"]==right["unknown_usage"]=="1"
    assert not data("pairs")[2]["delta"] and not data("pairs")[2]["usd_change"]
    assert sum(int(r["requests"]) for r in data("all_attempts"))==len(data("dispatch"))
    assert data("sensitivity")[0]["n"]=="5"
    assert all(r["excluded_pair"]!="3" for r in data("sensitivity"))
    assert all(r["n"]=="4" for r in data("sensitivity")[1:])


def test_candidate_counts_keep_previews_separate_from_tables_and_actions():
    opts=data("candidates")
    selected=[r for r in data("decisions") if r["included"]=="1"]
    assert sum(int(r["near_shown"]) for r in opts)==3
    assert sum(int(r["expanded_shown"]) for r in opts)==6
    for mode,available in (("near",1),("expanded",3)):
        shown=[r for r in opts if r[mode+"_shown"]=="1"]
        assert sum(int(r["native_score"])>0 for r in shown)==available
        pool=[r for r in selected if r["mode"]==mode]
        assert sum(int(r[mode+"_submitted"]) for r in opts)==len(pool)==5
        for r in opts:
            assert int(r[mode+"_submitted"])==sum(s["offer"]==r["offer"] for s in pool)
            assert int(r[mode+"_compared"])<=sum(int(s["valid_tables"])>0 for s in pool)


def test_costs_and_means_exclude_only_the_incomplete_pair():
    pairs=[r for r in data("pairs") if r["complete"]=="1"]
    differences=[int(r["expanded"])-int(r["near"]) for r in pairs]
    full=data("sensitivity")[0]
    assert len(differences)==5 and sum(differences)/5==float(full["mean_delta"])
    assert sorted(differences)[2]==int(full["median_delta"])
    for diagnostic in data("sensitivity")[1:]:
        kept=[int(r["delta"]) for r in pairs if r["pair"]!=diagnostic["excluded_pair"]]
        assert sum(kept)/4==float(diagnostic["mean_delta"])
    for diagnostic in data("sensitivity"):
        kept=[r for r in data("decisions") if r["included"]=="1" and r["pair"]!=diagnostic["excluded_pair"]]
        for unit,field in (("tokens","tokens"),("usd","reported_usd")):
            a,b=(sum(Decimal(r[field]) for r in kept if r["mode"]==mode) for mode in ("near","expanded"))
            assert a==Decimal(diagnostic["near_"+unit]) and b==Decimal(diagnostic["expanded_"+unit])
            assert round(100*(b-a)/a,3)==Decimal(diagnostic[unit+"_change_pct"])
    for entry in data("ledger"):
        events=[r for r in data("dispatch") if r["batch"]==entry["batch"]]
        assert int(entry["tokens"])==sum(int(r["tokens"]) for r in events)
        assert int(entry["unknown_price"])==sum(not r["reported_usd"] for r in events)
        assert sum(Decimal(r["reported_usd"] or "0") for r in events).quantize(Decimal("1e-9"))==Decimal(entry["reported_usd"])


def test_opening_and_clipped_stdout_are_separate_routes_to_a_candidate():
    best,=[r for r in data("candidates") if r["native_score"]=="595"]
    openings=read(HERE/"inputs.json")
    for mode in ("near","expanded"):
        assert (best["offer"]+" +595" in openings[mode]["user"])==(mode=="expanded")
        group=[r for r in data("decisions") if r["included"]=="1" and r["mode"]==mode]
        events=[e for e in data("activity") if e["slot"] in {r["slot"] for r in group}]
        assert len(events)==sum(int(r["tools"]) for r in group)
        assert all(int(e["best_row_retained"])<=int(e["best_row_in_stdout"]) for e in events)
        raw=[e for e in events if e["best_row_in_stdout"]=="1"]
        assert len(raw)==(5 if mode=="near" else 2)
        assert len({e["slot"] for e in raw})==(4 if mode=="near" else 2)
        assert all(e["clipped"]=="1" and e["best_row_retained"]=="0" for e in raw)
        for r in group:
            assert int(r["printed_best"])==any(e["slot"]==r["slot"] for e in raw)
            assert r["retained_best"]=="0"
            if r["chosen_best"]=="1":
                assert r["printed_best"]=="1" and r["valid_tables"]=="0" and mode=="expanded"
