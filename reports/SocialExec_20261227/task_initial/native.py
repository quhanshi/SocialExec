"""Frozen Hanabi programs run in the existing native, fully isolated game runner."""
from contextlib import closing, redirect_stdout
import csv
import json
from pathlib import Path
import sys

from . import generate as g, verify
from .repeat import HERE, ROOT, TRIAL, design, dump, jobs, ledger, require, sha, study
from ..task_table import play

ORIGINAL = g.HERE / "summary.csv"


def sources(rep):
    if rep == 1:
        return g.ROOT, list(g.jobs())
    require(rep in (2,3), "invalid round")
    return ROOT, [(k,v) for k,v in jobs() if k.startswith(f"r{rep}/")]


def check(rep):
    journal, prompts = sources(rep)
    out = HERE / f"r{rep}"
    with closing(ledger.open_db(journal,True)) as db:
        if rep > 1:
            require(db.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0]==dump(design()), "design")
        rows = []
        for key, msg in prompts:
            arm, var, letter = key.split("/")[-3:]
            row = verify.inspect_one(db, key, msg, TRIAL, arm, var, letter, out=out)
            rows.append(dict(program=f"r{rep}_{arm}_{var}_{letter}", repeat=rep, **row))
            print(key, row["status"], row.get("error",""), flush=True)
    require(len(rows)==12, "incomplete round")
    if rep == 1:
        with ORIGINAL.open(encoding="utf-8-sig") as f:
            expected = {r["sig"]:r for r in csv.DictReader(f) if r["arm"]!="historical"}
        for r in rows:
            require(all(str(r.get(k,"")) == v for k,v in expected[r["sig"]].items()), "original mismatch")
    out.mkdir(parents=True,exist_ok=True)
    verify.save("drafts",rows,out=out)


def load(rep):
    journal, prompts = sources(rep)
    with (HERE/f"r{rep}"/"drafts.csv").open(encoding="utf-8-sig") as f:
        rows = {r["sig"]:r for r in csv.DictReader(f)}
    require(len(rows)==12, "missing or conflicting first drafts")
    bundles = {}
    task = study.cases()["V001"].data
    with closing(ledger.open_db(journal,True)) as db:
        for key, msg in prompts:
            raw = ledger.offline(db)(key,1,TRIAL,msg)
            row = rows[sha(g.gateway.wire(msg, TRIAL))]
            arm, var, letter = key.split("/")[-3:]
            name = f"r{rep}_{arm}_{var}_{letter}"
            require(row["program"]==name, "mismatched candidate")
            if row["status"] not in ("passed", "failed"):
                bundles[name] = None
                continue
            files, joined, _, _ = verify.parse_sources(raw, arm=="files")
            play.source(dump({"code":joined}))
            for k, v in files.items():
                require(sha(v)==row[k[:-3]+"_sha"], "source changed")
            bundle = play.files(task, files["rules.py"])
            # Selftests were run once in their own guest before play. Never change policy source.
            line = b"        Rules().selftest()"
            require(bundle["strategy.py"].count(line)==1, "unexpected startup")
            bundle["strategy.py"] = bundle["strategy.py"].replace(line,b"")
            require(bundle["generated.py"].endswith(files["rules.py"].encode()), "changed program")
            bundles[name] = bundle
    return list(rows.values()), bundles


def launch(rep, workers):
    require(1 <= workers <= 8, "local workers")
    rows, bundles = load(rep)
    cases = study.cases()
    require(design()["cases"]=={k:v.spec["pair_key"] for k,v in cases.items()}, "panel drift")
    where = ROOT / f"native_r{rep}"
    print(rep, "primary",sum(r["status"]=="passed" for r in rows),
          "diagnostic",sum(r["status"]=="failed" for r in rows), "active games",
          len(cases)*sum(b is not None for b in bundles.values()),flush=True)
    with (ROOT/f"native_r{rep}.log").open("a",encoding="utf8") as log, redirect_stdout(log):
        play.run(cases,study.opening,where,bundles,workers=workers)
    require(len(list(where.glob("V*.json")))==48*12, "incomplete games")
    print("completed round",rep,flush=True)


if __name__ == "__main__":
    cmd, r, *options = sys.argv[1:]
    require(cmd in ("check","run","all"),"check, run or all")
    if cmd in ("check","all"):
        check(int(r))
    if cmd in ("run","all"):
        launch(int(r), int(options[0]) if options else 5)
