"""P54/P55 offline safeguards. No paid model, Docker or guest execution."""
from decimal import Decimal
from types import SimpleNamespace

import pytest

from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p55 import audit, continuation, preview, run, stats
from socialrsi.runtime.accounting import _empty
from socialrsi.workspace import unified
from socialrsi.workspace.paths import digest


def data(name):
    return rows(run.HERE/(name+".csv"))


def quartet(i,case,scores):
    return [dict(game="ct",group=i,case=case,repeat=(i-1)//2,arm=a,score=score,
                 status="complete" if score is not None else "partial",
                 tokens=50,requests=1,reported_usd="0.0001")
            for a,score in zip(audit.NAMES.values(),scores,strict=True)]


def test_missing_partial_is_never_zero_or_pooled_across_repeats():
    trials=quartet(1,"ct_b32",[595,-5,None,-5])+quartet(2,"ct_b28",[0,2,4,7])
    missing,complete=stats.paired(list(reversed(trials)),audit.NAMES)
    assert not missing["complete"] and missing["score_S"] is None
    assert all(missing["score_"+k] is None for k in stats.CONTRASTS)
    assert [r["included"] for r in trials]==[0]*4+[1]*4
    assert complete["score_A"]==0 and complete["score_S_A"]==4 and complete["score_SD_D"]==5
    assert complete["score_D_A"]==2 and complete["score_SD_S"]==3
    assert complete["score_interaction"]==1
    with pytest.raises(ValueError,match="unbalanced"):
        stats.paired(trials+[trials[1]],audit.NAMES)
    trials[0]["case"]="ct_b28"
    with pytest.raises(ValueError,match="unbalanced"):
        stats.paired(trials,audit.NAMES)


def test_case_weights_and_influential_board():
    pairs=stats.paired(quartet(1,"ct_b32",[0,0,600,0])+
                       quartet(2,"ct_b28",[0,0,0,0])+
                       quartet(4,"ct_b28",[0,0,0,0]),audit.NAMES)
    typical,balanced,dropped,*_=stats.sensitivity(pairs)
    assert typical["S_A"]==200 and balanced["S_A"]==300
    assert dropped["omit"]==1 and dropped["S_A"]==0


def test_missing_bounds_against_exhaustive_valid_outcomes():
    from itertools import product
    trials=(quartet(1,"ct_b32",[595,-5,None,-5])+quartet(2,"ct_b28",[-4,46,46,46])+
            quartet(3,"ct_b32",[-5,-5,45,-5])+quartet(4,"ct_b28",[None]*4))
    tables={case:audit.scores_for(case) for case in ("ct_b28","ct_b32")}
    results=stats.missing_bounds(stats.paired(trials,audit.NAMES),tables)
    b28,b32=[set(tables[name].values()) for name in ("ct_b28","ct_b32")]
    for index,case in enumerate([b32,b32-{max(b32)}]):
        outcomes={(100+s-595+last_s-last_a)/4 for s,last_s,last_a in product(case,b28,b28)}
        row=[x for x in results if x["group"]=="mean"][index]
        assert (min(outcomes),max(outcomes))==(row["lower_S_A"],row["upper_S_A"])
    assert results[-1]["upper_S_A"]==-25


def test_budget_includes_failed_and_continuation_requests():
    assert stats.money([])=="0.000000000"
    limits=run.LIMITS["ct"]
    assert continuation.LIMITS["max_requests"]+6<=limits["max_requests"]
    assert continuation.LIMITS["max_tokens"]+36719+80000<=limits["max_tokens"]
    assert Decimal(continuation.LIMITS["max_provider_usd"])+Decimal("0.016478806")+Decimal("0.04")<Decimal("0.26")
    totals=dict(_empty(),requests=10,provider_reported_usd=0.04,cost_usd=0.04)
    guard=SimpleNamespace(admission=lambda:None,snapshot=lambda:totals.copy())
    with run.prior.caps(guard,continuation.LIMITS):
        assert guard.admission() is None
        with run.prior.caps(guard,limits):
            totals["requests"]+=6
            assert guard.admission()=="request_limit_reached"
            totals.update(requests=11,unknown_usage=1)
            assert guard.admission()=="missing_price_or_usage"
        totals.update(unknown_usage=0,input_tokens=270000)
        assert guard.admission()=="token_budget_reached"
    assert guard.admission() is None
    failed=audit.cost([dict(ok=False,cost_origin="unknown",cost_usd=None,usage={})])
    assert failed["unknown_price"]==failed["unknown_usage"]==failed["requests"]==failed["failed"]==1


