"""Run on the published tables only. No gateway or raw transcripts are needed."""
from collections import Counter
from pathlib import Path
from statistics import mean
import csv

from reports.SocialExec_20261220.p47 import select

HERE=Path(__file__).resolve().parent


def records(name):
    with (HERE/(name+".csv")).open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))


def test_reconstruct_locked_selection_and_repetition():
    candidates=select.candidate_rows()
    assert len(candidates)==16
    assert [(r["group"],r["item"],r["observed_gain"]) for r in candidates if r["eligible"]]==[
        ("low","ct_b28",50.0),("high","ct_b21",551.0)]
    plan=select.frozen()
    assert [{k:str(v) for k,v in r.items()} for r in select.schedule(candidates)]==plan
    assert [r["first_arm"] for r in plan]==["A","SocialExecV4.5","SocialExecV4.5","A"]
    assert {r["seat"] for r in plan}=={"P0"}
    assert len({(r["sample"],r["item"]) for r in plan})==4


def test_all_172_opening_options_and_ceilings():
    options=records("branches")
    assert len(options)==len({(r["item"],r["offer"]) for r in options})==172
    assert all(r["exact"]=="1" and r["achievable"]==r["upper"] for r in options)
    for r in records("limits"):
        block=[o for o in options if o["item"]==r["item"]]
        peak=max(int(o["achievable"]) for o in block)
        assert len(block)==int(r["exact_branches"])==int(r["allocations"])
        assert peak==int(r["max_score"])=={"ct_b28":48,"ct_b21":598}[r["item"]]
        assert sum(o["terminal"]=="1" and int(o["achievable"])==peak for o in block)==1
        assert sum(int(o["mutual"]) for o in block)==2


def test_arms_never_share_ledgers_and_omissions_stay_blank():
    episodes,ledgers=records("episodes"),records("ledgers")
    assert len(episodes)==len({r["folder"] for r in ledgers})==8
    assert all(float(a["start"])<float(b["start"]) for a,b in zip(ledgers,ledgers[1:]))
    assert len({r["requests_sha256"] for r in ledgers})==8
    missing=[]
    for r,l in zip(episodes,ledgers,strict=True):
        assert all(r[k]==l[k] for k in ("slot","arm","requests","tokens","unknown_usage"))
        if r["score"]:
            assert r["status"]=="complete" and r["verified_decisions"]==r["decisions"]
            assert int(r["max_score"])==int(r["score"])+int(r["opening_loss"])+int(r["later_loss"])
        else:
            assert not r["deal"] and r["termination"]=="token_budget_reached" and int(r["tokens"])>=80000
            missing.append((r["slot"],r["arm"],r["verified_decisions"]))
    assert missing==[("1","SocialExecV4.5","1"),("3","SocialExecV4.5","0")]
    assert all(r["delta"]==("0" if r["item"]=="ct_b21" else "") for r in records("pairs"))
    assert [r["base"] for r in records("pairs") if r["item"]=="ct_b28"]==["46","-4"]


def test_request_breakdown_and_censoring_bounds():
    attempts=records("requests")
    assert len(attempts)==44 and sum(int(r["unknown_usage"]) for r in attempts)==1
    for r in records("usage"):
        req=[o for o in attempts if r["arm"]==o["arm"]]
        assert len(req)==int(r["requests"])
        for k in ("tokens","input_tokens","output_tokens","reasoning_tokens","cached_input_tokens"):
            assert sum(int(o[k]) for o in req)==int(r[k])
        assert int(r["tokens"])==int(r["input_tokens"])+int(r["output_tokens"])
        assert int(r["input_tokens"])==int(r["cached_input_tokens"])+int(r["uncached_input_tokens"])
    assert Counter(r["classification"] for r in records("tools"))=={
        "print_history_only":13,"task_computation":5,"error_only":6}
    for r in records("summary"):
        if r["item"]=="all":
            assert int(r["pairs"])==2
            assert float(r["min_full_delta"])==mean(int(o["delta_min"]) for o in records("pairs"))
            assert float(r["max_full_delta"])==mean(int(o["delta_max"]) for o in records("pairs"))==13
