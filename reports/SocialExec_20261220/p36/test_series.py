"""Small offline consistency checks for the reports. No Docker, network or model."""
import csv
from types import SimpleNamespace
import pytest

from socialrsi.runtime.accounting import ACTIVE_REQUEST,guard_paid_request
from socialrsi.runtime.billing import BudgetStop
from socialrsi.agents.social_tom.workspace_c import workspace_options
from socialrsi.workspace.shell import ShellWorkspace
from reports.SocialExec_20261220.p37 import run as display
from reports.SocialExec_20261220.p37.analyze import check_prompts,contrasts
from reports.SocialExec_20261220.p38 import run as evidence
from reports.SocialExec_20261220.p36.check_series import ARCHIVES, reconcile, costs
from reports.SocialExec_20261220.p36.duplicates import group,majority
from reports.SocialExec_20261220.p36.run import ALIAS, HERE, read


def csv_rows(path):
    with path.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def test_equal_counts_do_not_imply_equal_prediction_histories():
    rows = {"a":(0,1,None,0),"b":(1,0,None,0),"c":(0,1,None,0),"d":(0,None,1,0),
            "e":(0,1,None,1),"f":(1,0,0,None)}
    buckets = group(rows)
    assert len(buckets)==4 and buckets[rows["a"]]==["a","c"] and rows["f"] not in buckets
    assert majority([1,0]) is None and majority([0,0,1])==0


@pytest.mark.parametrize("limit,guard",[(display.MAX_REQUESTS,display.no_retry),
                                         (evidence.MAX_REQUESTS,evidence.one_request)])
def test_minibatch_transport_guard(limit,guard):
    count,reason=0,None
    admission = lambda: reason
    journal=SimpleNamespace(snapshot=lambda:{"requests":count}, admission=admission,write_failed=False)
    handle=ACTIVE_REQUEST.set(SimpleNamespace(journal=journal))
    try:
        with guard():
            guard_paid_request()
            count=1
            with pytest.raises(BudgetStop,match="request_limit_reached"):
                guard_paid_request()
        with guard():
            reason="token_budget_reached"
            with pytest.raises(BudgetStop,match=reason):
                guard_paid_request()
        count,reason=limit,None
        with guard(),pytest.raises(BudgetStop,match="request_limit_reached"):
            guard_paid_request()
        assert journal.admission is admission
    finally:
        ACTIVE_REQUEST.reset(handle)


def test_versioned_feedback_and_actual_scores():
    totals=read(HERE/"aggregate.json")
    rows=csv_rows(HERE/"decisions.csv")
    counters=totals["totals"]["all"][ALIAS]
    assert len(rows)==counters["n"]==24
    assert sum(x["hit"]=="True" for x in rows)==counters["hits"]
    assert sum(x["primary"]==x["observed"] for x in rows)==counters["pred_hit"]
    conflicts=[x for x in rows if x["conflict"]=="1"]
    assert len(conflicts)==counters["conflict"]==2
    assert sum(bool(x["entry_feedback_n"]) for x in conflicts)==1
    assert all(x["paired_prior_n"]=="0" and x["feedback_for_final"]=="0" for x in conflicts)
    assert sum(r["tokens"] for r in costs())==counters["tokens"]


def test_endogenous_replies_are_not_copied():
    branches=csv_rows(HERE/"rollouts.csv")
    assert len(branches)==48
    assert all(r["same_view"]=="1" for r in branches if int(r["turn"])<=14)
    assert all(r["opponent_choice"]==r["observed_opponent"] for r in branches if r["same_view"]=="1")
    assert any(r["opponent_choice"]!=r["observed_opponent"] for r in branches)
    assert all((r["action"]==r["opponent_choice"])==(r["hit"]=="1") for r in branches)
    assert not any(r["available"]=="0" and r["branch"]=="first_trial" and r["rule"]!="alt" for r in branches)


def test_factorial_prompts_and_no_future_information():
    grid=read(display.HERE/"inputs.json")
    fixed=read(evidence.HERE/"inputs.json")
    assert len(grid)==2 and set(grid)==set(fixed)
    for k,v in grid.items():
        assert len(v)==8
        text=fixed[k]["Text"]
        assert fixed[k]["Evidence"]==v[evidence.DISPLAY]
        n=int(text["user"].splitlines()[0].split()[2])
        for x in v.values():
            assert x["system"]==text["system"]
            assert x["user"].rsplit("\n\n",1)[0]==text["user"]
            assert all(word not in x["user"] for word in ("ToM2","WSLS",f"Round {n}: you=","observed="))
    # An altered label must be rejected even if both forecasts are unchanged.
    if (display.RUN/"frozen_manifest.json").exists():
        info=read(display.RUN/"frozen_manifest.json")["extra"]["probes"]
        check_prompts(grid,info)
        r=next(iter(grid.values()))[evidence.DISPLAY]
        r["user"]=r["user"].replace("active |","trial |",1)
        with pytest.raises(ValueError):
            check_prompts(grid,info)


def test_unobserved_cells_and_invalid_responses_are_excluded():
    rows=[dict(case="x",fit=fit,swapped=0,reversed=0,opponent="anon",cell=str(fit),choice=fit,
               higher_fit=fit,hit=1-fit) for fit in (0,1)]
    pair,=contrasts(rows)
    assert pair["factor"]=="show_fit" and pair["toward_higher"]==1 and pair["hit_change"]==-1
    rows[1]["choice"]=None
    assert contrasts(rows)==[]


@pytest.mark.skipif(not all((r/"progress.json").exists() for r in ARCHIVES.values()),reason="local ledgers")
def test_measured_workspace_digests_and_ledgers():
    for label,arm in (("P34","socialexec_v3"),("P35_r2","socialexec_v4"),("P36_s05","socialexec_v42")):
        live=ShellWorkspace(episode="check",seat="seeker",**workspace_options(arm))
        assert live.manifest()==read(ARCHIVES[label]/"frozen_manifest.json")["shell_workspaces"][arm]
    assert len(reconcile())==len(ARCHIVES)