@pytest.mark.parametrize("size",[None,256,2400,4096])
def test_same_stdout_reconstructed_without_new_model_call(size):
    e=dict(stdout="x"*2200,stderr="",exit_code=0,warning="",timed_out=False,truncated=False,
           preview_chars=size,scheduled_check=False)
    result=unified.receipt(e,"",compact=True)
    e.update(receipt_chars=len(result),receipt_sha256=digest(result.encode()))
    actual,default,clipped=preview.ordinary(e)
    assert actual==result and clipped and len(default)<=900 and e["preview_chars"]==size
    assert (len(actual)>len(default))==(size in (2400,4096))
    assert preview.ordinary(dict(e,forecast=True)) is None
    with pytest.raises(ValueError,match="receipt mismatch"):
        preview.ordinary(dict(e,receipt_chars=len(actual)+1))


def test_snapshot_inspection_is_static():
    source="import w\np0 = 0.75\nraise RuntimeError('must not execute')\n"
    snap=dict(text=source,clipped=False,sha256=digest(source.encode()))
    assert audit.program_features(snap)==dict(literal_probability=0.75,reads_moves=0,reads_context=0)
    with pytest.raises(ValueError,match="program snapshot"):
        audit.program_features(dict(snap,sha256="wrong"))


def test_p53_rerendered_without_importing_old_scores_as_new_actions():
    modes=data("p54_replay")
    for r in modes:
        subset=[x for x in data("p54_calls") if x["mode"]==r["mode"]]
        assert len(subset)==int(r["calls"])==30
        assert sum(int(q["printed"]) for q in subset)==7
        for k in ("chars","retained","clipped"):
            assert sum(int(q[k]) for q in subset)==int(r[k])
    assert [int(x["retained"]) for x in modes]==[0,3,3,5,6]
    assert int(modes[1]["overrides"])==4 and int(modes[1]["chars"])<int(modes[2]["chars"])


def test_ct_native_ceilings_and_deal_coverage():
    for case,n,high,k in (("ct_b32",72,595,1),("ct_b28",108,46,2)):
        table=audit.scores_for(case)
        assert len(table)==n and max(table.values())==high
        assert sum(v==high for v in table.values())==k


def test_trial_balances_and_no_omitted_costs():
    trials=data("trials")
    assert len(trials)==24
    for game,n in (("ct",16),("rhs",8)):
        rows_game=[r for r in trials if r["game"]==game]
        assert [int(r["slot"]) for r in rows_game]==list(range(1,n+1))
        journal=[x for x in data("dispatch") if x["game"]==game]
        ledgers=[r for r in data("ledger") if r["game"]==game]
        for field in ("requests","unknown_usage","unknown_price","failed","tokens","input_tokens",
                      "cached_input_tokens","output_tokens","reasoning_tokens"):
            physical=sum(int(x[field]) for x in journal)
            assert sum(int(x[field]) for x in rows_game)==physical==sum(int(x[field]) for x in ledgers)
        assert sum(Decimal(r["reported_usd"]) for r in ledgers)==sum(Decimal(r["reported_usd"]) for r in journal)
        assert all(int(x["tokens"])==int(x["input_tokens"])+int(x["output_tokens"]) and
                   int(x["input_tokens"])==int(x["cached_input_tokens"])+int(x["uncached_input_tokens"])
                   for x in journal)
        for q in [r for r in data("paired") if r["game"]==game]:
            unit=[r for r in rows_game if r["group"]==q["group"]]
            assert len(unit)==4 and len({t["arm"] for t in unit})==4
            assert all(t["included"]==q["complete"] for t in unit)
            if q["complete"]=="0":
                assert not q["score_S_A"] and not q["score_SD_D"] and any(not t["score"] for t in unit)
                continue
            values={t["arm"]:float(t["score"]) for t in unit}
            a,d,s,sd=[values[name] for name in audit.NAMES.values()]
            assert float(q["score_S_A"])==s-a and float(q["score_SD_D"])==sd-d
            assert float(q["score_interaction"])==sd-d-s+a
    assert trials[2]["status"]=="partial" and not trials[2]["score"] and trials[2]["unknown_usage"]=="1"
    assert all(t["included"]=="0" for t in trials[:4])


