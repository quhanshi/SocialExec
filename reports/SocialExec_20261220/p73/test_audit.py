"""Local checks for the delivery experiment. No inference and no guest execution."""
import copy

import pytest

from reports.SocialExec_20261220.p70 import design as d
from reports.SocialExec_20261220.p71 import online
from reports.SocialExec_20261220.p71.results import COUNTS
from reports.SocialExec_20261220.p73 import audit, run, resume
from reports.SocialExec_20261220.p73.play import HERE, key


def test_repaired_guard_has_exact_original_under_single_reverse_edit():
    seal = d.read(HERE/"preflight.json")
    fix = resume.correction(seal)
    assert fix == d.read(HERE/"correction.json")
    changed = copy.deepcopy(seal)
    changed["protocol"]["files"][resume.SOURCE] = "0000"
    with pytest.raises(AssertionError):
        resume.correction(changed)


def test_every_prompt_pair_is_matched():
    original = d.read(online.HERE/"preflight_joint.json")["starts"]
    starts = d.read(HERE/"preflight.json")["starts"]
    for case in d.panel():
        a,b = [starts[key(case,arm)] for arm in run.ARMS]
        old = original[online.key(case)]
        assert a["prior"] == b["prior"] == old["report"]
        assert a["view"] == b["view"] == old["view"]
        assert a["report"] == b["report"] and a["prompt"] != b["prompt"]


def turn(view, index, action, show):
    return dict(turn=index,view=view,context=view,effects={},action={"action":action},shown=show,
                report={"evidence":{"prior":{"action":0},"alternative":{"action":1},"prefer_alternative":False}},
                calls=1,manual=0,errors=0,attempted=False,recovered=False,fallback=False,repair=False,
                budget={"model_calls":1,"tool_calls":1})


def test_only_same_history_counts_as_paired_decisions():
    case = next(c for c in d.panel() if c.game=="rhs")
    a = dict(pair=case.pair,turns=[turn("a",1,0,False),turn("b",2,0,False),turn("x",3,0,False)],score=0)
    b = dict(pair=case.pair,turns=[turn("a",1,0,True),turn("b",2,1,True),turn("y",3,1,True)],score=2)
    result = audit.pair_info(case,a,b)
    assert (result["split"],result["common"],result["delta"]) == (2,2,2)
    assert (result["prior_choice"],result["compare_choice"]) == ("original","alternative")
    b["turns"][0]["view"] = "unexpected"
    with pytest.raises(AssertionError):
        audit.pair_info(case,a,b)


def test_both_arms_can_match_without_attributing_the_action():
    rows = [audit.classify(turn("a",1,1,shown)) for shown in (False,True)]
    assert rows[0]["match"] == rows[1]["match"] == 1
    assert all(not r["preferred_match"] and r["override"] for r in rows)


def test_unknown_cost_is_fully_reserved_for_failed_calls_only():
    usage = dict(usd="0.02", booked="0.08", unsettled=0, unpriced=1)
    row = dict(ok=False,cost_origin="unknown",cost_usd=None,record_key="game",turn_idx=2,latency_s=180)
    assert audit.reconcile(usage,{"game":[row]})["unpriced_failure_reserve"] == "0.06"
    with pytest.raises(AssertionError):
        audit.reconcile(dict(usage,booked="0.02"),{"game":[row]})
    with pytest.raises(AssertionError):
        audit.reconcile(usage,{"game":[dict(row,ok=True)]})


def test_p71_archived_counts_and_prefix_accounting():
    from reports.SocialExec_20261220.p66.core import table
    p = online.HERE
    details = table(p/"online_decisions.csv")
    changes = table(p/"online_prefix.csv")
    games = table(p/"online_games.csv")
    assert len(games)==15 and len(changes)==sum(int(r["override"]) for r in details)
    for item in games:
        steps = [r for r in details if r["key"] == item["key"]]
        assert all(int(item[k]) == sum(int(s[k]) for s in steps) for k in COUNTS)
        delta = sum(float(r["delta"]) for r in changes if r["key"] == item["key"])
        assert delta == float(item["score"])-float(item["direct"])
    assert sum(int(r["matched"]) for r in details) <= sum(int(r["shown"]) for r in details)
