"""Offline assertions for prompt identity, whole-task retries and paired accounting."""
from copy import deepcopy
from decimal import Decimal
import pytest

from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p52.run import HERE, RECHECK_LIMITS, inject, read, stop
from socialrsi.agents.tool_loop import _text_closing_history
from socialrsi.runtime.accounting import _empty


def data(name):
    return rows(HERE/(name+".csv"))


def test_initial_prompts_only_differ_by_the_frozen_visible_complement():
    first=read(HERE/"inputs.json")
    assert first==read(HERE/"technical/inputs.json")
    original=first["near"]
    expanded=first["expanded"]
    assert original["system"]==expanded["system"] and original["tools"]==expanded["tools"]
    suffix=expanded["user"].removeprefix(original["user"])
    assert len(suffix)==159 and "[1,0,1,0,1] +595" in suffix
    assert all(key not in suffix for key in ("ToM0","terminal_score","True","opponent_goal","ct_b32"))


def test_expansion_precedes_forced_tool_history_once_and_does_not_mutate():
    first=read(HERE/"inputs.json")
    original=first["near"]["user"]
    extra=first["expanded"]["user"].removeprefix(original)
    events=[dict(name="bash",args={"command":"echo "+str(i)},output=str(i)) for i in range(4)]
    fresh=[dict(role="user",content=original)]
    after=_text_closing_history(fresh,events,"submit")
    for history in (fresh,after,[*fresh,dict(role="assistant",content="tool"),dict(role="tool",content="7")]):
        before=deepcopy(history)
        assert inject(history,original,"")==before
        sent=inject(history,original,extra)
        assert sent[0]["content"].startswith(first["expanded"]["user"])
        assert sent[0]["content"].count(extra)==1
        assert sent[0]["content"].replace(extra,"")==before[0]["content"]
        assert history==before and sent[1:]==history[1:]
        with pytest.raises(ValueError):
            inject(sent,original,extra)
    with pytest.raises(ValueError,match="changed opening"):
        inject([dict(role="user",content="changed")],original,extra)


def test_stop_guards_both_decision_and_batch_without_float_boundary_errors():
    before=_empty()
    usage=dict(before,requests=1,provider_reported_usd=0.04,cost_usd=0.04)
    assert stop(usage,before)=="provider_price_reached"
    next_usage=dict(usage,requests=2,provider_reported_usd=0.06,cost_usd=0.06)
    assert stop(next_usage,usage) is None
    assert stop(next_usage,usage,limits=RECHECK_LIMITS)=="provider_price_reached"
    assert stop(dict(usage,requests=6,provider_reported_usd=0),before)=="request_limit_reached"
    assert stop(dict(usage,unknown_usage=1),before)=="missing_price_or_usage"
    assert stop(dict(usage,input_tokens=79000,output_tokens=1000),before)=="token_budget_reached"


def test_retries_are_paid_but_never_complete_a_missing_pair():
    original=data("decisions")
    assert [r["status"] for r in original]==["complete","error","error","complete"]
    assert [r["score"] for r in original]==["-5","","","-5"]
    assert all(not r["tools"] and not r["deal"] and not r["offer"] for r in original[1:3])
    assert all(r["complete"]=="0" and not r["delta"] for r in data("pairs"))
    retry,=data("excluded_retry")
    assert (retry["attempt"],retry["slot"],retry["score"])==("2","2","-5")
    requests=data("dispatch")
    assert len(requests)==17 and sum(int(r["over_slot_requests"]) for r in requests)==1
    assert sum(int(r["tokens"]) for r in [*original,retry])==sum(int(r["tokens"]) for r in requests)==65822
    assert sum(Decimal(r["reported_usd"]) for r in requests).quantize(Decimal("1e-9"))==Decimal("0.032428740")
    assert sum(int(r["requests"]) for r in original)==14 and retry["requests"]=="3"


def test_technical_pair_is_separate_and_did_not_select_an_added_offer():
    first,second=data("technical/decisions")
    assert (first["score"],second["score"])==("-5","45") and first["rows"]=="3" and second["rows"]=="6"
    assert second["workspace_rows"]=="3" and second["chosen_extra"]==second["chosen_best"]=="0"
    assert [r["delta"] for r in data("technical/pairs")]==["50"]
    assert [r["tools"] for r in (first,second)]==["0","3"]
    assert read(HERE/"technical/receipts.json")==[]
    attempts=data("technical/dispatch")
    assert len(attempts)==5 and all(r["attempt"]=="1" and r["over_slot_requests"]=="0" for r in attempts)
    assert sum(int(r["tokens"]) for r in attempts)==38035
    assert sum(Decimal(r["reported_usd"]) for r in attempts).quantize(Decimal("1e-9"))==Decimal("0.015766054")


def test_comparison_diagnostics_preserve_valid_numeric_rows():
    table=data("diagnostics")
    assert len(table)==len({r["failed_sha256"] for r in table})==5
    assert all(r["invalid_installed"]=="0" and len(r["new"])<=150 for r in table)
    assert sum("python -" in r["new"] for r in table)==2
    assert sum(r["same_repaired_table"]=="1" and "def outcomes(action)" in r["new"] for r in table)==3


def test_sensitivity_counts_versions_not_independent_observations():
    tables=data("sensitivity")
    assert len(tables)==7 and len({(r["study"],r["slot"],r["decision"]) for r in tables})==6
    changed,=[r for r in tables if r["top_changed"]=="1"]
    assert (changed["study"],changed["slot"],changed["model_top_score"],changed["fallback_top_score"])==("p51","2","-3","597")
    subset=[r for r in tables if r["item"]=="ct_b32" and r["decision"]=="2"]
    assert len(subset)==3 and all(r["model_top_score"]==r["fallback_top_score"]=="-5" for r in subset)
    costs=data("billing")
    assert sum(int(r["tokens"]) for r in costs)==384913
    assert sum(int(r["requests"]) for r in costs)==57
    assert sum(Decimal(r["reported_usd"]) for r in costs)==Decimal("0.213179331")


def test_conditional_break_even_boundaries_handle_no_switch_and_no_counter_mass():
    from reports.SocialExec_20261220.p52.assumptions import switchpoint
    high=dict(expected=50,action=dict(action="propose"),responses=[("accept",.5,100),("withdraw",.5,0)])
    assert float(switchpoint(dict(rows=[high,dict(expected=25)]))["threshold"])==.25
    assert switchpoint(dict(rows=[high,dict(expected=-1)]))["regime"]=="always_at_least_tied"
    sure=dict(high,expected=100,responses=[("accept",1,100)])
    assert switchpoint(dict(rows=[sure,dict(expected=30)]))["threshold"] is None
    low=dict(high,responses=[("accept",.5,0),("withdraw",.5,100)])
    assert switchpoint(dict(rows=[low,dict(expected=10)]))["regime"]=="below"
    group=[r for r in data("thresholds") if r["item"]=="ct_b32" and r["decision"]=="2"]
    assert len(group)==3 and all(r["regime"]=="above" and .02<float(r["threshold"])<.04 for r in group)
