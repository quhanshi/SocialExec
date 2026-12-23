"""P66 data and workspace provenance. No generated source is imported or evaluated on the host."""
from __future__ import annotations

from collections import Counter
from types import SimpleNamespace
from pathlib import Path
import csv
import json
import re

from reports.SocialExec_20261220.p65.design import ROOT, digest, sha256_file, save_snapshot, read, seed
from reports.SocialExec_20261220.p65.schedule import tasks as p65_tasks
from socialrsi.experiments import rhs
from socialrsi.workspace.initial import InitialWorkspace

HERE=Path(__file__).resolve().parent
P65=HERE.parent/"p65"
BASE=HERE.parent/"p63/v01/pairs.csv"
RUN=ROOT/"runs/socialexec_p66"
GAMES=("rhs","ct","hanabi")
BATCHES=("original","added")
COUNTS={"rhs":(6,6),"ct":(12,8),"hanabi":(4,4)}
THRESHOLDS={"rhs":(21,-1),"ct":(254.75,290.75),"hanabi":(16.75,16.75)}
PRIOR={"rhs":"rhs-feedback","ct":"ct-initialfix","hanabi":"hanabi-feedback"}


def frozen(path,value):
    if path.exists():
        if read(path)!=value:
            raise ValueError(f"Changed frozen artifact {path.name}")
    else:
        save_snapshot(path,value)
    return value


def table(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))


def save_table(path,rows):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("w",encoding="utf-8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in rows for k in r)),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def canonical(obj):
    return digest(json.dumps(obj,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False))


def cases():
    return read(HERE/"conditions.json")["rows"]


def subset(game,batch):
    return [r for r in cases() if r["game"]==game and r["batch"]==batch]


def work(name):
    if not re.fullmatch(r"(ct|rhs|hanabi)-[a-z0-9]+",name):
        raise ValueError(name)
    game=name.split("-")[0]
    if (P65/"snapshots"/(name+".json")).is_file():
        return seed(name)
    return InitialWorkspace.read(HERE/"snapshots"/(name+".json"),game)


def setup():
    candidates=[r for games in p65_tasks().values() for rows in games.values() for r in rows]
    candidates.extend(e.manifest_entry() for e in rhs.plan(SimpleNamespace(
        split="screen",opponents=["ToM2"],roles=["seeker","hider"],repeats=[1],arms=["SocialExec"])))
    index={t["pair_key"]:t for t in candidates}
    rows=[]
    for ref in table(BASE):
        game=ref["game"]
        t=index[ref["pair"]]
        batch=ref["batch"].split("_")[0]
        assert ref["batch"]==batch+"_"+game
        for k,v in [("item_id","item"),("split","split"),("evaluated_seat","seat"),("benchmark","game"),
                    ("other_roles","other"),("opening_sha256","opening"),("env_seed","seed"),("repeat","repeat")]:
            assert str(t[k])==ref[v],(k,t[k],ref[v])
        assert t["split"] in ("offline_dev","screen")
        rows.append(dict(task=t,game=game,batch=batch,text=float(ref["text"]),pair=ref["pair"]))
    assert len(rows)==len(set(x["pair"] for x in rows))==40
    for g in GAMES:
        for i,b in enumerate(BATCHES):
            group=[r for r in rows if (r["game"],r["batch"])==(g,b)]
            assert len(group)==COUNTS[g][i] and sum(r["text"] for r in group)==THRESHOLDS[g][i]*len(group)
    frozen(HERE/"conditions.json",dict(baseline=sha256_file(BASE),plan=sha256_file(HERE/"PLAN.md"),rows=rows))
    print(Counter(x["game"] for x in rows))


if __name__=="__main__":
    setup()
