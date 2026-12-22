"""Offline unit checks for concurrency, neutral copies, and paired accounting."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from threading import Barrier

import pytest

from reports.SocialExec_20261220.p57 import audit, run, stats
from reports.SocialExec_20261220.p57.diagnostics import priced_lines
from socialrsi.runtime.accounting import UsageJournal


def test_price_detection_ignores_other_seat_and_unlabeled_holdings():
    cases = [
        "P1util 800 P0util 350 P1ch (1, 0, 1, 0, 1) P0ch (1, 3, 0, 0, 1)",
        "800 (1, 0, 1, 0, 1) net 600",
        "(800, 400, (1, 0, 1, 0, 1), (1, 3, 0, 0, 1))",
        "ideal_us_0 [1, 0, 1, 0, 1] own_goal U 800",
    ]
    holding = [1,0,1,0,1]
    assert priced_lines("\n".join(cases),holding,800)==len(cases)
    for line in ("P1util 350 P0util 800 P1ch (1, 3, 0, 0, 1) P0ch (1, 0, 1, 0, 1)",
                 "(350, 800, (1, 3, 0, 0, 1), (1, 0, 1, 0, 1))", "[(1, 0, 1, 0, 1)]",
                 "800 (1, 0, ... 1)"):
        assert priced_lines(line,holding,800)==0


def test_admission_is_per_worker_under_load(tmp_path):
    journal = UsageJournal(tmp_path,{})
    journal.admission = lambda: None
    gate = run.Admission()
    n = run.CONCURRENCY
    barrier = Barrier(n)

    def simulate(i):
        key = str(i)
        with journal.scope(record_key=key,attempt=1,evaluated_model="fixture"):
            gate.attach(key)
            scope = run.ACTIVE_REQUEST.get()
            for k in range(6 if i==0 else 1):
                journal.record(scope,model="fixture",role="evaluated",status=200,
                    usage=dict(input_tokens=80000 if i==1 else 6000,output_tokens=10,cost=0.04 if i==2 else 0.001))
            barrier.wait(timeout=15)
            return journal.admission()

    with ThreadPoolExecutor(max_workers=n) as pool:
        reasons = list(pool.map(simulate,range(n)))
    assert reasons==["request_limit_reached","token_budget_reached","provider_price_reached"]+[None]*(n-3)
    assert journal.snapshot()["requests"]==n+5
    assert journal.snapshot()["input_tokens"]>run.LIMITS["per_decision"]["max_tokens"]
    with journal.scope(record_key="1",attempt=1,evaluated_model="fixture"):
        with pytest.raises(ValueError,match="retry"):
            gate.attach("1")


@pytest.mark.parametrize("changes,reason",[
    ({"requests":120,"cost_usd":0.3},"request_limit_reached"),
    ({"input_tokens":1200000},"token_budget_reached"),
    ({"provider_reported_usd":0.5},"provider_price_reached"),
    ({"requests":1,"unpriced_requests":1},"missing_price_or_usage"),
])
def test_batch_admission(tmp_path,changes,reason):
    journal = UsageJournal(tmp_path,{})
    journal.admission = lambda: None
    with journal.scope(record_key="a",attempt=1,evaluated_model="fixture"):
        run.Admission().attach("a")
        journal.total.update(changes)
        assert journal.admission()==reason


def test_dummy_and_top_ties_are_not_strict_wins(monkeypatch):
    monkeypatch.setattr(audit.old,"scores_for",lambda _:{"[1]":7,"[0]":-2})
    cmd = run.example_command()
    src = cmd.split("\n",1)[1].removesuffix("PY")
    version = sha256(src.encode()).hexdigest()
    def analyze(a,b,copy=False):
        rows = [dict(action={"action":"propose","offer":[1-i]},expected=v,responses=[["accept",1,v]])
                for i,v in enumerate((a,b))]
        event = dict(call=1,command=cmd if copy else "python3 -m w compare",result_delivered=True,
            comparison_committed=0,comparison=dict(rows=rows,version=version if copy else "different"))
        return audit.comparisons([event],dict(valid_tables=1,matched=1,best_in_table=1),{"case":"fixture"},{})
    result = analyze(0,0,True)
    assert result["tried"]==result["copied"]==result["zero_tables"]==result["tied_tables"]==1
    assert result["strict_top"]==result["non_tied"]==result["best_ranked_first"]==0
    assert analyze(5,5+1e-9)["non_tied"]==0
    assert analyze(1,0)["strict_top"]==analyze(1,0)["best_ranked_first"]==1
    assert analyze(0,1)["strict_top"]==analyze(0,1)["copied"]==0
    bad = dict(call=1,command="python -m w compare",comparison_error="invalid",result_delivered=True)
    result = audit.comparisons([bad],dict(valid_tables=0,matched=0),{"case":"fixture"},{})
    assert result["rejected"]==result["tried"]==1 and result["non_tied"]==0


def test_partial_pairs_remain_in_spend_and_zero_is_observed():
    def record(pair,v,score):
        return dict.fromkeys(stats.COUNTS,0) | dict(case="b",decision=2,arm="s",first_revision=13,revision=v,
            pair=pair,score=score,reported_usd="0.07",unknown_usage=0,unknown_price=0,choice="x",
            status="complete" if score is not None else "partial",requests=2,tokens=24)
    sample = [record(1,14,0),record(1,13,-5),record(2,13,7),record(2,14,None)]
    good,bad = stats.paired(sample)
    assert good["delta_score"]==5 and bad["delta_score"] is None
    assert all(r["decisions"]==1 and r["excluded_requests"]==2 and r["excluded_reported_usd"]=="0.07"
               for r in stats.summarize(sample))
    assert stats.sensitivity([good,bad])[0]["wins"]==1
    with pytest.raises(ValueError,match="invalid pair"):
        stats.paired([sample[0],sample[0]])
