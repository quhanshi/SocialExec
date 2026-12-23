"""Check the distributed results with no gateway, Docker, or local run directories."""
from __future__ import annotations

from collections import Counter
import csv
import json
import math

from reports.SocialExec_20261220.p65.design import HERE, GAMES, SYSTEM, digest, read, seed, sha256_file
from reports.SocialExec_20261220.p65.evaluate import signature
from reports.SocialExec_20261220.p65.probe import manual_writes
from reports.SocialExec_20261220.p65.rhs_cross import exchange
from reports.SocialExec_20261220.p65.schedule import prior, SIZES
from reports.SocialExec_20261220.p65.summarize import stats, METHODS


def table(name):
    with (HERE/name).open(encoding="utf-8",newline="") as file:
        return list(csv.DictReader(file))


def test_precommit_and_arms():
    frozen=read(HERE/"sealed.json")
    assert frozen["runner"]==signature()
    selection=read(HERE/"conditions.json")
    for split,counts in SIZES.items():
        assert {k:len(v) for k,v in selection[split].items()}==counts
    for game in GAMES:
        for field in ("item_id","env_seed","opening_sha256"):
            dev,screen=({x[field] for x in selection[s][game]} for s in ("offline_dev","screen"))
            assert dev.isdisjoint(screen)
        versions={record["arm"]:n for n,record in frozen["versions"].items() if n.startswith(game+"-")}
        assert set(versions)==set(METHODS)
        for arm in METHODS[:-1]:
            n=versions[arm]
            ws=seed(n)
            assert ws.sha256==frozen["versions"][n]["sha256"]
            assert ws.benchmark==game
            test=read(HERE/"checks"/(n+".json"))
            assert not test["error"] and not test["test_error"] and test["armed"]
            assert test["sha256"]==ws.sha256 and test["image"]==frozen["image"]
            for path,source in ws.export()["files"].items():
                if path!="auto.py":
                    assert (HERE/"listings"/n/(path+".txt")).read_bytes()==source.encode()
        initial=versions["initial"]
        dev=read(HERE/"feedback"/(initial+".json"))
        text=json.dumps(dev["cases"],ensure_ascii=False,separators=(",",":"))
        assert len(dev["cases"])==SIZES["offline_dev"][game]
        for key in ("env_seed","opponent_goal","q_truth","b_truth","deck_seed","pair_key","other_roles","r18"):
            assert key not in text.lower()
        for arm in ("feedback","review"):
            receipt=read(HERE/"receipts"/(game+"-"+arm+".json"))
            assert receipt["parent"]==initial and receipt["parent_sha256"]==dev["sha256"]
            wave=read(HERE/"prompts"/(receipt["wave"]+".json"))
            job,=(x for x in wave["model_requests"] if x["record_key"]==receipt["record_key"])
            assert (text in job["user"])==(arm=="feedback")


def test_generation_receipts_and_repair_lineage():
    frozen=read(HERE/"sealed.json")
    receipts={p.stem:read(p) for p in (HERE/"receipts").glob("*.json")}
    assert len(receipts)==13
    for key,r in receipts.items():
        req=read(HERE/"prompts"/(r["wave"]+".json"))
        job,=(j for j in req["model_requests"] if j["record_key"]==key)
        assert req["system"]==SYSTEM and r["prompt_sha256"]==digest(SYSTEM+"\n"+job["user"])
        assert job["model"]==r["model"] and job["max_tokens"]==r["max_tokens"]==32768
        if r["sha256"]:
            assert seed(key).sha256==r["sha256"]
        else:
            assert r["finish_reason"]=="length" and r["usage"]["output_tokens"]==32768
            assert digest((HERE/"incomplete"/(key+".txt")).read_bytes().decode())==r["raw_sha256"]
        if key.endswith("fix"):
            old=receipts[r["parent"]]
            assert (old["sha256"] or old["raw_sha256"])==r["parent_sha256"]
            if old["sha256"]:
                before,after=(seed(k).export()["files"] for k in (r["parent"],key))
                assert {p for p,v in before.items() if after[p]!=v}=={"checks.py"}
            else:
                assert old["error"]
    partial=(HERE/"incomplete"/"ct-feedback.txt").read_bytes().decode()
    final=seed("ct-feedbackfixfix").export()["files"]
    assert all(final[k].strip() in partial for k in ("strategy.py","signals.py"))
    for rel,sha in frozen["inputs"].items():
        if "/p65/" in rel:
            assert sha256_file(HERE/rel.split("/p65/")[1])==sha


