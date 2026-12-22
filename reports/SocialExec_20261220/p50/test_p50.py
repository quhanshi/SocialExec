"""Regressions against the exported tables. No gateway, engine, or guest."""
from decimal import Decimal
import json

from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p50.run import HERE, A, V, NEW, ORDER, read


def data(name):
    return rows(HERE/(name+".csv"))


def test_frozen_native_input_and_intended_suffix_only():
    actual=read(HERE/"inputs.json")
    known=read(HERE.parent/"p48/inputs.json")
    for arm in (A,V):
        assert actual[arm]==dict(user=known["shared_user"],system=known["systems"][arm],tools=known["tools"][arm])
    assert actual[NEW]["user"].startswith(actual[A]["user"]+"\n\nPrivate CT calculation")
    assert "w.offers" in actual[NEW]["system"] and actual[NEW]["tools"]==actual[V]["tools"]
    assert len({r["native_user_sha256"] for r in data("ledgers")})==1
    assert not any(key in json.dumps(actual) for key in ("opponent_goal","ToM0","terminal_score","env_seed"))


def test_no_imputation_or_sample_replacement():
    decisions=data("decisions")
    assert tuple(r["arm"] for r in decisions)==ORDER
    assert [r["score"] for r in decisions]==["-4","-4","-4","46","","46"]
    incomplete,=[r for r in decisions if r["status"]!="complete"]
    assert incomplete["arm"]==V and not incomplete["offer"] and incomplete["requests"]=="1"
    assert Decimal(incomplete["reported_usd"])>0
    assert [r["delta"] for r in data("pairs")]==["0","0","0",""]
    assert [r["terminal"] for r in data("summary")]==["2","1","2"]


def test_billing_includes_partial_and_cache_is_a_subset():
    decisions=data("decisions")
    for record,log in zip(decisions,data("ledgers"),strict=True):
        attempts=[q for q in data("dispatch") if q["folder"]==log["folder"]]
        assert 1<=len(attempts)==int(record["requests"])<=6
        assert int(record["tokens"])==sum(int(q["tokens"]) for q in attempts)
        assert sum(Decimal(q["reported_usd"]) for q in attempts).quantize(Decimal("1e-9"))==Decimal(record["reported_usd"])
        assert int(record["input_tokens"])==int(record["cached_input_tokens"])+int(record["uncached_input_tokens"])
        assert int(record["reasoning_tokens"])<=int(record["output_tokens"])
    assert len(data("dispatch"))==18
    assert sum(int(r["tokens"]) for r in decisions)==156761
    assert sum(Decimal(r["reported_usd"]) for r in data("summary"))==Decimal("0.093978233")


def test_program_changes_retain_choice_outside_top_and_rejected_attempts():
    activity=data("activity")
    for slot in ("2","3"):
        calls=[e for e in activity if e["slot"]==slot]
        assert len(calls)==4 and calls[0]["error"]=="Unexpected reply type"
        assert sum(int(e["reads_source"]) for e in calls)==3
        assert all(e["table"]=="0" for e in calls)
    receipts=read(HERE/"receipts.json")
    assert len(receipts)==len({r["version"] for r in receipts})==2
    assert [r["committed"] for r in receipts]==[None,3]
    row=data("decisions")[3]
    assert (row["versions"],row["offer_code_mentions"],row["matched"],row["chose_table_top"])==("2","2","1","0")
    assert row["corrections"]=="1" and row["score"]=="46"


def test_offline_checks_count_receipts_separately_from_decisions():
    checks=data("offline")
    assert len(checks)==13 and sum(int(r["allocations"]) for r in checks)==1052
    assert all(int(r["proposals"])+2==int(r["allocations"]) for r in checks)
    reports=data("reprice")
    assert len(reports)==5 and len({(r["study"],r["sample"]) for r in reports})==4
    assert sum(int(r["auto"]) for r in reports)==1
    assert all(int(r["corrected"])>0 and r["top_changed"]=="0" and r["actual_if_played"]=="-4" for r in reports)
