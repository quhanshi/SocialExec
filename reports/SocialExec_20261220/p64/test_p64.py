"""Self-contained checks on the published data. No credentials, raw runs or simulators."""
import csv
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean

import pytest

HERE = Path(__file__).parent


def table(name):
    with (HERE/(name+".csv")).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def read(path):
    return json.loads((HERE/path).read_bytes())


def test_sources_receipts_and_separate_revisions():
    versions = table("programs")
    assert len(versions)==14
    assert len({(r["key"], r["stage"]) for r in versions})==len(versions)
    for v in versions:
        stage, key = v["stage"], v["key"]
        item = read(f"{stage}/{key}.json")
        source = item["source"].encode()
        assert sha256(source).hexdigest() == v["sha256"] == item["sha256"]
        if source:
            assert source == (HERE/"listings"/f"{stage}_{key}.py.txt").read_bytes()
        if stage != "programs":
            parent = "programs" if stage=="repairs" else "repairs"
            assert v["parent"] == read(f"{parent}/{key}.json")["sha256"]
        if stage == "shape":
            assert item["model_calls"] == 0 and v["edit"] == "manual_shape_only"
    assert sum(v["stage"]=="programs" and v["runnable"]=="True" for v in versions)==5
    assert sum(v["stage"]!="shape" and v["runnable"]=="True" for v in versions)==8
    ledger = table("ledger")
    result = read("summary.json")
    assert sum(r["ok"]=="True" for r in ledger)==13
    assert sum(not r["cost_usd"] for r in ledger)==result["unknown_cost_requests"]==13
    assert sum(float(r["cost_usd"] or 0) for r in ledger)==pytest.approx(result["known_usd"])
    for field, n in result["tokens"].items():
        assert sum(int(r[field] or 0) for r in ledger)==n


def test_public_trace_archive_against_p63():
    conditions = table("conditions")
    with (HERE.parent/"p63/v01/pairs.csv").open(encoding="utf-8-sig") as f:
        pairs = {r["pair"]:r for r in csv.DictReader(f)}
    raw = [json.loads(line) for line in (HERE/"traces.jsonl").read_bytes().splitlines()]
    by_key = {(r["stage"], r["key"], r["pair"]):r for r in raw}
    assert len(conditions)==len(by_key)==len(raw)==70
    assert len({r["pair"] for r in conditions})==18
    for c in conditions:
        r = by_key[c["stage"], c["key"], c["pair"]]
        ref = pairs[c["pair"]]
        assert c["split"]==ref["split"] and c["split"] in ("screen","offline_dev")
        assert r["opening"]==ref["opening"]==c["opening"]
        assert float(ref["script"])==float(c["script"])==r["script_score"]
        assert r["program_sha256"] == c["program_sha256"]
        assert all(m["policy_sha256"]==r["program_sha256"] for m in r["fixed"]+r["moves"])
        assert sum(f["valid"] and f["proposed"]==f["expected"] for f in r["fixed"])==int(c["fixed_same"])
        if not c["score"]:
            assert r["score"] is None and not r["moves"] and c["error"]
        else:
            assert r["score"]==float(c["score"])
            assert all(m["model_free"] for m in r["moves"])
            assert r["fixed"][0]["proposed"]==r["moves"][0]["move"]
    for name, s in read("summary.json")["comparisons"].items():
        stage, game, *other = name.split("/")
        rows = [r for r in conditions if r["stage"]==stage and r["game"]==game and r["score"]
                and (not other or r["other"]==other[0])]
        assert len(rows)==s["n"] and len({r["pair"] for r in rows})==s["conditions"]
        for key in ("score", "script", "text", "delta"):
            assert mean(float(r[key]) for r in rows)==pytest.approx(s[key], abs=1e-6)
        assert sum(int(r["fixed_same"]) for r in rows) == s["fixed_same"]


def test_mechanism_claims_on_recorded_moves():
    rhs = table("rhs_replay")
    assert len(rhs)==1200
    for other, hits, wins in (("WSLS",429,351), ("ToM2",238,222)):
        turns = [r for r in rhs if r["stage"]=="programs" and int(r["decision"])>1 and r["other"]==other]
        assert len(turns)==441
        assert sum(int(r["mode_correct"]) for r in turns)==hits
        assert sum(int(r["payoff"])==1 for r in turns)==wins
        if other=="WSLS":
            assert sum(r["mode_correct"]=="1" and r["followed_mode"]=="0" for r in turns)==89
    ct = [r for r in table("conditions") if r["stage"]=="repairs" and r["game"]=="ct" and r["score"]]
    assert sum(float(r["delta"]) for r in ct if r["item"]=="ct_b02")==-1214
    assert sum(float(r["delta"]) for r in ct)==-1236
    hanabi = table("hanabi_replay")
    for key, thrown, critical, skipped in (("R18Script",29,3,0),("hanabi-02",67,13,2),("hanabi-03",79,14,8)):
        actions = [r for r in hanabi if r["key"]==key]
        discards = [r for r in actions if r["action"]=="DISCARD"]
        assert len(discards)==thrown and sum(r["critical_loss"]=="True" for r in discards)==critical
        assert sum(r["certain_unplayed"]=="True" for r in actions)==skipped


def test_real_decision_checks_are_separate():
    data=read("harness_checks.json")
    checks={r["alias"]:r for r in data["results"]}
    assert len(checks)==7 and sum(r["calls"] for r in checks.values())==data["requests"]==8
    assert all(r["valid"] and not r["fallback"] and not r["repaired"] and r["max_tokens"]==32768
               for r in checks.values())
    assert checks["KR"]["kr_prediction"] and checks["Structured"]["structured_consistency"]
    assert checks["Sherlock"]["sherlock_annotations"] and checks["Mycroft"]["note_length"]>0
    assert checks["Notes"]["note_length"]>0
    assert not any(checks[k]["python_steps"] for k in ("CodeAct","CodeActMemory"))


def test_local_cli_checks_cover_each_offline_method():
    records = table("local_checks")
    assert all(int(r["model_calls"]) == 0 for r in records)
    passed = [r for r in records if r["parse_failed"] == "False"]
    assert len({r["arm"] for r in passed}) == 17
    failure, = [r for r in records if r["parse_failed"] == "True"]
    assert failure["program_sha256"] == read("programs/ct-01.json")["sha256"]
