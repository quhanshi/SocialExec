"""Audit saved matched draws and distinguish random variation from different openings."""
import argparse
from math import sqrt
from pathlib import Path
from statistics import fmean,stdev

from socialrsi.experiments.socialexec_study.statistics import clustered
from socialrsi.experiments.socialexec_main import native
from ..shadow.inputs import cases, load, require
from .experiment import HERE, ROOT, panel
from .resample import CHUNK, seed_for, inputs
from .outcomes import write


def payoff(mine,other,seat):
    return 1 if (mine==other)==(seat=="seeker") else -1


def value(move,p,seat):
    """Expected one-step reward under an already logged forecast. Scoring only."""
    return (1-p)*payoff(move,0,seat)+p*payoff(move,1,seat)


def alignment(decisions,items):
    rows = []
    for (group,key,t),row in decisions.items():
        seat = items[key][0]["evaluated_seat"]
        s = load(ROOT/group/f"{key}-{t}.json")["step"]
        source = "observed" if group=="review" else group
        q = load(ROOT/"draws"/source/f"{key}-{t}"/"0000.json")["original"]["active"]["q"]
        m = s["prediction"]["probability"]
        a,p = int(row["active_action"]),float(row["active_p"])
        b,r = int(row["other_action"]),float(row["candidate_p"])
        chosen = s["move"]["action"]
        rows.append(dict(group=group,key=key,turn=t,changed=int(chosen!=a),role=seat,
                         active_action=a,preview_action=b,submitted=chosen,active_p=p,preview_p=r,
                         model_p=m,truth_for_scoring=q,same_direction=int((p-.5)*(r-.5)>0),
                         active_follows_forecast=int(value(a,p,seat)>=value(b,p,seat)),
                         preview_follows_forecast=int(value(b,r,seat)>=value(a,r,seat)),
                         model_follows_forecast=int(value(chosen,m,seat)>=value(1-chosen,m,seat)),
                         believed_gain=value(chosen,m,seat)-value(a,m,seat),
                         immediate_gain=value(chosen,q,seat)-value(a,q,seat)))
    write("alignment",rows)


def inspect(job,case,draws,decisions):
    group,key,t = job
    refs = inputs(job)
    path = ROOT/"draws"/group/f"{key}-{t}"
    before = sum(s["feedback"][0]["my_payoff"] for s in refs[0]["turns"][:t-1])
    seat = case["evaluated_seat"]
    q,original = None,None
    effects,immediate,matched = [],[],[]
    for start in range(0,draws,CHUNK):
        block = load(path/f"{start:04}.json")
        require((block["key"],block["group"],block["turn"])==(key,group,t) and
                block["point"]==refs[0]["turns"][t-1]["visible_sha"] and
                block["initial"]==refs[0]["initial"] and len(block["rows"])==CHUNK,"wrong checkpoint")
        if not start:
            original = block["original"]
            q = original["active"]["q"]
            require(0<=q<=1 and q==original["once"]["q"],"wrong pre-action probability")
            for side,ref in zip(("active","once"),refs,strict=True):
                saved = ref["turns"][t-1:]
                require(original[side]["my"]==[r["move"]["action"] for r in saved] and
                        original[side]["other"]==[r["actual"] for r in saved] and
                        original[side]["score"]==ref["score"],"original seed failed")
        require(block["original"]==original,"different originals")
        for i,row in enumerate(block["rows"],start):
            a,b = row["active"],row["once"]
            require(row["seed"]==seed_for(key,t,i) and a["other"][0]==b["other"][0] and
                    a["q"]==b["q"]==q and a["first"]==-b["first"],"not a matched pair")
            for arm in ("active","once"):
                r = row[arm]
                require(r["my"][0]==original[arm]["my"][0] and len(r["my"])==len(r["other"])==51-t
                        and set(r["my"]+r["other"])<={0,1},"bad suffix")
                values = [payoff(x,y,seat) for x,y in zip(r["my"],r["other"],strict=True)]
                require(values[0]==r["first"] and before+sum(values)==r["score"],"terminal value drift")
            effects.append(b["score"]-a["score"])
            immediate.append(b["first"]-a["first"])
            if a["other"][0]==original["active"]["other"][0]:
                matched.append(effects[-1])
    expected = sum(p*(payoff(original["once"]["my"][0],x,seat)-payoff(original["active"]["my"][0],x,seat))
                   for x,p in enumerate((1-q,q)))
    same = decisions[group,key,t]
    base = decisions.get(("review",key,t))
    selected = int(same["changed"])
    require(float(same["one_change"])-float(same["active_score"])==refs[1]["score"]-refs[0]["score"],
            "different original trajectory")
    require(all(not r or r["program_choice"]=="keep" for r in (same,base)),"needs a different continuation")
    return dict(group=group,key=key,opening=case["opening_sha256"],turn=t,selected=selected,
                control_selected=int(base["changed"]) if base else None,draws=len(effects),
                original_delta=refs[1]["score"]-refs[0]["score"],expected_immediate=expected,
                sampled_immediate=fmean(immediate),sampled_final=fmean(effects),
                sampled_later=fmean(effects)-fmean(immediate),mc_se=stdev(effects)/sqrt(len(effects)),
                matching_current=len(matched),matching_final=fmean(matched) if matched else None,
                wins=sum(x>0 for x in effects),ties=effects.count(0),losses=sum(x<0 for x in effects))


