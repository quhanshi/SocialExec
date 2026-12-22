"""Offline checks on published P51 evidence and synthetic inputs."""
from decimal import Decimal
import json
from types import SimpleNamespace

from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p51.coverage import previews
from reports.SocialExec_20261220.p51.run import A, V, NEW, HERE, admission, local_stop, read
from socialrsi.runtime.accounting import _empty
from socialrsi.workspace import ct_offers


def data(name):
    return rows(HERE/(name+".csv"))


def test_dispatch_stops_at_local_or_joint_cap_and_restores_original():
    totals=_empty()
    journal=SimpleNamespace(admission=lambda:None,snapshot=lambda:totals.copy())
    initial=journal.admission
    with admission(journal,Decimal("0.15")):
        assert journal.admission() is None
        totals.update(requests=1,cost_usd=0.03,provider_reported_usd=0.03)
        assert journal.admission()=="batch_price_reached"
        assert local_stop(totals,Decimal(0)) is None
        totals.update(cost_usd=0.04,provider_reported_usd=0.04)
        assert local_stop(totals,Decimal(0))=="provider_price_reached"
        totals.update(requests=12)
        assert journal.admission()=="request_limit_reached"
    assert journal.admission is initial


def test_inputs_and_per_game_ledgers_match():
    starts=read(HERE/"inputs.json")
    assert len(starts)==2
    for group in starts.values():
        assert group[A]["user"]==group[V]["user"]
        assert not group[A]["tools"] and group[V]["tools"]==group[NEW]["tools"]
        assert group[NEW]["user"].startswith(group[A]["user"]+"\n\nPrivate CT calculation.")
        assert all(k not in json.dumps(group) for k in ("opponent_goal","env_seed","ToM0","terminal_score"))
    events=data("dispatch")
    assert len(events)==17 and sum(int(r["tokens"]) for r in events)==124295
    for e,log in zip(data("episodes"),data("ledgers"),strict=True):
        group=[r for r in events if r["folder"]==log["folder"]]
        assert len(group)==int(e["requests"]) and group[0]["tokens_before"]=="0"
        assert all(int(q["tokens_before"])<80000 and Decimal(q["usd_before"])<Decimal("0.04") and
                   Decimal(q["batch_usd_before"])<Decimal("0.18") for q in group)
        assert sum(int(q["tokens"]) for q in group)==int(e["tokens"])
        assert sum(Decimal(q["reported_usd"]) for q in group).quantize(Decimal("1e-9"))==Decimal(e["reported_usd"])
    assert sum(Decimal(r["reported_usd"]) for r in data("summary"))==Decimal("0.071006304")


def test_paired_native_scores_and_no_unearned_program_credit():
    episodes=data("episodes")
    assert [r["arm"] for r in episodes]==[A,V,NEW,NEW,V,A]
    assert [r["score"] for r in episodes]==["597","-3","597","-5","597","595"]
    assert [r["delta"] for r in data("pairs")]==["0","600","-600","-602"]
    assert [int(r["maximum"]) for r in data("limits")]==[597,597]
    new=[r for r in data("decisions") if r["arm"]==NEW]
    assert all(r["auto"]=="0" and r["shown_to_model"]=="1" for r in new)
    assert [r["tables"] for r in new]==["0","0","1"]
    assert new[0]["tools"]=="4" and new[0]["clipped"]=="3"
    assert new[2]["errors"]==new[2]["chose_table_top"]=="1"
    assert len(read(HERE/"receipts.json"))==3
    assert all(r["invalid_installed"]=="0" and "Row 3" in r["revised_error"] for r in data("recovery"))


def test_b32_gap_uses_only_the_second_actual_history():
    first,last=data("b32_summary")
    assert (first["open"],first["score"],first["maximum"])==("42","","597")
    assert (last["open"],last["score"],last["maximum"])==("0","-5","595")
    all_rows=data("b32_options")
    assert len(all_rows)==len({(r["decision"],r["offer"]) for r in all_rows})==144
    assert all((r["score"]=="")==(r["terminal"]=="0") for r in all_rows)
    values=[r for r in all_rows if r["decision"]=="2"]
    highest=max(int(r["score"]) for r in values)
    table=[r for r in values if r["compared"]=="1"]
    assert len(table)==5 and all(r["action"]!="propose" or r["shown"]=="1" for r in table)
    inside=max(int(r["score"]) for r in table)
    chosen,=[int(r["score"]) for r in table if r["chosen"]=="1"]
    assert (highest-inside,inside-chosen)==(550,50)


def test_additional_rows_keep_the_old_preview_and_match_row_count():
    details=data("coverage_detail")
    tally={(r["scope"],r["preview"]):r for r in data("coverage")}
    assert len(details)==78
    for scope in ("P0_first","P1_first","counter"):
        selected=[r for r in details if r["scope"]==scope]
        for key in {(r["item"],r["other"]) for r in selected}:
            v={r["preview"]:json.loads(r["holdings"]) for r in selected if (r["item"],r["other"])==key}
            assert len(v["near_same_n"])==len(v["near_and_small"])<=8
            assert v["near_and_small"][:len(v["near"])]==v["near"]
        for method in ("near","near_same_n","near_and_small"):
            block=[r for r in selected if r["preview"]==method]
            total=tally[scope,method]
            for name in ("terminal_positive","positive_shown","rows","open_shown"):
                assert int(total[name])==sum(int(r[name]) for r in block)
            assert sum(int(r["shows_best_proposal"] or 0) for r in block)==int(total["best_proposal_covered"])
    assert [tally["P1_first",k]["best_proposal_covered"] for k in ("near","near_same_n","near_and_small")]==["6","6","7"]
    assert [tally["P0_first",k]["best_proposal_covered"] for k in ("near","near_same_n","near_and_small")]==["0","4","4"]


def test_minimum_size_complement_is_bounded_and_does_not_use_hidden_fields():
    data=dict(proposals=[[[4,0],5,1,0],[[3,2],100,1,0],[[0,0],-5,3,0],[[0,1],5,2,1],[[1,0],50,3,0]],
              countered=[],anchor="incoming",accept=-2,withdraw=-2,decline=-3,can_reply=True)
    original=ct_offers.preview(data)
    combined=ct_offers.preview(data,include_small=True)
    assert combined["text"].startswith(original["text"]+"\n")
    assert [x[0] for x in combined["shown"]]==[[4,0],[3,2],[0,1],[1,0]]
    assert combined==ct_offers.preview(dict(data,other_goal="irrelevant",actual_replies={}),include_small=True)
    assert ct_offers.preview(data)==original
    for empty in ([],[[[0],0,1,0]]):
        assert all(not v for v in previews(dict(data,proposals=empty)).values())
    full=dict(data,proposals=[[[i,10-i],1,1,0] for i in range(10)]+[[[0,1],40,3,0]])
    assert all(len(v)==8 for v in previews(full).values())