def test_native_matches_and_aggregate():
    rows=table("scores.csv")
    data=read(HERE/"replay.json")
    results=read(HERE/"summary.json")
    log=[json.loads(s) for s in (HERE/"actions.jsonl").read_text(encoding="utf-8").splitlines()]
    verify={(r["pair"],r["arm"]):r for r in data["rows"]}
    assert len(log)==len(verify)==132
    assert {(r["pair"],r["arm"]) for r in log}==set(verify)
    for r in log:
        v=verify[r["pair"],r["arm"]]
        assert len(r["moves"])==v["decisions"]
        assert digest(json.dumps(r["moves"],sort_keys=True))==v["moves_sha256"]
        if v["game"]=="rhs" and v["arm"]!="r18":
            assert sum(d["payoff"] for d in r["outcomes"])==v["score"]
    previous=prior()
    assert len(rows)==len({r["pair"] for r in rows})==28
    for row in rows:
        for key in (*METHODS,"p63_text","p63_agent"):
            row[key]=float(row[key]) if row[key] else None
        for arm in METHODS:
            assert row[arm]==verify[row["pair"],arm]["score"]
        old=previous.get(row["pair"])
        if old:
            assert row["opening"]==old["opening"] and row["p63_text"]==float(old["text"])
            assert row["p63_agent"]==float(old["candidate"]) and row["r18"]==float(old["script"])
        else:
            assert row["p63_text"] is None and row["p63_agent"] is None
    for g in GAMES:
        group=[r for r in rows if r["game"]==g]
        calc=stats(group)
        assert all(results["screen"][g][k]==v for k,v in calc.items())
    b21,=(r for r in data["ct_swaps"] if "ct_b21::P0" in r["pair"] and r["turn"]==2)
    assert b21["original"]["score"]==47 and b21["swap"]["score"]==596


def test_no_double_sample_in_probe_summary():
    assert manual_writes([dict(changed={"x":"abc"},deleted=["y"]),
                          dict(changed={"y":"xyz"},deleted=[])])==["x","y"]
    first,retry=(read(HERE/p) for p in ("probe_plan.json","probe_retry_plan.json"))
    assert first["starts"]==retry["starts"]
    probes=read(HERE/"probes.json")
    assert len(probes["results"])==6 and len(probes["recording_errors"])==3
    for g in GAMES:
        empty,pre=(r for r in probes["results"] if r["game"]==g)
        assert empty["view_sha256"]==pre["view_sha256"]
        assert not empty["scheduled"] and pre["scheduled"]==1
        assert pre["agrees"]==(pre["advice"]["move"]==pre["move"])
        for r in (empty,pre):
            assert r["valid"] and not r["fallback"]
            assert (r["wave"]=="probe_retry")==(r["record_key"] in probes["recording_errors"])
            assert r["calls"][0]["prompt_sha256"]==first["starts"][r["record_key"]]["prompt"]
            assert all(c["max_tokens"]==32768 for c in r["calls"])
    ledger=table("ledger.csv")
    total=read(HERE/"summary.json")["accounting"]["total"]
    assert len(ledger)==total["requests"]==53
    for k in ("input_tokens","output_tokens","reasoning_tokens","cached_input_tokens","cost_usd"):
        assert math.isclose(sum(float(r[k]) for r in ledger),total[k])
    assert sum(r["status"]=="truncated" for r in ledger)==2
    assert sum(r["phase"]=="technical" for r in ledger)==4


def test_consecutive_receipts_match_direct_execution():
    record=read(HERE/"runtime_check.json")
    assert record["gateway_requests"]==0 and record["script"]==sha256_file(HERE/"runtime_check.py")
    saved=[json.loads(s) for s in (HERE/"actions.jsonl").read_text(encoding="utf-8").splitlines()]
    actions={r["pair"]:r for r in saved if r["arm"]=="feedback"}
    assert {r["game"]:len(r["turns"]) for r in record["results"]}=={"rhs":3,"ct":2,"hanabi":3}
    for r in record["results"]:
        assert r["sha256"]==seed(r["name"]).sha256
        expected=actions[r["pair"]]
        for i,turn in enumerate(r["turns"]):
            assert turn["report"]==dict(move=expected["moves"][i],evidence=expected["evidence"][i])


def test_post_hoc_splits_and_exchanges():
    dev=table("dev_check.csv")
    assert len(dev)==20
    rollout={(r["pair"],r["arm"]):r["score"] for r in read(HERE/"dev_check.json")["timings"]}
    assert len(rollout)==40
    initial={r["pair"]:r["score"] for r in read(HERE/"replay.json")["rows"] if r["split"]=="offline_dev"}
    assert {r["pair"] for r in dev}==set(initial)
    for r in dev:
        assert float(r["initial"])==initial[r["pair"]]
        for a in ("review","feedback"):
            assert float(r[a])==rollout[r["pair"],a]
    swaps=read(HERE/"rhs_cross.json")["rows"]
    cells={r["pair"]:r for r in table("rhs_cross.csv")}
    assert len(swaps)==32
    assert Counter(r["pair"] for r in swaps)==Counter({r["pair"]:4 for r in dev if r["game"]=="rhs"})
    for r in swaps:
        assert r["sha256"]==exchange(r["signals"],r["strategy"]).sha256
        key=("new_signal" if r["signals"]=="feedback" else "old_signal")+("_new_action" if r["strategy"]=="feedback" else "_old_action")
        assert float(cells[r["pair"]][key])==r["score"]
        assert len(r["steps"])==50 and sum(z["payoff"] for z in r["steps"])==r["score"]
        if r["signals"]==r["strategy"]:
            assert r["score"]==float(next(d[r["signals"]] for d in dev if d["pair"]==r["pair"]))
    for name in ("rhs_cross_plan.json","dev_check_plan.json"):
        assert read(HERE/name)["scores"]==sha256_file(HERE/"scores.csv")
