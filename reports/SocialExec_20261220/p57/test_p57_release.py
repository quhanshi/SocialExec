"""Verify P57's exported tables without journals, model access, Docker, or guest code."""
from collections import Counter
from decimal import Decimal
from statistics import mean, median

from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p57.run import HERE, CONCURRENCY, PAIRS


def table(name):
    return rows(HERE/(name+".csv"))


def total(items, field):
    return sum(Decimal(r[field]) for r in items)


def test_inputs_and_accounting():
    a,b = table("preflight")
    batch, = table("ledger")
    assert a["manifest_sha256"]==b["manifest_sha256"]==batch["manifest_sha256"]
    assert a["opening_sha256"]!=b["opening_sha256"] and a["user_sha256"]==b["user_sha256"]
    assert a["tools_sha256"]==b["tools_sha256"] and int(batch["peak_concurrency"])==CONCURRENCY
    trial = table("trials")
    events = table("dispatch")
    assert Counter(r["revision"] for r in trial)=={"13":PAIRS,"14":PAIRS}
    assert {int(r["slot"]) for r in trial}==set(range(1,PAIRS*2+1))
    for k in ("reported_usd","requests","tokens","input_tokens","output_tokens","reasoning_tokens",
              "cached_input_tokens","uncached_input_tokens","failed","unknown_price","unknown_usage"):
        assert Decimal(batch[k])==total(events,k)==total(trial,k)
    for r in trial:
        local = [q for q in events if q["slot"]==r["slot"]]
        assert [int(q["number"]) for q in local]==list(range(1,int(r["requests"])+1))
        assert all((q["revision"],q["pair"])==(r["revision"],r["pair"]) for q in local)
        assert total(local,"reported_usd")==Decimal(r["reported_usd"])
        if r["status"]!="complete":
            assert not r["score"] and r["included"]=="0"
            continue
        assert int(r["tokens"])==int(r["first_tokens"])+int(r["later_tokens"])
        assert int(r["input_tokens"])==int(r["cached_input_tokens"])+int(r["uncached_input_tokens"])
        assert int(r["output_tokens"])>=int(r["reasoning_tokens"])
        assert int(r["tool_calls"])==sum(int(r[k]) for k in ("bash_calls","domain_calls","unexecuted","skipped_reads"))
        assert int(r["auto"])==int(r["domain_calls"])==0


def test_measures_and_actions():
    ceiling, = table("ceilings")
    assert ceiling["best_count"]=="1" and ceiling["case"]=="ct_b32"
    trial = table("trials")
    offers = table("offers")
    calls = table("previews")
    attempts = table("attempts") if (HERE/"attempts.csv").exists() else []
    for r in trial:
        if r["status"]!="complete":
            continue
        local = [x for x in attempts if x["slot"]==r["slot"]]
        valid = [x for x in local if x["delivered"]=="1"]
        logs = [x for x in calls if x["slot"]==r["slot"]]
        assert len(local)==int(r["attempts"]) and int(bool(local))==int(r["tried"])
        assert len(valid)==int(r["valid_tables"])==sum(x["kind"]=="comparison" and x["delivered"]=="1" for x in logs)
        assert total(valid,"non_tied")==int(r["non_tied_tables"])
        assert total(valid,"zero_utilities")==int(r["zero_tables"])
        assert total(valid,"strict_top")==int(r["strict_top"])
        assert int(r["strict_top"])<=int(r["matched_non_tied"])<=int(r["non_tied"])<=int(r["with_table"])
        assert int(r["non_tied_tables"])+int(r["tied_tables"])==len(valid)
        chosen, = [x for x in offers if x["slot"]==r["slot"] and x["chosen"]=="1"]
        best, = [x for x in offers if x["slot"]==r["slot"] and x["best"]=="1"]
        assert r["choice"]==chosen["offer"] and Decimal(r["score"])==Decimal(chosen["native_score"])
        assert best["native_score"]==ceiling["best"] and r["selected_best"]==best["chosen"]
        assert best["table"]==r["best_in_table"] and best["holding_in_output"]==r["best_holding_in_output"]


def test_summary_and_leave_one_pair_out():
    eligible = [r for r in table("trials") if r["included"]=="1"]
    pairs = [r for r in table("paired") if r["complete"]=="1"]
    assert len(eligible)==2*len(pairs)
    for v in table("summary"):
        cohort = [r for r in eligible if r["revision"]==v["revision"]]
        scores = [Decimal(r["score"]) for r in cohort]
        assert len(scores)==int(v["decisions"])
        if cohort:
            assert abs(mean(scores)-Decimal(v["mean_score"]))<=Decimal("0.00005")
            assert median(scores)==Decimal(v["median_score"])
        for k in ("selected_best","deal","tried","with_table","non_tied","requests","tokens","reported_usd"):
            assert total(cohort,k)==Decimal(v[k])
        assert total([r for r in table("choices") if r["revision"]==v["revision"]],"count")==len(cohort)
    for entry in table("sensitivity"):
        keep = [p for p in pairs if p["pair"]!=entry["omitted_pair"]]
        assert len(keep)==int(entry["pairs"])
        assert abs(total(keep,"delta_score")/len(keep)-Decimal(entry["mean_delta"]))<=Decimal("0.00005")
        assert total(keep,"delta_reported_usd")==Decimal(entry["delta_reported_usd"])


def test_post_hoc_visibility_is_per_hand_and_not_per_print():
    priced = table("priced")
    logs = table("previews")
    for t in table("trials"):
        if t["included"]!="1":
            continue
        entries = [e for e in logs if e["slot"]==t["slot"]]
        seen = [e for e in priced if e["slot"]==t["slot"]]
        actual = any(int(e["visible"])>0 for e in seen)
        default = any(int(e["default_visible"])>0 for e in seen)
        assert int(t["priced_best_shown"])==int(actual)
        assert int(t["priced_best_default"])==int(default)
        assert int(t["priced_best_chosen"])==int(actual and t["selected_best"]=="1")
        assert int(t["priced_best_added"])==int(actual and not default)
        assert int(t["tried_upper"])==int(t["tried"]=="1" or int(t["unexecuted"])>0)
        assert entries[0]["call"]==t["first_audited_call"]
        assert entries[0]["bash_class"]=="print_history_only" and t["first_state"]=="1"
        assert t["first_state_chars"]==entries[0]["chars"]
        assert int(t["computed"])==int(any(e["bash_class"] in ("task_computation","script_execution")
                                           for e in entries))
        for e in seen:
            assert int(e["raw"])>=max(int(e["visible"]),int(e["default_visible"]))
            assert e["chosen"]==t["selected_best"]
            assert e["own_utility"]=="800" and e["holding"]=="[1,0,1,0,1]"
