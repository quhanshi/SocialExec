"""Aggregate by exact matched condition, bootstrap by deck. Never re-score an invalid output."""
import csv
from collections import defaultdict
from statistics import fmean

from socialrsi.experiments.socialexec_study.statistics import clustered
from .study import HERE, MAIN, require
from .audit import save
from .finish import AMD_IDS, GW_IDS

PURE = (*MAIN, "sibling", "manual")


def load(rows, arms):
    table = defaultdict(dict)
    for r in rows:
        k,a = r["id"],r["method"]
        require(a in arms and a not in table[k],"duplicate result or wrong method")
        table[k][a] = dict(r,score=float(r["score"]) if r["score"]!="" else None)
    for k,d in table.items():
        require(set(d)==set(arms),"incomplete arms")
        require(len({tuple(r[t] for t in ("seat","partner","deck")) for r in d.values()})==1,
                "not paired")
    return table


def compare(group,pairs,x,y,metric="score"):
    values,lower,upper = [],[],[]
    for left,right in pairs:
        require(all(left[k]==right[k] for k in ("id","seat","deck","partner")), "mismatched pair")
        l,r = left["score"],right["score"]
        lower.append((0 if l is None else l)-(25 if r is None else r))
        upper.append((25 if l is None else l)-(0 if r is None else r))
        if l is None or r is None:
            continue
        values.append((left["deck"],float(left[metric]),float(right[metric])))
    effects = [(deck,a-b) for deck,a,b in values]
    agg = clustered(effects)
    ci = agg["bootstrap95"] or (None,None)
    by_deck={d for d,_ in effects}
    omit=[fmean(v for d,v in effects if d!=omitted) for omitted in by_deck] if len(by_deck)>1 else [None]
    return dict(group=group,metric=metric,left=x,right=y,planned=len(pairs),paired=len(effects),
                decks=agg["openings"],mean_left=fmean(a for _,a,_ in values),
                mean_right=fmean(b for _,_,b in values),delta=fmean(d for _,d in effects),
                deck_delta=agg["mean"],deck_ci_low=ci[0],deck_ci_high=ci[1],
                win=sum(d>0 for _,d in effects),tie=sum(d==0 for _,d in effects),loss=sum(d<0 for _,d in effects),
                worst_full=fmean(lower) if metric=="score" else None,
                best_full=fmean(upper) if metric=="score" else None,
                leave_one_deck_min=min(omit),leave_one_deck_max=max(omit),
                same_sequence=sum(a["score"] is not None and b["score"] is not None
                                  and a["moves_sha256"]==b["moves_sha256"] for a,b in pairs))


def summarize(group,table,arms):
    common = {k for k,d in table.items() if all(r["score"] is not None for r in d.values())}
    summary = []
    for method in arms:
        ok = [d[method] for d in table.values() if d[method]["score"] is not None]
        same = [table[k][method] for k in sorted(common)]
        fields = ("turns","consultations","calls","program","overrides","installs","lost",
                  "plays","success","discards","marked","playable","marked_playable","critical","obsolete",
                  "hints","enabling","partner_succeeded")
        summary.append(dict(group=group,method=method,planned=len(table),scored=len(ok),
                            mean_available=fmean(r["score"] for r in ok),common=len(common),
                            mean_common=fmean(r["score"] for r in same),
                            **{f:sum(int(r[f]) for r in same) for f in fields}))
    return summary


def analyze():
    def read(name):
        with (HERE/(name+".csv")).open(encoding="utf-8-sig",newline="") as f:
            return list(csv.DictReader(f))
    pure = load(read("pure"),PURE)
    require(len(pure)==48,"missing pure games")
    # Choose sources by whole block. Reject any duplicate route for the same condition.
    groups = dict(pure=pure)
    live = {}
    for route in ("galaxy","amd"):
        records = []
        for i in range(1,5):
            name=f"{route}{i}"
            if (HERE/(name+".csv")).exists():
                block = read(name)
                expected=sorted(pure)[12*(i-1):12*i] if i!=4 else (AMD_IDS if route=="amd" else GW_IDS)
                require(len(block)==len(MAIN)*len(expected) and {r["id"] for r in block}==set(expected),
                        "wrong block after provider switch")
                records.extend(block)
        if records:
            table = load(records,MAIN)
            require(not set(live).intersection(table),"duplicate provider")
            groups[route] = table
            live.update(table)
    if "galaxy" in groups and len(groups["galaxy"])>36:
        groups["galaxy_initial"]={k:d for k,d in groups["galaxy"].items() if k not in GW_IDS}
    if len(live)==len(pure):
        groups["live"] = live
    totals,comparisons,auto = [],[],[]
    for group,table in groups.items():
        arms = PURE if group=="pure" else MAIN
        totals.extend(summarize(group,table,arms))
        comparisons_to_run = [("v4",m) for m in arms if m!="v4"]+[("free","split"),("split","H")]
        if group=="pure":
            comparisons_to_run += [("sibling","manual"),("sibling","split"),("sibling","free")]
        for x,y in comparisons_to_run:
            pairs = [(table[k][x],table[k][y]) for k in sorted(table)]
            comparisons.append(compare(group,pairs,x,y))
        if group!="pure":
            for m in MAIN:
                pairs = [(table[k][m],pure[k][m]) for k in sorted(table)]
                auto.append(compare(group,pairs,m+"+H-controller",m+"-program"))
    save("totals",totals)
    save("paired",comparisons)
    if auto:
        save("controller",auto)
    for row in comparisons:
        if row["left"]=="v4" or row["right"]=="manual":
            print(row["group"],row["left"],"-",row["right"],row["paired"],
                  [round(row[f],3) for f in ("delta","deck_delta","deck_ci_low","deck_ci_high")],
                  "w/t/l",row["win"],row["tie"],row["loss"],"equal trajectories",row["same_sequence"])


if __name__=="__main__":
    analyze()
