"""Summaries by draft and by common (trial, prompt, native condition). No model or game access."""
from collections import Counter, defaultdict
from contextlib import closing
from decimal import Decimal
from statistics import fmean, median
import ast
import csv
import json
import sys

import numpy as np

from . import verify
from .repeat import HERE, ROOT, TRIAL, design, dump, jobs, ledger, require, sha, study

ARMS = ("files", "inline")


def read(name):
    with (HERE/(name+".csv")).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def forbidden(row):
    if row["status"] != "rejected":
        return ""
    base = HERE/f'r{row["repeat"]}'/"rejected"
    parts = []
    for path in sorted(base.glob(row["program"][3:]+"_*.txt")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        tests = [(f.lineno, f.end_lineno) for f in ast.walk(tree)
                 if isinstance(f,ast.FunctionDef) and f.name=="selftest"]
        for n in ast.walk(tree):
            if isinstance(n,ast.FunctionDef) and n.decorator_list:
                parts.extend(f"rules L{d.lineno} @{ast.unparse(d)}" for d in n.decorator_list)
            if not isinstance(n,(ast.Import,ast.ImportFrom,ast.Name)):
                continue
            scope = "tests" if "tests.py" in path.name or any(lo<=n.lineno<=hi for lo,hi in tests) else "rules"
            if isinstance(n, (ast.Import,ast.ImportFrom)):
                parts.append(f"{scope} L{n.lineno} import {getattr(n,'module',None) or n.names[0].name}")
            elif isinstance(n,ast.Name) and n.id in ("setattr","eval","exec","open","vars","globals","locals","dir"):
                parts.append(f"{scope} L{n.lineno} {n.id}")
    return " | ".join(parts) or row["error"]


def audit_receipts(drafts):
    spec = design()
    sealed = json.loads((ROOT/"CLOSED").read_bytes())
    require(sha(dump(spec))==sealed["design"], "design drift")
    with closing(ledger.open_db(ROOT,True)) as db:
        status = ledger.status(db)
        require(all(sealed[k]==status[k] for k in ("states","usd","estimated","peak_guard","drop")), "receipt totals")
        require([r[0] for r in db.execute("select sig from req order by id")]==sealed["hashes"], "requests changed")
        require(sum(Decimal(r["usd"]) for r in drafts if r["repeat"]!="1")==Decimal(status["usd"]), "changed cost")
        for key,msg in jobs():
            ledger.offline(db)(key,1,TRIAL,msg)
    require(Counter(r["sig"] for r in drafts)==Counter({v:3 for v in spec["requests"].values()}), "sampling")
    require(len({r["model"] for r in drafts})==1 and all(r["limit"]=="32768" for r in drafts), "model")
    require(Decimal(sealed["prior"])+max(Decimal(sealed[k]) for k in ("usd","estimated","drop"))<=5, "budget")


def program_rows(reps):
    drafts, raw = [], []
    for rep in reps:
        drafts.extend(read(f"r{rep}/drafts"))
        raw.extend(read(f"games_r{rep}"))
    if len(reps)==3:
        audit_receipts(drafts)
    cases = study.cases()
    game = defaultdict(dict)
    for r in raw:
        k, program = r["case"],r["program"]
        require(k not in game[program] and cases[k].spec["pair_key"]==r["pair"], "unexpected condition")
        game[program][k] = r
    require(len(drafts)==len(game)==12*len(reps), "draft coverage")
    for row in drafts:
        by_case = game[row["program"]]
        require(set(by_case)==set(cases), "missing scheduled slot")
        ok = [r for r in by_case.values() if r["score"]!=""]
        row.update(cause=forbidden(row), scored=len(ok), planned=len(cases),
                   mean=fmean(float(r["score"]) for r in ok) if ok else "",
                   zero=sum(float(r["score"])==0 for r in ok))
        for field in ("turns","plays","misfires","hints","discards","playable","marked_playable",
                      "critical","obsolete","lost","fallback","fallback_misfires","first_hint","enabling","responded",
                      "partner_played","partner_succeeded"):
            row["game_"+field]=sum(int(r[field]) for r in ok)
    return drafts,game


def stats(rows):
    usable = [r for r in rows if r["mean"]!=""]
    scores = [r["mean"] for r in usable]
    counts = Counter(r["status"] for r in rows)
    return dict(drafts=len(rows),passed=counts["passed"],failed=counts["failed"],rejected=counts["rejected"],
                truncated=counts["truncated"], with_score=len(scores), full=sum(r["scored"]==48 for r in rows),
                games=sum(r["scored"] for r in rows), mean=fmean(scores) if scores else "",
                median=median(scores) if scores else "", minimum=min(scores, default=""),maximum=max(scores,default=""),
                **{k:sum(r[k] for r in rows) for k in rows[0] if k.startswith("game_") or k=="zero"},
                **{k:sum(int(r[k] or 0) for r in rows) for k in ("ni","no","reason","agree","nonempty")},
                usd=sum(Decimal(r["usd"]) for r in rows),
                cites_copies=sum("rank_copies" in r.get("fields","") for r in rows),
                cites_pile=sum("discard_pile" in r.get("fields","") for r in rows))


def pairs(eligible, games):
    by_id = {(r["repeat"],r["variant"],r["table"],r["arm"]):r["program"] for r in eligible}
    result = []
    for rep,var,key in sorted({k[:3] for k in by_id}):
        if not all((rep,var,key,a) in by_id for a in ARMS):
            continue
        ids = [by_id[rep,var,key,a] for a in ARMS]
        for case,one in games[ids[0]].items():
            two = games[ids[1]][case]
            require(one["pair"]==two["pair"], "unmatched opening")
            if one["score"]!="" and two["score"]!="":
                a,b = float(one["score"]), float(two["score"])
                result.append(dict(repeat=rep, variant=var, table=key, case=case, deck=one["deck"],
                                   partner=one["partner"], seat=one["seat"], files=a, inline=b, delta=a-b))
    return result


def paired_stats(observations):
    if not observations:
        return {}
    # First average across eligible prompt pairs for each native condition, then seats within deck.
    programs = defaultdict(list)
    conditions = defaultdict(list)
    for r in observations:
        programs[r["repeat"],r["variant"],r["table"]].append(r["delta"])
        conditions[r["deck"], r["case"]].append([r["files"],r["inline"]])
    decks = defaultdict(list)
    for (deck,case),vs in conditions.items():
        decks[deck].append(np.mean(vs,axis=0))
    mat = np.array([np.mean(vs,axis=0) for vs in decks.values()])
    a,b = mat.mean(axis=0)
    d = mat[:,0]-mat[:,1]
    rng = np.random.default_rng(20261227)
    lo,hi = np.quantile(rng.choice(d,size=(10000,len(d))).mean(axis=1), [0.025,0.975])
    dd = [fmean(v) for v in programs.values()]
    # Vary which draft pair is present, keeping the whole native panel for each pair.
    complete = all(len(v)==48 for v in programs.values())
    leave_one = [(sum(dd)-x)/(len(dd)-1) for x in dd] if complete and len(dd)>1 else []
    return dict(pairs=len(programs), games_each=len(observations), openings=len(conditions), decks=len(mat),
                files=float(a), inline=float(b), delta=float(a-b), deck_low=float(lo), deck_high=float(hi),
                pairs_up=sum(x>0 for x in dd), pairs_same=sum(x==0 for x in dd), pairs_down=sum(x<0 for x in dd),
                draft_min=min(dd),draft_median=median(dd),draft_max=max(dd),
                leave_one_min=min(leave_one,default=""), leave_one_max=max(leave_one,default=""))


def historical_subset(common):
    # One row per historical program and native condition. Never count an old score as new data.
    grouped = defaultdict(list)
    for r in common:
        grouped[r["variant"],r["table"],r["case"]].append(r)
    subset = []
    for r in read("games_old"):
        matches = grouped[r["variant"],r["table"],r["case"]]
        require(all(all(m[k]==r[k] for k in ("deck","seat","partner")) for m in matches), "old subset")
        subset.append(dict(variant=r["variant"],table=r["table"],case=r["case"],deck=r["deck"],
                           shared=len(matches),old=r["score"],
                           **{a:fmean(m[a] for m in matches) if matches else "" for a in ARMS}))
    verify.save("historical_subset",subset,out=HERE)


def export(reps):
    drafts, games = program_rows(reps)
    final = len(reps)==3
    if final:
        verify.save("programs",drafts,out=HERE)
    groups = [("all",drafts),("new",[r for r in drafts if r["repeat"]!="1"])]
    groups += [(f"r{i}",[r for r in drafts if int(r["repeat"])==i]) for i in reps]
    groups += [(v,[r for r in drafts if r["variant"]==v]) for v in ("pure","brief")]
    summary, paired = [], []
    for name,pool in groups:
        if not pool:
            continue
        for view, rows in (("scheduled",pool),("primary",[r for r in pool if r["status"]=="passed"]),
                           ("diagnostic",[r for r in pool if r["status"]=="failed"])):
            for arm in ARMS:
                sub = [r for r in rows if r["arm"]==arm]
                if not sub:
                    continue
                summary.append(dict(group=name,view=view,arm=arm,**stats(sub)))
            if view == "diagnostic":
                continue
            common = pairs(rows,games)
            if view=="primary" and name=="all" and common and final:
                verify.save("common",common,out=HERE)
                historical_subset(common)
            if common:
                paired.append(dict(group=name,view=view,**paired_stats(common)))
    if final:
        verify.save("totals",summary,out=HERE)
        verify.save("paired",paired,out=HERE)
    for r in summary:
        if r["group"] in ("all","new"):
            print(*(r[k] for k in ("group","view","arm","drafts","passed","games","mean","game_lost")))
    for r in paired:
        if r["view"]=="primary":
            print(r["group"],"pairs",r["pairs"],r["files"],r["inline"],"delta",r["delta"],
                  "deck interval",r["deck_low"],r["deck_high"])


if __name__=="__main__":
    export([int(i) for i in sys.argv[1:]] or [1,2,3])
