"""Aggregate only scored games, replay every observation and terminal score in the native engine."""
from collections import Counter
from contextlib import closing
import csv
import json
from pathlib import Path
from statistics import fmean

from . import brief, generate, play
from .generate import BEFORE, HERE, ROOT, ARMS, IDS, ledger, require, sha, dump
from ..v4_generality import audit
from ..template_v4 import study


def save(name, data):
    keys = list(dict.fromkeys(k for row in data for k in row))
    with (HERE/(name+".csv")).open("w",encoding="utf-8-sig",newline="") as f:
        w = csv.DictWriter(f,fieldnames=keys)
        w.writeheader()
        w.writerows(data)


def record(engine, stage, job, name):
    frozen = name in ("v4","sibling","H")
    base = (BEFORE/"pure") if frozen else (ROOT/stage)
    case = job.scenario
    r = json.loads((base/f"{case}_{name}.json").read_bytes())
    row = dict(batch=stage,case=case,deck=job.spec["base_unit"],seat=job.spec["seat"],
               partner=job.spec["partner"],program=name,score=r["score"],error="")
    if r["score"] is None:
        row["error"] = r["failure"].strip().splitlines()[-1][:90]
        return row
    require(r["pair"]==job.spec["pair_key"] and r["seat"]==job.spec["seat"]
            and r["opening"]==job.spec["opening"] and case==r["scenario"],"unpaired")
    n = Counter(turns=0, plays=0, misfires=0, discards=0, hints=0, fallback=0,
                only_one=0, fallback_misfire=0, first_legal=0)
    for i,(s,t) in enumerate(audit.frames(r,engine)):
        require(t["program"] and t["move"]==t["base"]["move"]==t["public_feedback"][0]["move"]
                and t["move"] in s["legal_moves"],"changed decision")
        n["turns"] += 1
        action = t["move"]["action_type"]
        n["plays" if action=="PLAY" else "discards" if action=="DISCARD" else "hints"] += 1
        miss = bool(t["public_feedback"][0]["misfire"])
        n["misfires"] += int(miss)
        if not frozen and r["fallback"][i]:
            calls = r["fallback"][i]
            n["fallback"] += 1
            n["only_one"] += int(calls[-1]==1)
            n["fallback_misfire"] += int(miss)
            n["first_legal"] += int(s["legal_moves"][0]==t["move"])
    require(n["turns"]==len(r["turns"]),"turns")
    if frozen:
        for key in ("only_one","fallback","fallback_misfire","first_legal"):
            del n[key]
    return dict(row,**n,life_exhausted=int(r["auxiliary"]["life_exhausted"]))


def results(stages):
    with closing(ledger.open_db(ROOT, True)) as db:
        usage=[dict(r) for r in db.execute("select scenario,state,trial,model,finish,ni as input_tokens,"
               "no as output_tokens,hit as cached_tokens,reason as reasoning_tokens,usd,code as transport "
               "from req order by id")]
        save("usage",usage)
        print(ledger.status(db))
        if "brief" in stages:
            shorter = brief.load(db)
    original = play.load()
    sample = study.cases()
    totals, details, comparisons = [], [], []
    with audit.HLE(Path(".cache/v4-generality-20261227")) as engine:
        for stage in stages:
            progs = original if stage == "pure" else shorter
            cases = generate.CASES if stage == "pure" else brief.CASES
            manifest=json.loads((ROOT/stage/"manifest.json").read_bytes())
            valid = {}
            for name in [*progs, "v4","sibling","H"]:
                if name in progs:
                    template=play.files(sample[cases[0]].data,progs[name]) if progs[name] else None
                    current={p:sha(b) for p,b in template.items()} if template else None
                    require(current==manifest["files"][name],"policy drift")
                rows = [record(engine,stage,sample[k],name) for k in cases]
                details.extend(rows)
                ok = [r for r in rows if r["score"] is not None]
                valid[name] = {r["case"]:r["score"] for r in ok}
                metrics = {k:sum(r[k] for r in ok) for k in ok[0] if k in (
                    "turns","plays","misfires","discards","hints","life_exhausted","fallback",
                    "fallback_misfire","only_one","first_legal")} if ok else {}
                row=dict(batch=stage,program=name,scored=len(ok),planned=len(rows),
                         mean=fmean(valid[name].values()) if ok else None, **metrics)
                totals.append(row)
                print(row,flush=True)
            for k in cases:
                scores = dict(batch=stage,case=k,deck=sample[k].spec["base_unit"])
                for arm in ARMS:
                    nums=[valid[arm+n][k] for n in IDS if k in valid[arm+n]]
                    scores[arm+"_n"]=len(nums)
                    scores[arm]=fmean(nums) if nums else None
                scores["delta"]=(scores["table"]-scores["direct"]
                                 if scores["table_n"] and scores["direct_n"] else None)
                for name in ("v4","sibling","H"):
                    scores[name]=valid[name][k]
                comparisons.append(scores)
    save("programs", totals)
    save("games", details)
    save("paired", comparisons)
    for stage in stages:
        rows=[r for r in comparisons if r["batch"]==stage and r["delta"] is not None]
        if rows:
            print(stage,{k:fmean(r[k] for r in rows) for k in ("table","direct","delta","v4","sibling","H")},
                  [sum((r["delta"]>0)-(r["delta"]<0)==s for r in rows) for s in (1,0,-1)])


if __name__=="__main__":
    import sys
    require(__debug__ and sys.argv[1:] in ([],["pure"]),"use assertions")
    results(["pure"] if sys.argv[1:] else ["pure","brief"])
