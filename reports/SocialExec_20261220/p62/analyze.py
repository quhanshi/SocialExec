"""Fixed comparisons on verified P62 games. Never reuse development scores as fresh samples."""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP
from math import fsum, isfinite
from statistics import mean, median

from reports.SocialExec_20261220.p60.verify import write
from .run import BATCHES, HERE, POLICY_DIGEST, STUDY, check, p, prev, read, sha256_file
from .verify import CACHE, hashes

KEY = ("batch","game","split","item","seat","other","seed","repeat","pair","opening")
GROUP = {"ct_repeat_a":"ct_repeat","ct_repeat_b":"ct_repeat","ct_dev_a":"ct_dev","ct_dev_b":"ct_dev",
         "ct_focus_1":"ct_focus","ct_focus_2":"ct_focus"}
FIELDS = ("turns","requests","failed","unpriced","physical_tokens","bash","bash_errors","domain_calls",
          "domain_delivered","domain_preview","comparison","forecast","script_reuse","shown","changed",
          "repair","length")


def verified(batch):
    snapshot = read(CACHE / (batch+".json"))
    root = STUDY / batch
    inputs = snapshot["inputs"]
    check(inputs["batch"]==batch and inputs["policy_sha256"]==POLICY_DIGEST and
          all(inputs[k]==h for k,h in hashes(root).items()) and
          inputs["verifier"]==sha256_file(HERE/"verify.py"), "Stale replay. Run verify again")
    index = {r["record_key"]:r for r in p.read_jsonl(root/"episodes.jsonl")}
    check(len(index)==len(snapshot["records"])==2*BATCHES[batch], "Incomplete snapshot")
    for record in snapshot["records"]:
        g = record["game"]
        suffix = {"A":"text_base","SD":"socialexec_domain"}[g["arm"]]
        raw = index[g["pair"]+"::"+suffix]
        check(g["batch"]==batch and raw["primary_score"]==g["score"]
              and g["trace_sha256"]==sha256_file(root / raw["trace"]), "Raw score or trace changed")
    return snapshot


def pair_rows(games,batches):
    index = defaultdict(dict)
    for g in games:
        label = g["batch"],g["pair"]
        check(g["arm"] not in index[label] and g["batch"] in batches, "Duplicate or extra game")
        index[label][g["arm"]] = g
    check(Counter(k[0] for k in index)=={b:BATCHES[b] for b in batches}, "Missing matched condition")
    pairs = []
    for (batch,_),pair in sorted(index.items()):
        check(set(pair)=={"A","SD"}, "Missing method")
        a,s = pair["A"],pair["SD"]
        check(all(a[k]==s[k] for k in KEY) and all(isfinite(r["score"]) for r in (a,s)), "Pairing drift")
        x,y = a["rhs_expected"],s["rhs_expected"]
        check(all((v is not None)==(a["game"]=="rhs") for v in (x,y)), "Missing conditional expectation")
        pairs.append(dict(group=GROUP.get(batch,batch),**{k:a[k] for k in KEY},
                          text=a["score"],r17=s["score"],delta=s["score"]-a["score"],
                          text_expected=x,r17_expected=y,expected_delta=y-x if y is not None else None,
                          text_end=a["termination"],r17_end=s["termination"],
                          text_usd=a["usd"],r17_usd=s["usd"]))
    return pairs


def cluster(row):
    return row["seed"] if row["game"] == "rhs" else row["item"]


def summarize(rows):
    check(rows and len({r["game"] for r in rows})==1, "Empty or mixed benchmark subset")
    clusters = sorted({cluster(r) for r in rows})
    delta = [r["delta"] for r in rows]
    omit = [mean(r["delta"] for r in rows if cluster(r)!=c) for c in clusters] if len(clusters)>1 else []
    out = dict(pairs=len(rows),clusters=len(clusters),text=mean(r["text"] for r in rows),
               r17=mean(r["r17"] for r in rows),delta=mean(delta),median=median(delta),
               wins=sum(x>0 for x in delta),ties=delta.count(0),losses=sum(x<0 for x in delta),
               omit_min=min(omit,default=None),omit_max=max(omit,default=None))
    for k in ("text_expected","r17_expected","expected_delta"):
        out[k] = mean(r[k] for r in rows) if rows[0]["game"]=="rhs" else None
    return out


def groups(pairs):
    """Targeted CT repeats never enter a main estimate. RHS ToM2 balanced over seats by seed."""
    for g in ("ct_repeat","ct_dev","ct_focus","rhs_repeat","rhs_cross","rhs_new","hanabi_dev"):
        sub = [r for r in pairs if r["group"]==g]
        if sub:
            yield g,sub
    complete = [r for r in pairs if r["group"] in ("rhs_repeat","rhs_cross")]
    if len(complete)==12:
        check(len({(r["seat"],r["other"],r["seed"]) for r in complete})==12,
              "Unexpected duplicate in original RHS conditions")
        yield "rhs_balanced",complete
    for other in ("WSLS","ToM2"):
        existing = [r for r in pairs if r["group"] in ("rhs_repeat","rhs_cross") and r["other"]==other]
        if len(existing)==6:
            yield "rhs_original_"+other,existing
            if other=="ToM2":
                fresh = [r for r in pairs if r["group"]=="rhs_new"]
                if len(fresh)==6:
                    yield "rhs_all_ToM2",existing+fresh
                    for seat in ("seeker","hider"):
                        by_seat = [r for r in existing+fresh if r["seat"]==seat]
                        check(len({r["seed"] for r in by_seat})==len(by_seat)==6, "RHS role mix changed")
                        yield "rhs_all_ToM2_"+seat,by_seat