def test_rhs_simultaneous_history_and_program_replay():
    turns=[r for r in data("turns") if r["game"]=="rhs"]
    assert len(turns)==32
    for n in range(1,9):
        window=[r for r in turns if int(r["slot"])==n]
        assert [int(r["round"]) for r in window]==[13,14,15,16]
        assert all(int(r["score"])==(1 if r["action"]==r["opp"] else -1) for r in window)
    for case in ("WSLS","ToM2"):
        openings=[r for r in turns if r["case"]==case and r["round"]=="13"]
        assert len(openings)==4 and len({r["visible_sha256"] for r in openings})==1
    programs=data("programs")
    assert len(programs)==11 and len({r["version"] for r in programs})==4
    reruns=[p for p in programs if p["auto"]=="1"]
    assert len(reruns)==7 and all(p["feedback"]=="1" and p["unchanged"]=="2" and
                                  p["literal_probability"] and p["reads_moves"]=="0" for p in reruns)
    fresh=[p for p in programs if p["reads_moves"]=="1"]
    assert len(fresh)==1 and fresh[0]["round"]=="16"
    choices=data("alignment")
    assert sum(int(r["followed"]) for r in choices)==8 and len(choices)==11
    assert sum(int(r["hit"]) for r in choices)==6
    assert sum(int(r["leader_hit"]) for r in choices)==5


def test_preview_effect_separates_manual_receipts_from_structured_tables():
    raw=data("previews")
    for game in ("rhs","ct","all"):
        subset=[t for t in raw if (game=="all" or t["game"]==game) and t["auto"]=="0" and t["delivered"]=="1"]
        ordinary=[t for t in subset if t["kind"]=="ordinary"]
        r,=[x for x in data("preview_summary") if x["game"]==game and x["arm"]=="all"]
        assert len(subset)==int(r["manual"]) and len(ordinary)==int(r["ordinary"])
        assert int(r["explicit"])==sum(bool(t["requested"]) for t in subset)
        assert int(r["default_clipped"])-int(r["clipped"])==int(r["restored"])-int(r["new_clip"])
        assert int(r["actual_chars"])-int(r["default_chars"])==sum(int(t["delta_chars"]) for t in ordinary)
    assert all(t["changed"]=="0" for t in raw if not t["requested"] or t["kind"]!="ordinary")
    assert all(t["requested"]=="" for t in raw if t["auto"]=="1")


def test_ct_ceiling_and_final_choice_are_reproducible():
    assert sorted(int(r["actions"]) for r in data("ceilings"))==[72,108]
    ct=[r for r in data("turns") if r["game"]=="ct" and r["score"]]
    offers=data("offers")
    for r in ct:
        selected,=[o for o in offers if o["slot"]==r["slot"] and o["chosen"]=="1"]
        scores=audit.scores_for(r["case"])
        assert scores[r["offer"]]==float(r["score"])==int(selected["native_score"])
        assert max(scores.values())==int(r["best"])
    b28=[r for r in data("comparisons") if r["game"]=="ct" and r["slot"]=="6"]
    leader,=[r for r in b28 if r["highest"]=="1"]
    chosen,=[r for r in b28 if r["committed"]=="1"]
    assert int(leader["native_ct_score"])==-4 and int(chosen["native_ct_score"])==46


def test_b32_wider_preview_recovers_holding_but_not_comparison_or_choice():
    row,=[r for r in data("offers") if r["slot"]=="9" and r["best"]=="1"]
    assert row["offer"]=="[1,0,1,0,1]" and row["native_score"]=="595"
    assert row["holding_in_output"]=="1" and row["holding_in_default"]=="0"
    assert row["actual"]==row["table"]==row["chosen"]=="0"
    receipt,=[r for r in data("previews") if r["game"]=="ct" and r["slot"]=="9" and r["changed"]=="1"]
    assert receipt["requested"]=="4000" and receipt["default_clipped"]=="1" and receipt["clipped"]=="0"
    assert int(receipt["chars"])-int(receipt["default_chars"])==382


def test_frozen_previews_and_missing_diagnostics():
    result,=[r for r in data("preview_summary") if r["game"]==r["arm"]=="all"]
    assert [int(result[k]) for k in ("manual","explicit","ordinary","explicit_ordinary")]==[36,29,30,24]
    assert [int(result[k]) for k in ("default_clipped","clipped","changed","wider_same_command")]==[16,9,14,0]
    assert int(result["actual_chars"])==33334 and int(result["default_chars"])==20197
    means=[r for r in data("missing_bounds") if r["group"]=="mean"]
    assert [(float(r["lower_S_A"]),float(r["upper_S_A"])) for r in means]==[(-262.5,112.5),(-262.5,-25)]


def test_cost_decomposition_matches_complete_quartets_only():
    for summary in data("summary"):
        if summary["case"]!="all":
            continue
        rows_by_arm=[r for r in data("call_costs") if r["game"]==summary["game"] and r["arm"]==summary["arm"]]
        assert len(rows_by_arm)==2
        for k in ("requests","cached_input_tokens","uncached_input_tokens","tokens","output_tokens","reasoning_tokens"):
            assert sum(int(r[k]) for r in rows_by_arm)==int(summary[k])
        first,=[x for x in rows_by_arm if x["phase"]=="first"]
        assert int(first["requests"])==int(summary["decisions"])
