"""Fixed-input, counterfactual and candidate-accounting regressions."""
import csv
import json
from pathlib import Path

HERE=Path(__file__).resolve().parent


def table(name):
    with (HERE/(name+".csv")).open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))


def test_inputs_do_not_contain_evaluation_fields():
    data=json.loads((HERE/"inputs.json").read_bytes())
    assert not data["tools"]["A"] and [t["name"] for t in data["tools"]["SocialExecV4.5"]]==["bash"]
    assert data["systems"]["SocialExecV4.5"].startswith(data["systems"]["A"])
    assert all(k not in json.dumps(data) for k in ("ToM0","ct_b28","P47","terminal_score","opponent_goal","env_seed"))
    assert "Actions elapsed so far: 2 / 100" in data["shared_user"]
    assert "[1, 1, 1, 0, 1]" in data["shared_user"]


def test_all_offers_reach_native_terminal():
    options=table("actions")
    assert len(options)==len({r["offer"] for r in options})==108
    assert {r["offer"] for r in options if int(r["score"])>0}=={"[1,0,1,1,1]","[2,0,1,0,1]"}
    for r in options:
        assert int(r["score"])==int(r["own_gain_if_deal"])*int(r["deal"])-int(r["fees"])
        assert int(r["fees"])==(4 if r["action"]=="propose" else 3)
    assert max(int(r["score"]) for r in options)==46


def test_pairing_budget_and_cost():
    data=table("decisions")
    assert [r["score"] for r in data]==["-4","-4","-4","46"]
    assert [int(r["delta"]) for r in table("pairs")]==[0,-50]
    assert all(int(r["tools"])<=4 and int(r["requests"])<=5 for r in data)
    for episode,ledger in zip(data,table("ledgers"),strict=True):
        assert all(episode[k]==ledger[k] for k in ("slot","arm","tokens","requests","unknown_usage"))
    assert sum(int(r["tokens"]) for r in data)==67671


def test_candidates_are_reconciled_separately_from_model_values():
    options={r["offer"]:int(r["score"]) for r in table("actions")}
    for rec in table("coverage"):
        candidates=[r for r in table("valuations") if r["sample"]==rec["sample"]]
        chosen,=[r for r in candidates if r["selected"]=="1"]
        assert chosen["top_estimate"]==chosen["repeated"]=="1"
        assert all(options[r["offer"]]==int(r["score"]) for r in candidates)
        assert max(float(r["model_mean"]) for r in candidates)==float(chosen["model_mean"])
        assert int(rec["lost_outside_candidates"])+int(rec["lost_within_candidates"])==50
    assert [(r["lost_outside_candidates"],r["lost_within_candidates"]) for r in table("coverage")]==[
        ("0","50"),("49","1")]
    assert [r["realized_max"] for r in table("sensitivity") if r["ranking"]=="fixed_probability_score"]==["-4","-4"]
