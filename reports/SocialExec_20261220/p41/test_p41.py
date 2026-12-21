"""Offline accounting and native-result checks from the published P41 data only."""
import csv
from collections import Counter
import json
from pathlib import Path

import pytest

HERE=Path(__file__).resolve().parent
ARMS={"A","SocialExecV4.3","SocialExecV4.4"}


def read_csv(name):
    with (HERE/name).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def read_json(name):
    return json.loads((HERE/name).read_bytes())


@pytest.mark.parametrize("case",["b32","b45","d06","d07"])
def test_matched_opening_and_no_extra_turns(case):
    rows=read_csv(f"{case}/turns.csv")
    assert {x["arm"] for x in rows}==ARMS
    starts=[]
    for arm in ARMS:
        block=[x for x in rows if x["arm"]==arm]
        assert 1<=len(block)<=2
        starts.append(block[0]["view"])
        if len(block)==2:
            assert int(block[1]["turn"])==int(block[0]["turn"])+2
            assert int(block[1]["decision"])==int(block[0]["decision"])+1
        assert all(r["terminal"]!="True" and r["valid"]=="1" for r in block[:-1])
        for row in block:
            assert int(row["valid"])+int(row["invalid"])==1
            assert int(row["model_calls"])<=5 and int(row["tool_calls"])<=4
            assert int(row["tokens"])==int(row["first_tokens"])+int(row["later_tokens"])
            assert int(row["input_tokens"])==sum(int(row[k]) for k in ("cached","uncached","unknown_cache"))
            assert int(row["output_tokens"])==sum(int(row[k]) for k in
                ("tool_reply_tokens","final_reply_tokens","partial_tokens","reasoning_tokens"))
            if row["invalid"]=="1":
                assert not row["action"] and not row["score"]
    assert len(set(starts))==1


def test_denominators_and_uncensored_costs():
    s=read_json("summary.json")
    turns=read_csv("turns.csv")
    for field in ("decisions","valid","model_calls","length_stops","tokens","repair","automatic","registered"):
        assert sum(int(t[field]) for t in turns)==s["total"][field]
    assert s["total"]["decisions"]==18 and s["total"]["valid"]==15
    assert s["total"]["tokens"]==152068
    assert len(read_csv("tools.csv"))==s["total"]["manual"]+s["total"]["automatic"]
    assert sum(int(x["tokens"]) for x in turns if x["invalid"]=="1")==42143
    for x in read_csv("batches.csv"):
        assert int(x["model_calls"])<=40 and int(x["decisions"])<=6 and int(x["tokens"])<=80000


def test_missing_ct_outcomes_are_not_ties_or_zero_scores():
    ct=read_json("summary.json")["ct"]
    assert ct["quality_preserved"] is None and ct["screen_pass"] is None
    assert ct["valid_same_views"]==1
    assert all(x["settled"]==x["deals"]==1 and x["net"] is None for x in ct["totals"].values())
    assert all(x["score"]=="598.0" for x in read_csv("b45/turns.csv"))
    assert all(x["length_stops"]=="2" for x in read_csv("b32/turns.csv"))


def test_hanabi_costs_do_not_imply_script_reuse():
    h=read_json("summary.json")["hanabi"]
    assert h["complete_all"] and h["screen_pass"] and h["same_views"]==3
    assert h["same_actions"]==2
    for r in h["totals"].values():
        assert (r["points"],r["life_delta"],r["critical"],r["info_delta"])==(1,-1,0,-4)
        assert r["reused"]==r["automatic"]==r["registered"]==0
    old,new=(h["totals"][a] for a in ("SocialExecV4.3","SocialExecV4.4"))
    assert old["tokens"]-new["tokens"]==18528 and new["manual"]==0
    assert new["uncached"]+new["output_tokens"]>old["uncached"]+old["output_tokens"]


@pytest.mark.parametrize("case,actions,hints", [("d06",18,8),("d07",17,7)])
def test_native_branches_and_visible_risk_are_separate(case,actions,hints):
    all_rows=read_csv(f"{case}/all_replies.csv")
    subset=[x for x in all_rows if x["hint"]=="1"]
    assert len(all_rows)==len({x["move"] for x in all_rows})==actions
    assert len(subset)==hints and subset==read_csv(f"{case}/hint_replies.csv")
    assert Counter(arm for r in all_rows for arm in r["selected"].split())==Counter(ARMS)
    risk=read_json(f"{case}/visible_risks.json")
    assert not risk["playable_partner_slots"] and len(risk["playable"])==5
    if case=="d06":
        assert all(x["partner_miss"]=="1" for x in subset)
        assert all(x["critical"]=="0" and x["life_delta"]=="0" for x in all_rows if x["kind"]=="DISCARD")
        assert risk["critical_discard"]==[.1]*5 and risk["playable"]==[.25]*5
    else:
        assert all(x["partner_miss"]=="0" for x in subset)
