"""Check published summaries without the private runs, a gateway or Docker."""
from collections import defaultdict
import csv
import json
from pathlib import Path

import pytest

HERE=Path(__file__).resolve().parent
P39=HERE.parent/"p39"


def rows(file):
    with file.open(encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def report(root):
    return json.loads((root/"summary.json").read_bytes())


@pytest.mark.parametrize("root,seeds,arm",[(P39,("s05","s03","s04"),"SocialExecV4.3"),
                                           (HERE,("s05","s04"),"SocialExecV4.4")])
def test_native_and_cost_totals_from_per_decision_records(root,seeds,arm):
    data=report(root)
    table=data["totals"]["all"]
    records=[r for s in seeds for r in rows(root/s/"turns.csv")]
    for label,totals in table.items():
        selected=[r for r in records if r["arm"]==label]
        identities={(r["case"],r["turn"]) for r in selected}
        assert len(identities)==len(selected)==totals["n"]==len(seeds)*8
        assert totals["hits"]==sum(r["choice"]==r["target"] for r in selected)
        assert totals["net"]==sum(int(r["payoff"]) for r in selected)==2*totals["hits"]-totals["n"]
        for k in ("tokens","input_tokens","cached","uncached","output_tokens","reasoning_tokens",
                  "model_calls","automatic","manual","errors","registered","pred_hit","agreement"):
            assert totals[k]==sum(int(r[k] or "0") for r in selected)
    assert sum(w["arm"]==arm for w in rows(root/"manual.csv"))==table[arm]["manual"]
    assert all(data["targets"].values())


def test_most_recent_comparison_uses_only_same_cases_and_actions():
    old,new="SocialExecV4.3","SocialExecV4.4"
    pairs=defaultdict(dict)
    for s in ("s05","s04"):
        previous={(x["case"],x["turn"]):x for x in rows(P39/s/"turns.csv") if x["arm"]==old}
        for row in rows(HERE/s/"turns.csv"):
            key=row["case"],row["turn"]
            if row["arm"]==old:
                assert row==previous[key]
            if row["arm"] in (old,new):
                pairs[key][row["arm"]]=row
    assert len(pairs)==16
    for pair in pairs.values():
        assert all(pair[old][k]==pair[new][k] for k in ("choice","target","payoff"))
    assert report(HERE)["same_views_as_v43"]==report(HERE)["same_actions_as_v43"]==16
    assert all(int(w["new_tokens"])<int(w["old_tokens"]) for w in rows(HERE/"windows.csv"))


def test_first_request_and_followups_reconstruct_all_costs():
    data=report(HERE)["totals"]["all"]
    details=rows(HERE/"requests.csv")
    for label,arm in data.items():
        first,later=[r for r in details if r["arm"]==label]
        assert (first["request"],later["request"])==("first","followup")
        assert int(first["n"])==arm["n"] and int(first["n"])+int(later["n"])==arm["model_calls"]
        for key in ("input_tokens","output_tokens","tokens","cached","uncached","reasoning_tokens"):
            assert int(first[key])+int(later[key])==arm[key]
    batches=rows(HERE/"series.csv")
    assert len(batches)==5 and sum(int(x["model_requests"]) for x in batches)==81
    assert all(int(x["model_requests"])<=40 and int(x["tokens"])<=80000 for x in batches)


def test_only_pair_native_branches_at_their_intervention_point():
    observations=rows(HERE/"branches.csv")
    summary=rows(HERE/"branch_cases.csv")
    assert len(observations)==24 and len(summary)==4
    for case in summary:
        group=[x for x in observations if (x["opponent"],x["pivot"])==(case["opponent"],case["pivot"])]
        first,other=[x for x in group if x["turn"]==x["pivot"]]
        assert first["view"]==other["view"] and first["target"]==other["target"]
        assert first["choice"]!=other["choice"]
        for side in ("initial","alternative"):
            block=[r for r in group if r["side"]==side]
            assert len(block)==int(case["n"])
            assert len({(x["rule"],x["version"]) for x in block})==1
            assert sum(r["choice"]==r["target"] for r in block)==int(case[side+"_hits"])
    assert any(r["actual_target"]!=r["target"] for r in observations)


def test_fixed_replay_preserves_outputs_and_failed_commands_remain_explicit():
    replay=json.loads((HERE/"replay.json").read_bytes())
    assert len(replay)==3 and {(v["n"],v["trials"],v["tool_calls"]) for v in replay.values()}=={(24,15,42)}
    a,b,c=replay.values()
    assert a["extra_chars"]>b["extra_chars"]>c["extra_chars"]
    checked=json.loads((HERE/"regression.json").read_bytes())
    assert sum(x["direct"] for x in checked["items"])==5
    assert {r["kind"] for r in checked["items"] if r["followup_verified"]}=={"ambiguous","double"}
    assert all(not r["new_traceback"] and not r["new_exit"] for r in checked["items"] if r["direct"])


def test_exposure_can_precede_a_replacement_or_promotion():
    turns=rows(HERE/"exposure.csv")
    detail=rows(HERE/"disagreements.csv")
    assert len(turns)==64 and sum(int(x["delivered_conflict"]) for x in turns)==len(detail)==7
    assert sum(int(x["committed_conflict"]) for x in turns)==5
    assert {x["trial_status"] for x in detail if x["committed_conflict"]=="0"}=={"promoted","replaced"}
    adaptive=[x for x in detail if x["opponent"]=="ToM2"]
    assert len(adaptive)==5 and sum(x["choice"]==x["observed"] for x in adaptive)==0
    assert all(x[x["arm"]]==x["choice"] and x["active_value"]!=x["trial_value"] for x in detail)
    assert sum(bool(x["A"]) for x in adaptive)==2
