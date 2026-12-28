"""Read-only evaluation of matched opening interventions and attribution of losses."""
import argparse
from collections import defaultdict
from contextlib import closing
from csv import DictWriter
from decimal import Decimal
import json
from statistics import fmean

from socialrsi.experiments.socialexec_loop import ledger
from socialrsi.experiments.socialexec_main import budget
from socialrsi.experiments.socialexec_study.statistics import clustered
from ..shadow import runner
from .inputs import panel, old, cohort
from .playout import choices, route
from .study import ARMS, HERE, ROOT, Meter, load, dump, require
from .reconcile import validate_totals


def export(name,rows):
    with (HERE/(name+".csv")).open("w",encoding="utf8",newline="") as f:
        w = DictWriter(f,fieldnames=list(dict.fromkeys(k for r in rows for k in r)),lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def compare(group,rows,a,b):
    diff = [r[a]-r[b] for r in rows]
    s = clustered([(r["opening"],d) for r,d in zip(rows,diff,strict=True)])
    low,high = s["bootstrap95"] or (None,None)
    omit = [x for x in s["leave_one_out"].values() if x is not None]
    return dict(sample=group,arm=a,ref=b,n=len(rows),boards=s["openings"],mean=fmean(r[a] for r in rows),
                ref_mean=fmean(r[b] for r in rows),delta=fmean(diff),board_delta=s["mean"],low=low,high=high,
                wins=sum(x>0 for x in diff),ties=diff.count(0),losses=sum(x<0 for x in diff),
                changed=sum(r[a+"_move"]!=r[b+"_move"] for r in rows),
                omit_min=min(omit,default=None),omit_max=max(omit,default=None))


def losses(group,rows,arm):
    arr = [(r["draft"]-r["program"],r[arm]-r["program"]) for r in rows]
    benefit = sum(max(0,x) for x,y in arr)
    harm = sum(max(0,-x) for x,y in arr)
    kept = sum(min(max(0,x),max(0,y)) for x,y in arr)
    recovered = sum(max(0,-x)-min(max(0,-x),max(0,-y)) for x,y in arr)
    extra_harm = sum(max(0,-y)-min(max(0,-x),max(0,-y)) for x,y in arr)
    extra_benefit = sum(max(0,y)-min(max(0,x),max(0,y)) for x,y in arr)
    require(sum(y-x for x,y in arr)==recovered+kept-benefit+extra_benefit-extra_harm,"loss accounting")
    return dict(sample=group,arm=arm,n=len(rows),old_losses=harm,recovered=recovered,old_gains=benefit,
                retained=kept,lost_gains=benefit-kept,added_losses=extra_harm,added_gains=extra_benefit,
                gross=sum(y for x,y in arr),gain_cases=sum(y>0 for x,y in arr),
                loss_cases=sum(y<0 for x,y in arr),unchanged=sum(y==0 for x,y in arr))


def detail(tag,arms):
    packets = cohort("primary" if tag=="live" else tag)
    groups = choices(tag,arms)
    rows = []
    for key,(case,original) in panel().items():
        if tag in ("scope","live") and key not in groups:
            continue
        reference = old("program",key)
        row = dict(key=key,opening=reference["opening"],seat=case["evaluated_seat"],
                   origin="scope" if tag=="scope" else original,eligible=key in groups)
        if not row["eligible"]:
            require(not reference["turns"],"missed a decision")
            for arm in ("program","draft",*arms):
                row[arm],row[arm+"_move"] = reference["score"],None
        else:
            packet = packets[key]
            for arm,move in groups[key].items():
                record = load(route(key,move))
                trace = record["trace"]
                first = trace["turns"][0]
                require(first["move"]==move and first["visible_sha"]==reference["turns"][0]["visible_sha"]
                        and trace["pair"]==case["pair_key"] and record["initial"]==reference["initial"],"bad branch")
                row[arm] = trace["score"]
                row[arm+"_move"] = dump(move)
                row[arm+"_event"] = first["actual"]
                if arm in arms:
                    decision = load(ROOT/"choices"/tag/arm/(key+".json"))
                    row[arm+"_n"] = len(decision["attempts"])
                    row[arm+"_p"] = decision["p"]
                    row[arm+"_outside"] = int(move not in (packet["data"]["program"]["move"],
                                                            packet["data"]["draft"]["move"]))
                    if tag=="live":
                        row["calls_to_tool"] = sum(t.get("tool")=="CompareActions" for t in decision["attempts"])
                        row["received_evidence"] = int(bool(decision["receipts"]))
                        row["auto"] = decision["auto"]
                        row["changed_file"] = decision["changed_file"]
        row["disagreed"] = row["draft_move"]!=row["program_move"]
        rows.append(row)
    return rows


def summarize(tag,arms):
    rows = detail(tag,arms)
    require(len(rows)=={"primary":68,"scope":16,"live":13}[tag],"not all cases scored")
    checks,changes = [],[]
    subsets = {tag:rows}
    if tag=="primary":
        subsets.update(divergent=[r for r in rows if r["disagreed"]],
                       agreed=[r for r in rows if r["eligible"] and not r["disagreed"]])
        require((len(subsets["divergent"]),len(subsets["agreed"]))==(13,54),"wrong groups")
    for g,section in subsets.items():
        for arm in ("draft",*arms):
            changes.append(losses(g,section,arm))
            for ref in ("program","draft",*arms):
                if ref==arm:
                    break
                checks.append(compare(g,section,arm,ref))
        if "computed" in arms and "ordinary" in arms:
            checks.extend(compare(g,section,arm,"ordinary") for arm in ("computed","hint"))
    export(tag+"_games",rows)
    export(tag+"_effects",checks)
    export(tag+"_losses",changes)
    print(tag,"means",{a:round(fmean(r[a] for r in rows),3) for a in ("program","draft",*arms)})
    for r in checks:
        if r["sample"]==tag and (r["ref"]=="draft" or r["arm"]=="computed" and r["ref"]=="hint"):
            print(r["arm"],r["ref"],*[r[k] for k in ("board_delta","low","high","wins","ties","losses")])


def billing(final):
    with closing(ledger.open_db(Meter.site,True)) as db:
        table = defaultdict(list)
        rows = list(db.execute("SELECT scenario,turn,body,ni,no,reason,usd,model FROM req WHERE state='ok'"))
        for r in rows:
            body = json.loads(r["body"])
            require("temperature" not in body and body["reasoning_effort"]=="low" and
                    body["max_tokens"]==32768,"unexpected model parameters")
            bits = r["scenario"].split("/")
            group = bits[0] if bits[0]=="evaluator" else "/".join(bits[:2])
            table[group].append(r)
        results = []
        for group,items in [*sorted(table.items()),("returned",rows)]:
            results.append(dict(group=group,requests=len(items),ni=sum(r["ni"] for r in items),
                                no=sum(r["no"] for r in items),reason=sum(r["reason"] or 0 for r in items),
                                usd=str(sum(Decimal(r["usd"]) for r in items))))
        stats = budget.status(db)
        require(max(stats["peak_guard"],stats["protected"])<=Meter.ceiling_usd,"cap")
        print(results[-1])
        if final:
            require(runner.pinned(db,"closed") and not set(stats["states"])-{"ok","limit","denied","unresolved_held"},
                    "journal not sealed")
            delta = runner.pinned(db,"provider_delta")
            last,info,_ = validate_totals(db,delta)
            pinned = runner.pinned(db,"ct_reconciled/"+str(last))
            require(pinned and pinned["provider"]==delta,"final aggregate not verified")
            if info["interrupted_ids"]:
                results.append(dict(group="lost_replies",**info["missing"]))
            results.append(dict(group="total",**delta))
            print("provider delta",delta)
        export("billing",results)


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--tag",choices=("primary","scope","live"),default="primary")
    p.add_argument("--arms",nargs="+",default=list(ARMS))
    p.add_argument("--final",action="store_true")
    args = p.parse_args()
    summarize(args.tag,args.arms)
    billing(args.final)