def install_effect(job,case,decision,n):
    """Hold the submitted action and its feedback fixed."""
    group,key,t = job
    seat = case["evaluated_seat"]
    choice = int(decision["changed"])
    tag = "once" if choice else "active"
    root = Path(group)/f"{key}-{t}"
    ref = load(ROOT/"branches"/root/("switch.json" if choice else "install_next.json"))
    early = sum(r["feedback"][0]["my_payoff"] for r in ref["turns"][:t-1])
    delta,first_diff = [],[]
    for start in range(0,n,CHUNK):
        base = load(ROOT/"draws"/root/f"{start:04}.json")
        alt = load(ROOT/"installs"/root/f"{start:04}.json")
        require(base["point"]==alt["point"] and alt["initial"]==ref["initial"] and
                alt["original"]["installed"]["score"]==ref["score"],"wrong installation comparison")
        for x,y in zip(base["rows"],alt["rows"],strict=True):
            a,b = x[tag],y["installed"]
            require(x["seed"]==y["seed"] and y["selected"]==choice and a["my"][0]==b["my"][0] and
                    a["other"][0]==b["other"][0] and a["q"]==b["q"] and a["first"]==b["first"] and
                    len(b["my"])==len(b["other"])==51-t,"changed action or current observation")
            values = [payoff(u,v,seat) for u,v in zip(b["my"],b["other"],strict=True)]
            require(early+sum(values)==b["score"],"installation score does not add up")
            k = next((i for i,(u,v) in enumerate(zip(a["my"],b["my"])) if u!=v),len(values))
            require(a["other"][:k+1]==b["other"][:k+1],"opponent drift before actions diverge")
            delta.append(b["score"]-a["score"])
            first_diff.append(k<len(values))
    require(len(delta)==n,"incomplete comparison")
    return dict(group=group,key=key,opening=case["opening_sha256"],turn=t,selected=choice,draws=n,
                original_delta=ref["score"]-float(decision["current_only"]),different=sum(first_diff),
                install_delta=fmean(delta),mc_se=stdev(delta)/sqrt(n),
                wins=sum(x>0 for x in delta),ties=delta.count(0),losses=sum(x<0 for x in delta))


def report(rows):
    results = []
    for group in ("observed","replay","all"):
        cohort = [d for d in rows if group=="all" or d["group"]==group]
        for label in ("selected","always_preview","changed_only","extra_review","vs_extra_review"):
            if label in ("extra_review","vs_extra_review") and group!="observed":
                continue
            pts = [d for d in cohort if label!="changed_only" or d["selected"]]
            if not pts:
                continue
            def weight(d):
                if label=="extra_review":
                    return d["control_selected"]
                if label=="vs_extra_review":
                    return d["selected"]-d["control_selected"]
                return 1 if label=="always_preview" else d["selected"]
            def mean(field):
                return fmean(weight(d)*d[field] for d in pts)
            units = [(d["opening"],weight(d)*d["sampled_final"]) for d in pts]
            stats = clustered(units)
            low,high = stats["bootstrap95"] or (None,None)
            results.append(dict(group=group,contrast=label,n=len(pts),openings=stats["openings"],
                                changes=sum(abs(weight(d)) for d in pts),original=mean("original_delta"),
                                expected_immediate=mean("expected_immediate"),sampled_final=mean("sampled_final"),
                                matching_final=(mean("matching_final") if all(d["matching_current"] for d in pts) else None),
                                conditional_mc_se=sqrt(sum((weight(d)*d["mc_se"])**2 for d in pts))/len(pts),
                                opening_delta=stats["mean"],opening_low=low,opening_high=high))
    return results


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--draws",type=int,default=128)
    p.add_argument("--extra",type=int,default=0)
    p.add_argument("--install",action="store_true")
    args = p.parse_args()
    items = cases()
    jobs = panel(items)
    decisions = {(r["group"],r["key"],int(r["turn"])):r for r in native.rows(HERE/"decisions.csv")}
    require(len(decisions)==22,"need complete review control")
    seeds,rows = set(),[]
    for job in jobs:
        group,k,t = job
        r = decisions[job]
        c = decisions.get(("review",k,t))
        n = args.draws+(args.extra if int(r["changed"]) or (c and int(c["changed"])) else 0)
        require(n>=CHUNK and n%CHUNK==0,"incomplete sampling block")
        batch = {seed_for(k,t,i) for i in range(n)}
        require(len(batch)==n and not seeds&batch,"repeated draws")
        seeds |= batch
        rows.append(inspect(job,items[k][0],n,decisions))
    write("paired_draws",rows)
    write("sensitivity",report(rows))
    if args.extra:
        balanced = [inspect(job,items[job[1]][0],args.draws,decisions)
                    if row["draws"]>args.draws else row for job,row in zip(jobs,rows,strict=True)]
        write(f"sensitivity_{args.draws}",report(balanced))
    alignment(decisions,items)
    if args.install:
        installs = [install_effect(job,items[job[1]][0],decisions[job],args.draws) for job in jobs]
        write("installation",installs)
        summaries = []
        for g in ("observed","replay","all"):
            subset = [x for x in installs if g=="all" or g==x["group"]]
            clustered_result = clustered([(d["opening"],d["install_delta"]) for d in subset])
            lo,hi = clustered_result["bootstrap95"] or (None,None)
            summaries.append(dict(group=g,n=len(subset),pairs=sum(d["draws"] for d in subset),
                changed_sequences=sum(d["different"] for d in subset),
                original=fmean(d["original_delta"] for d in subset),
                sampled_final=fmean(d["install_delta"] for d in subset),
                conditional_mc_se=sqrt(sum(d["mc_se"]**2 for d in subset))/len(subset),
                opening_delta=clustered_result["mean"],opening_low=lo,opening_high=hi))
            print(g,"next turn install",fmean(x["install_delta"] for x in subset),
                  "identical",sum(x["draws"]-x["different"] for x in subset),
                  "of",sum(x["draws"] for x in subset))
        write("installation_effects",summaries)
    print("validated pairs",len(seeds),"branches",2*len(seeds))


if __name__=="__main__":
    main()
