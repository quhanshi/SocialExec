"""Evaluate estimates against both verified native branches. This file never sends prompts."""
import argparse
from collections import defaultdict
from csv import DictWriter
from math import isclose
from statistics import fmean

from socialrsi.experiments.socialexec_main import downside
from socialrsi.experiments.socialexec_study.statistics import clustered
from ..ct_downside import score as old
from .pairs import HERE, NAMES, ORDERS, SOURCES, dump, frozen, load, native, read, require
from .study import route

BASE = ("separate","program_only")
BLIND = (*ORDERS,"average")


def export(name,rows):
    with (HERE/(name+".csv")).open("w",encoding="utf8",newline="") as fp:
        writer=DictWriter(fp,fieldnames=list(dict.fromkeys(k for r in rows for k in r)),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def common_probabilities():
    # These are the already frozen program estimates, not the model's original own predictions.
    alt={}
    for r in native.rows(HERE.parent/"ct_expected_value/stress_choices.csv"):
        item=(r["key"],r["move"])
        value=float(r["program_p_for_proposed"])
        require(alt.setdefault(item,value)==value,"inconsistent reference estimate")
    for r in native.rows(old.HERE/"fresh_sensitivity.csv"):
        k=r["key"]
        item=(k,dump(read("fresh")[k]["request"]["draft"]["move"]))
        value=float(r["program_p_for_draft"])
        require(alt.setdefault(item,value)==value,"reference estimate changed")
    return alt


def mean_pair(left,right):
    require(len(left)==len(right)==2 and all((x is None)==(y is None) for x,y in zip(left,right)),
            "different event applicability")
    return [None if x is None else (x+y)/2 for x,y in zip(left,right)]


def probabilities(req,alt,pair,offline,locate=route):
    known=[req[n]["failure_net"] is None for n in NAMES]
    own=[None if certain else req[n]["p"] for n,certain in zip(NAMES,known)]
    program=[own[0],None if known[1] else alt[pair["key"],dump(req["draft"]["move"])]]
    out=dict(separate=own,program_only=program)
    if not offline:
        for order in ORDERS:
            result=load(locate(pair,order))
            require(result["uid"]==pair["uid"] and result["order"]==order,"wrong reply")
            out[order]=result["forecasts"]
        out["average"]=mean_pair(out["first"],out["swap"])
    return out


def choose(req,probs):
    candidates=[]
    for name,p in zip(NAMES,probs,strict=True):
        c=req[name]
        fixed=c["failure_net"] is None
        require((fixed and p is None) or (not fixed and native.decision.probability(p)),"bad forecast")
        candidates.append(dict(c,p=1 if fixed else p))
    contrast=downside.compare(*candidates)
    require(contrast is not None,"unavailable scenario")
    return contrast["delta"],"draft" if contrast["improves"] else "program"


def metrics(probs,events):
    require(len(probs)==len(events)==2 and
            all((p is None)==(y is None) for p,y in zip(probs,events)),"improper event coverage")
    errors=[(p-y)**2 for p,y in zip(probs,events) if y is not None]
    rank=None
    if len(errors)==2 and events[0]!=events[1]:
        gap=(events[0]-events[1])*(probs[0]-probs[1])
        rank="tie" if abs(gap)<1e-8 else ("right" if gap>0 else "wrong")
    return len(errors),fmean(errors),rank


def evaluate(tag,cases,lookup,alt,offline,locate=route):
    packets=read(tag)
    arms=BASE if offline else BASE+BLIND
    for item in old.detail(tag,cases,False):
        key=item["key"]
        row={k:item[k] for k in ("sample","key","opening","seat","status","program","draft",
                                  "conservative","plain","threshold")}
        if (tag,key) not in lookup:
            require(item["status"] in ("idle","same") and row["draft"]==row["program"],"unmatched choice")
            row.update({arm:row["program"] for arm in arms})
            yield row
            continue
        pair=lookup[tag,key]
        req=packets[key]["request"]
        row.update(uid=pair["uid"],draft_first=pair["flip"])
        for name in NAMES:
            for suffix in ("_move","_actual","_reply","_after_failure"):
                row[name+suffix]=item[name+suffix]
        events=[row[n+"_actual"] for n in NAMES]
        for arm,ps in probabilities(req,alt,pair,offline,locate).items():
            delta,name=choose(req,ps)
            if arm=="separate":
                require(isclose(delta,item["margin"],abs_tol=1e-8) and name==item["conservative_choice"],
                        "original screening was not reproduced")
            n,error,order=metrics(ps,events)
            row["events"]=n
            row[arm]=row[name]
            row[arm+"_choice"]=name
            row[arm+"_margin"]=delta
            row[arm+"_brier"]=error
            row[arm+"_rank"]=order
            for who,p in zip(NAMES,ps):
                row[arm+"_"+who+"_p"]=p
        if not offline:
            row["switch"]=row["first_choice"]!=row["swap_choice"]
            row["score_changed"]=row["first"]!=row["swap"]
        yield row


def forecasts(label,arm,pairs):
    eligible=[r for r in pairs if r.get("uid")]
    errors=[r[arm+"_brier"] for r in eligible]
    orders=[r[arm+"_rank"] for r in eligible]
    return dict(sample=label,arm=arm,pairs=len(eligible),events=sum(r["events"] for r in eligible),
                pair_brier=fmean(errors),event_brier=fmean(r[arm+"_brier"] for r in eligible for _ in range(r["events"])),
                rank_right=orders.count("right"),rank_tie=orders.count("tie"),rank_wrong=orders.count("wrong"))


def stability(label,rows):
    selected=[r for r in rows if r.get("uid")]
    # Match by actual action before differencing. The first column of one order
    # contains the same action as the second column of the other order.
    shifts=[]
    first_slot=0
    for r in selected:
        for name in NAMES:
            a,b=(r[order+"_"+name+"_p"] for order in ORDERS)
            if a is not None:
                displayed_first=(name=="draft")==r["draft_first"]
                shifts.append((a-b) if displayed_first else (b-a))
        for order in ORDERS:
            displayed_first=r["draft_first"] if order=="first" else not r["draft_first"]
            first_slot+=int((r[order+"_choice"]=="draft")==displayed_first)
    return dict(sample=label,pairs=len(selected),events=len(shifts),
                mean_absolute_shift=fmean(map(abs,shifts)),mean_first_minus_second=fmean(shifts),
                chose_first=first_slot,total_choices=2*len(selected),
                switch=sum(r["switch"] for r in selected),score_changed=sum(r["score_changed"] for r in selected),
                both_draft=sum(r["first_choice"]==r["swap_choice"]=="draft" for r in selected),
                both_program=sum(r["first_choice"]==r["swap_choice"]=="program" for r in selected))


def consequence(label,arm,rows):
    changes=[r for r in rows if r.get(arm+"_choice")=="draft"]
    d=[r[arm]-r["program"] for r in changes]
    return dict(sample=label,arm=arm,mean=fmean(r[arm] for r in rows),changes=len(changes),
                better=sum(v>0 for v in d),worse=sum(v<0 for v in d),
                worse_fraction=fmean(v<0 for v in d) if d else None,
                gain=sum(max(0,v) for v in d),loss=sum(max(0,-v) for v in d))


def effect(label,arm,ref,rows):
    groups=defaultdict(list)
    for r in rows:
        groups[(r["opening"],r["key"])].append(r[arm]-r[ref])
    require(len(groups)==(16 if "scope" in label else 68) and
            all(len(v)==len(rows)//len(groups) for v in groups.values()),"panel coverage")
    diffs=[(op,fmean(v)) for (op,_),v in groups.items()]
    ci=clustered(diffs)
    return dict(sample=label,arm=arm,ref=ref,conditions=len(diffs),boards=ci["openings"],
                mean=fmean(r[arm] for r in rows),ref_mean=fmean(r[ref] for r in rows),
                condition_delta=fmean(y for _,y in diffs),board_delta=ci["mean"],
                low=ci["bootstrap95"][0],high=ci["bootstrap95"][1],
                wins=sum(y>0 for _,y in diffs),ties=sum(y==0 for _,y in diffs),losses=sum(y<0 for _,y in diffs),
                omit_min=min(ci["leave_one_out"].values()),omit_max=max(ci["leave_one_out"].values()))


def run(offline=False,main_only=False,amd=False):
    pairs,index=frozen()
    lookup={p["uid"]:p for p in pairs}
    refs={k:lookup[v] for k,v in index.items()}
    cases,alt=old.panel(),common_probabilities()
    labels=SOURCES[:1] if main_only else SOURCES
    if amd:
        from .amd import route as locate
        require(main_only and not offline,"AMD uses the same 19 main pairs only")
    else:
        locate=route
    panels={t:list(evaluate(t,cases,refs,alt,offline,locate)) for t in labels}
    stages="offline" if offline else "results"
    prefix=("amd_" if amd else "")+("main_" if main_only else "")+stages+"_"
    records=[r for group in panels.values() for r in group]
    export(prefix+"games",records)
    unique={}
    for row in records:
        if "uid" in row:
            prev=unique.setdefault(row["uid"],row)
            require(all(prev[k]==row[k] for k in ("opening","seat","program","draft","program_actual","draft_actual")),
                    "same pair changed outcome")
    require(len(unique)==(19 if main_only else 46),"unpaired estimates")
    if not main_only:
        for t in ("value_primary","value_scope"):
            panels[t+"_both"]=panels[t]+panels[t+"_repeat"]
    methods=BASE if offline else BASE+BLIND
    tables,diagnostics,contrasts=[],[],[]
    for t,group in panels.items():
        for arm in methods:
            tables.append(consequence(t,arm,group))
            diagnostics.append(forecasts(t,arm,group))
            if arm in BLIND or offline:
                for base in ("separate","program","draft"):
                    if base!=arm:
                        contrasts.append(effect(t,arm,base,group))
        print(t,"means",{k:round(fmean(r[k] for r in group),3) for k in ("program","draft",*methods)})
    if not main_only:
        for arm in methods:
            # Same physical candidates can carry different self-estimates. Do not arbitrarily pool those.
            if arm!="separate":
                diagnostics.append(forecasts("unique",arm,list(unique.values())))
    export(prefix+"summary",tables)
    export(prefix+"forecasts",diagnostics)
    export(prefix+"effects",contrasts)
    if not offline:
        checks=[stability(t,group) for t,group in panels.items()]
        if not main_only:
            checks.append(stability("unique",list(unique.values())))
        export(prefix+"stability",checks)


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--offline",action="store_true")
    cli.add_argument("--main-only",action="store_true")
    cli.add_argument("--amd",action="store_true")
    opts=cli.parse_args()
    run(opts.offline,opts.main_only,opts.amd)