def sensitivity(groups):
    for g,rows in groups:
        for c in sorted({cluster(r) for r in rows}):
            remain = [r for r in rows if cluster(r)!=c]
            if not remain:
                continue
            # Report a single removal. A range computed from the remainder would drop a second cluster.
            remaining = {k:v for k,v in summarize(remain).items() if k not in ("omit_min","omit_max")}
            yield dict(group=g,omitted=c,**remaining)


def accounting(games):
    for b in dict.fromkeys(r["batch"] for r in games):
        for a in ("A","SD"):
            part = [r for r in games if r["batch"]==b and r["arm"]==a]
            yield dict(batch=b,arm=a,episodes=len(part),**{k:sum(r[k] for r in part) for k in FIELDS},
                       usd=fsum(r["usd"] for r in part))


def repeat_paths(records):
    """Keep the selection run out of all estimates, matching complete focal action sequences for diagnosis."""
    def previous(name):
        with (prev.HERE / "SD2" / (name+".csv")).open(encoding="utf-8-sig",newline="") as s:
            return list(csv.DictReader(s))
    def key(r):
        return (r["item"],r["seat"],r["other"],int(r["seed"]),r["arm"])
    scores = {key(g):g for g in previous("games")}
    prior = defaultdict(list)
    for step in previous("decisions"):
        prior[key(step)].append(json.loads(step["submitted"]))
    for rec in records:
        g = rec["game"]
        if GROUP.get(g["batch"],g["batch"]) not in ("ct_repeat","ct_focus","rhs_repeat"):
            continue
        ref = scores[key(g)]
        check(ref["pair"]==g["pair"] and ref["opening"]==g["opening"], "Different repeat condition")
        now = [json.loads(step["submitted"]) for step in rec["decisions"]]
        then = prior[key(g)]
        first_difference = next((i for i,(a,b) in enumerate(zip(then,now),1) if a!=b),None)
        if not first_difference and len(now)!=len(then):
            first_difference = min(len(now),len(then))+1
        yield dict(batch=g["batch"],item=g["item"],seat=g["seat"],other=g["other"],arm=g["arm"],
                   seed=g["seed"],p61=float(ref["score"]),p62=g["score"],change=g["score"]-float(ref["score"]),
                   same_first=then[0]==now[0],same_sequence=now==then,first_difference=first_difference,
                   previous_length=len(then),current_length=len(now))


def display(value):
    return str(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def report(batches):
    snapshots = [verified(b) for b in batches]
    records = [r for s in snapshots for r in s["records"]]
    games = [r["game"] for r in records]
    pairs = pair_rows(games,batches)
    grouped = list(groups(pairs))
    summary = [dict(group=g,**summarize(rows)) for g,rows in grouped]
    for row in summary:
        print(row["group"],row["pairs"],"A",display(row["text"]),"R17",display(row["r17"]),
              "delta",display(row["delta"]),"W/T/L",row["wins"],row["ties"],row["losses"],
              "expected delta",display(row["expected_delta"]) if row["expected_delta"] is not None else "-")
    print(len(games),"games",sum(g["requests"] for g in games),"requests",
          round(fsum(g["usd"] for g in games),6),"accounted USD",sum(g["unpriced"] for g in games),"unpriced")
    return games,pairs,records,grouped,summary,[s["inputs"] for s in snapshots]


def export():
    games,pairs,records,grouped,summary,inputs = report(list(BATCHES))
    splits = []
    for g,rows in grouped:
        for axis in ("seat","other","seed" if rows[0]["game"]=="rhs" else "item"):
            for name in sorted({r[axis] for r in rows}):
                sub = [r for r in rows if r[axis]==name]
                splits.append(dict(group=g,axis=axis,value=name,**summarize(sub)))
    steps = [s for r in records for s in r["decisions"]]
    tables = dict(summary=summary,pairs=pairs,games=games,decisions=steps,repeats=list(repeat_paths(records)),
                  groups=splits,omit=list(sensitivity(grouped)),ledger=list(accounting(games)),inputs=inputs)
    reviews = [s for s in steps if s["trigger"]]
    if reviews:
        tables["reviews"] = reviews
    for g,table in (("ct","ct_plans"),("rhs","rhs_patterns"),("hanabi","hanabi_team")):
        rows = [r for r in records if r["game"]["game"] == g]
        tables[g+"_audit"] = [s for r in rows for s in r["detail"]]
        tables[table] = [s for r in rows for s in r["extra"]]
    check(len(games)==96 and len(pairs)==48 and len(grouped)==13 and
          len(steps)==sum(len(tables[g+"_audit"]) for g in ("ct","rhs","hanabi")), "Coverage incomplete")
    for name,rows in tables.items():
        write(HERE/(name+".csv"),rows)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--inspect",nargs="+",choices=list(BATCHES),help="Print partial diagnostics only")
    selected = cli.parse_args().inspect
    if selected:
        report(selected)
    else:
        export()
