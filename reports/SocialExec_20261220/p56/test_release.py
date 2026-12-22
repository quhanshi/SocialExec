"""Consistency of the released tables. No model, guest code, or local traces needed."""
from collections import Counter
from decimal import Decimal

from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p56.run import HERE


def table(name):
    return rows(HERE / (name+".csv"))


def total(items, field):
    return sum(Decimal(row[field]) for row in items)


def test_only_new_samples_and_no_dropped_requests():
    trials = table("trials")
    assert len(trials)==12 and len({(r["game"],r["slot"]) for r in trials})==12
    assert Counter((r["game"],r["revision"]) for r in trials)=={
        ("ct","12"):2, ("ct","13"):2, ("rhs","12"):4, ("rhs","13"):4}
    for game in ("ct","rhs"):
        frozen, = [r for r in table("ledger") if r["game"]==game]
        p, = {r["preview_manifest_sha256"] for r in table("preflight") if r["game"]==game}
        assert p==frozen["manifest_sha256"]
        for field in ("reported_usd","requests","tokens","input_tokens","output_tokens",
                      "cached_input_tokens","uncached_input_tokens","reasoning_tokens","failed","unknown_price"):
            for name in ("trials","dispatch"):
                assert Decimal(frozen[field])==total([r for r in table(name) if r["game"]==game],field)
    for r in trials:
        if r["status"]!="complete":
            assert r["included"]=="0" and not r["score"]
            continue
        assert int(r["tokens"])==int(r["input_tokens"])+int(r["output_tokens"])
        assert int(r["input_tokens"])==int(r["cached_input_tokens"])+int(r["uncached_input_tokens"])
        assert int(r["tokens"])==int(r["first_tokens"])+int(r["later_tokens"])
        assert int(r["tool_calls"])==sum(int(r[k]) for k in ("bash_calls","domain_calls","unexecuted","skipped_reads"))
        assert int(r["created"])>=0 and int(r["auto"])==0
        if r["game"]=="rhs":
            assert int(r["score"]) == 2*int(r["hit"])-1 and not r["deal"]
        else:
            assert int(float(r["score"]))<=int(r["best"]) and not r["hit"]


def test_exploration_counts_and_phases():
    events = table("previews")
    for r in table("trials"):
        if r["included"]!="1":
            continue
        logs = [e for e in events if e["game"]==r["game"] and e["slot"]==r["slot"]]
        ordinary = [e for e in logs if e["kind"]=="ordinary" and e["auto"]=="0" and e["delivered"]=="1"]
        assert int(r["ordinary"])==len(ordinary)
        assert int(r["inspections"])==sum(e["inspect_interface"]=="1" for e in ordinary)
        assert int(r["broader_inspections"])==sum("1" in (e["inspect_interface"],e["namespace_lookup"]) for e in ordinary)
    for s in table("summary"):
        if s["scope"] not in ("ct","rhs"):
            assert s["score"]==s["hits"]==""
            continue
        eligible = [r for r in table("trials") if r["included"]=="1" and r["game"]==s["scope"]
                    and r["revision"]==s["revision"]]
        assert len(eligible)==int(s["decisions"])
        phases = [r for r in table("phases") if r["game"]==s["scope"] and r["revision"]==s["revision"]]
        assert {r["phase"] for r in phases}=={"first","followup"}
        assert Decimal(s["score"])==total(eligible,"score")
        assert Decimal(s["reported_usd"])==total(eligible,"reported_usd")
        for field in ("requests","tokens","input_tokens","output_tokens","cached_input_tokens","reasoning_tokens"):
            assert Decimal(s[field])==total(eligible,field)==total(phases,field)


def test_exclude_both_tom2_arms_together():
    matched=[r for r in table("paired") if r["complete"]=="1"]
    assert len(matched)*2==sum(r["included"]=="1" for r in table("trials"))
    for check in table("sensitivity"):
        rest=[r for r in matched if "_".join((r["game"],r["case"],r["decision"]))!=check["omitted"]]
        assert len(rest)==int(check["pairs"])
        for k in ("delta_inspections","delta_requests","delta_tokens","delta_reported_usd"):
            assert Decimal(check[k])==total(rest,k)


def test_b32_best_candidate_survived_the_preview():
    prints = [r for r in table("ct_prints") if r["best"]=="1" and r["case"]=="ct_b32" and r["revision"]=="13"]
    assert [(r["call"],r["raw"],r["visible"]) for r in prints]==[("2","1","1"),("4","5","3")]
    assert all(r["chosen"]=="0" and r["own_utility"]=="800" and r["native_score"]=="595" for r in prints)
    offers = [r for r in table("offers") if r["best"]=="1" and r["case"]=="ct_b32"]
    assert {(r["revision"],r["table"],r["holding_in_output"],r["chosen"]) for r in offers}=={
        ("12","1","0","1"), ("13","0","1","0")}
