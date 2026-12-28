"""Join immutable predictions with separately replayed native returns. No network."""
import argparse
from collections import defaultdict
from csv import DictWriter
from statistics import fmean
from socialrsi.experiments.socialexec_study.statistics import clustered
from ..ct_compare.inputs import old,panel
from ..ct_compare.playout import route as previous_branch
from .inputs import HERE, TAGS, ARMS, prior, downside, load, read, require, sha, dump
from .study import route
from .playout import path


def export(name,rows):
    with (HERE/(name+".csv")).open("w",encoding="utf8",newline="") as fp:
        writer=DictWriter(fp,fieldnames=list(dict.fromkeys(k for r in rows for k in r)),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def trace(key,move,obs,case,archive):
    new=load(path(key,move))
    saved=new["trace"]
    first=saved["turns"][0]
    require(first["move"]==move and first["visible_sha"]==sha(dump(obs))
            and saved["pair"]==case["pair_key"] and saved["opening"]==case["opening_sha256"],"trajectory mismatch")
    if archive:
        original=previous_branch(key,move)
        if not original.exists():
            original=prior.ROOT/"branches"/key/original.name
        require(new==load(original),"historical native trajectory changed")
    return saved


def realized(candidate,trace,elapsed):
    """Post-run diagnostic only. Compare both outcomes from the same decision point."""
    net=trace["score"]+elapsed
    actual=trace["turns"][0]["actual"]
    if candidate["failure_net"] is None or actual==1:
        require(len(trace["turns"])==1 and net==candidate["success_net"],"immediate return mismatch")
        return ("fixed" if candidate["failure_net"] is None else "accepted"),None
    require(actual==0,"missing offer outcome")
    extra=net-candidate["failure_net"]
    if len(trace["turns"])==1:
        require(extra==0,"immediate failure return mismatch")
        return "ended",extra
    return "continued",extra


def detail(tag,cases,offline):
    packets=read(tag)
    for key,(case,_) in cases.items():
        row=dict(sample=tag,key=key,opening=case["opening_sha256"],seat=case["evaluated_seat"])
        if key not in packets:
            if "scope" in tag:
                continue
            record=old("program",key)
            require(not record["turns"],"missing opening")
            row["status"]="idle"
            for arm in ("program","draft","conservative")+(() if offline else ARMS):
                row[arm]=record["score"]
                row[arm+"_choice"]="none"
            yield row
            continue
        item=packets[key]
        status=item["status"]
        payload=item["request"]
        obs=dict(state=payload["view"],history=payload["history"])
        row["status"]=status
        scores={}
        for name in ("program","draft"):
            move=payload[name]["move"]
            tr=trace(key,move,obs,case,tag!="fresh")
            scores[name]=(tr["score"],tr["turns"][0]["actual"])
            if status in ("pass","review"):
                row[name+"_reply"],row[name+"_after_failure"]=realized(
                    payload[name],tr,payload["view"]["actions_elapsed"])
            row[name+"_move"]=dump(move)
            row[name+"_p"]=payload[name]["p"]
        cmp=item["comparison"] or {}
        row.update(margin=cmp.get("delta"),p_at_tie=cmp.get("p_at_tie"))
        original="program" if status=="same" else "draft"
        choices=dict(program="program",draft=original,
                     conservative="program" if status=="review" else original)
        if not offline:
            for arm in ARMS:
                choices[arm]=original
                if status=="review":
                    result=load(route(tag,key,arm))
                    name=result["choice"]
                    require(result["input_sha"]==sha(dump(item)) and result["move"]==payload[name]["move"]
                            and result["tag"]==tag and result["key"]==key and result["arm"]==arm,"wrong review")
                    choices[arm]=name
                    row[arm+"_updated_p"]=result["p"]
                    row[arm+"_now_above"]=None
                    if name=="draft" and payload["draft"]["failure_net"] is not None:
                        later=downside.compare(payload["program"],dict(payload["draft"],p=result["p"]))
                        row[arm+"_now_above"]=later["improves"] if later else None
        for arm,name in choices.items():
            score,event=scores[name]
            row[arm]=score
            row[arm+"_choice"]=name
            row[arm+"_actual"]=event
        yield row


def summaries(label,rows,offline):
    group=defaultdict(list)
    for r in rows:
        group[(r["opening"],r["key"])].append(r)
    require(len(group)==(16 if "scope" in label else 68),"condition count")
    draws=len(rows)//len(group)
    require(all(len(v)==draws for v in group.values()),"unbalanced replicate panel")
    names=("draft","conservative")+(() if offline else ARMS)
    for arm in names:
        by_arm=[]
        ref_names=["program"]
        if arm!="draft":
            ref_names.append("draft")
        if arm in ARMS:
            ref_names.append("conservative")
        if arm=="threshold":
            ref_names.append("plain")
        for ref in ref_names:
            deltas=[(op,fmean(x[arm]-x[ref] for x in items)) for (op,_),items in group.items()]
            stats=clustered(deltas)
            low,high=stats["bootstrap95"]
            by_arm.append(dict(sample=label,draws=draws,arm=arm,ref=ref,mean=fmean(r[arm] for r in rows),
                               ref_mean=fmean(r[ref] for r in rows),n=len(group),boards=stats["openings"],
                               condition_delta=fmean(z for _,z in deltas),board_delta=stats["mean"],low=low,high=high,
                               wins=sum(z>0 for _,z in deltas),ties=sum(z==0 for _,z in deltas),
                               losses=sum(z<0 for _,z in deltas),min_omit=min(stats["leave_one_out"].values()),
                               max_omit=max(stats["leave_one_out"].values())))
        flips=[r for r in rows if r[arm+"_choice"]=="draft"]
        trigger=[r for r in rows if r["status"]=="review"]
        keep=[r for r in trigger if r[arm+"_choice"]=="draft"]
        gain=sum(max(0,r[arm]-r["program"]) for r in rows)
        loss=sum(max(0,r["program"]-r[arm]) for r in rows)
        require(gain-loss==sum(r[arm]-r["program"] for r in rows),"gain decomposition")
        # Restrict forecast diagnostics to the same preselected review opportunities.
        # The actual event is conditional on the action played by each arm.
        field=arm+"_updated_p" if arm in ARMS else ("program_p" if arm=="conservative" else "draft_p")
        events=[r for r in trigger if r[arm+"_actual"] is not None]
        errors=[(r[field]-r[arm+"_actual"])**2 for r in events if r[field] is not None]
        usage=dict(sample=label,draws=draws,arm=arm,triggered=len(trigger),kept=len(keep),
                   kept_gain=sum(max(0,r["draft"]-r["program"]) for r in keep),
                   kept_loss=sum(max(0,r["program"]-r["draft"]) for r in keep),
                   applicable_at_review=len(events),reported_at_review=len(errors),
                   brier_at_review=fmean(errors) if errors else None,
                   changes=len(flips),better=sum(r[arm]>r["program"] for r in flips),
                   worse=sum(r[arm]<r["program"] for r in flips),
                   worse_fraction=fmean(r[arm]<r["program"] for r in flips) if flips else None,
                   gain=gain,loss=loss)
        yield usage,by_arm


def main(fresh,offline):
    cases=panel()
    subsets={t:list(detail(t,cases,offline)) for t in (("fresh",) if fresh else TAGS)}
    label="fresh" if fresh else "archive"
    if offline:
        label+="_offline"
    records=[r for rs in subsets.values() for r in rs]
    export(label+"_games",records)
    if not fresh:
        for t in ("value_primary","value_scope"):
            subsets[t+"_both"]=subsets[t]+subsets[t+"_repeat"]
    changes,effects=[],[]
    for t,rows in subsets.items():
        for stats,contrasts in summaries(t,rows,offline):
            changes.append(stats)
            effects.extend(contrasts)
        print(t,{r["arm"]:round(r["mean"],3) for r in effects if r["sample"]==t and r["ref"]=="program"})
    export(label+"_changes",changes)
    export(label+"_effects",effects)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--offline",action="store_true")
    p.add_argument("--fresh",action="store_true")
    args=p.parse_args()
    main(args.fresh,args.offline)
