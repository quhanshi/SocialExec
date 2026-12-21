"""Summarize the six frozen P39 windows without running code in the guest or calling a model."""
from collections import Counter
import json
from statistics import median

from reports.SocialExec_20261220.audit import csv_report
from .analyze import ALIAS, HERE, ROSTER, SEEDS, analyze, check, prior, read, run_dir, verified, counts

PAIRED = (prior.ALIAS,ALIAS)


def tools(seed,arm,root):
    rows=[]
    for case,trace in verified(root).items():
        for t in trace["turns"]:
            audit=t["audit"]
            events=[e for e in audit["bash_audit"] if not e.get("scheduled_check")]
            for e,kind in zip(events,audit["bash_summary"]["classifications"],strict=True):
                cmd=e["command"]
                trial=e.get("trial_event")
                if trial=="promote":
                    change="adopt"
                elif trial=="stage":
                    change="trial" if "trial.py" in e["changed"] else "same_trial"
                elif e.get("forecast"):
                    change="primary" if "auto.py" in e["changed"] else "same_primary"
                elif any(x in e["deleted"] for x in ("auto.py","trial.py")):
                    change="disable"
                else:
                    change="none"
                # Literal matches only. An inspection can coexist with computation.
                data_ref=any(s in cmd for s in ("w.c","w.moves","w.trials","context.json","history.json",
                                               "trials.json","w.new_moves","w.notes"))
                inspect=any(s in cmd for s in ("cat ","sed ","ls ","grep ","dir(w)","head ","tail "))
                rows.append(dict(seed=seed,opponent=trace["other_roles"],arm=arm,turn=t["turn_idx"],
                                 call=e["call"],kind=kind,change=change,version_change=int(
                                     change in ("adopt","trial","primary","disable")),trial_event=trial,
                                 history_ref=int(data_ref),inspection=int(inspect),service_error=int(
                                     e["exit_code"]!=0 or bool(e["warning"]) or bool(e["timed_out"])),
                                 traceback=int("Traceback (most recent call last)" in e["stderr"]),
                                 rejected=int(trial=="rejected"),printed_chars=len(e["stdout"]),
                                 command_head=cmd[:130].replace("\n"," ")))
    return rows


def phases(rows,arms=PAIRED):
    out=[]
    for arm in arms:
        for name in ("opening","manual","auto_only","no_shell"):
            block=[r for r in rows if r["arm"]==arm and
                   ("opening" if r["turn"]==13 else "manual" if r["manual"]
                    else "auto_only" if r["automatic"] else "no_shell")==name]
            if block:
                out.append(dict(arm=arm,phase=name,n=len(block),hits=sum(x["payoff"]==1 for x in block),
                                median_tokens=median(x["tokens"] for x in block),
                                **{k:sum(x[k] for x in block) for k in ("manual","automatic","model_calls",
                                   "tokens","input_tokens","output_tokens","reasoning_tokens","repair")}))
    return out


def summarize(rows,cohort,roster=ROSTER):
    windows=[x for batch in cohort for x in batch["cases"]]
    check(len(windows)==len({x["case"] for x in windows})==2*len(cohort),"paired windows")
    result={}
    for role in ("all","WSLS","ToM2"):
        result[role]={}
        for arm in roster:
            selected=[r for r in rows if r["arm"]==arm and (role=="all" or r["opponent"]==role)]
            group=counts(selected)
            group["tokens_per_turn"]=round(group["tokens"]/group["n"],2)
            group["median_tokens"]=median(r["tokens"] for r in selected)
            group["net_per_10k"]=round(10000*group["net"]/group["tokens"],3)
            result[role][arm]=group
    reference,latest=roster[-2:]
    current=result["all"][latest]
    baseline=result["all"][reference]
    differences={}
    for arm in roster[:-1]:
        b=result["all"][arm]
        delta=[x[latest]["hits"]-x[arm]["hits"] for x in windows]
        differences[arm]=dict(hit_delta=current["hits"]-b["hits"],wins=sum(d>0 for d in delta),
                              ties=sum(d==0 for d in delta),losses=sum(d<0 for d in delta),
                              lower_tokens=sum(w[latest]["tokens"]<w[arm]["tokens"] for w in windows),
                              token_change_pct=round(100*(current["tokens"]/b["tokens"]-1),2))
    return dict(totals=result,comparison=differences,
                reused=sum(x[latest]["active_reused"]>0 for x in windows),
                tokens_saved=baseline["tokens"]-current["tokens"])


def main():
    cohort,rows,windows,manual=[],[],[],[]
    revision=None
    for seed in SEEDS:
        batch,turns=analyze(seed)
        m=read(run_dir(seed)/"frozen_manifest.json")
        sig=[m[k] for k in ("shell_workspaces","hashes","budget","model","effort","docker_image_id")]
        if revision is None:
            revision=sig
        check(sig==revision,"cannot combine workspaces with different versions")
        for arm,folder in zip(PAIRED,(prior.run_dir(seed),run_dir(seed)),strict=True):
            manual.extend(tools(seed,arm,folder))
        cohort.append(batch)
        rows.extend(turns)
        for x in batch["cases"]:
            a,b=x[ALIAS],x[prior.ALIAS]
            windows.append(dict(seed=seed,opponent=x["opponent"],**{k:x[k]["hits"] for k in ROSTER},
                                old_tokens=b["tokens"],new_tokens=a["tokens"],
                                token_change_pct=round(100*(a["tokens"]/b["tokens"]-1),2),
                                model_calls=a["model_calls"],manual=a["manual"],automatic=a["automatic"],
                                repeats=a["active_reused"],paired=a["paired"],conflicts=a["conflict"],
                                same_views_as_v42=" ".join(map(str,x["same_views_as_v42"]))))
    check(len(windows)==6 and len(rows)==96,"complete cohort only")
    result=summarize(rows,cohort)
    result["without_seed"]={}
    for s in SEEDS:
        r=summarize([x for x in rows if x["seed"]!=s],[x for x in cohort if x["seed"]!=s])
        result["without_seed"][s]=r["comparison"][prior.ALIAS]
    result["manual"]={}
    for arm in PAIRED:
        block=[r for r in manual if r["arm"]==arm]
        check(len(block)==result["totals"]["all"][arm]["manual"],"Bash counts")
        no_change=[r for r in block if not r["version_change"]]
        result["manual"][arm]=dict(n=len(block),changes=dict(Counter(r["change"] for r in block)),
                                   no_change=len(no_change),
                                   referenced_data_or_files_without_change=sum(
                                       bool(r["history_ref"] or r["inspection"]) for r in no_change),
                                   **{k:sum(r[k] for r in block) for k in ("service_error","traceback","rejected")})
    v=result["totals"]["all"][ALIAS]
    b=result["totals"]["all"][prior.ALIAS]
    check(v["n"]==b["n"]==24 and b["hits"]==16 and b["tokens"]==146653,"P36 reference")
    result["targets"]=dict(cost=v["tokens"]*5<=4*b["tokens"],hits=v["hits"]>=b["hits"],reuse=result["reused"]>=5)
    result["unpriced"]=sum(x["unpriced"] for x in cohort)
    result["window_seconds"]=round(sum(x["seconds"] for x in cohort),3)
    csv_report(HERE/"windows.csv",windows)
    csv_report(HERE/"manual.csv",manual)
    csv_report(HERE/"phases.csv",phases(rows))
    (HERE/"summary.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    print(result["comparison"],result["targets"],result["manual"][ALIAS])


if __name__=="__main__":
    main()
