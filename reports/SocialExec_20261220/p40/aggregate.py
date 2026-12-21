"""P40 four-window development summary and tool/coverage audit. No model or guest execution."""
from collections import Counter
import json

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p39.aggregate import tools, phases, summarize
from .analyze import PAIR, ROSTER, analyze
from .run import HERE, ALIAS, SEEDS, check, prior, read, run_dir


def main():
    batches,rows,windows,manual=[],[],[],[]
    revision=None
    for seed in SEEDS:
        batch,turns=analyze(seed)
        m=read(run_dir(seed)/"frozen_manifest.json")
        sig=[m[k] for k in ("shell_workspaces","hashes","budget","model","effort","docker_image_id")]
        if revision is None:
            revision=sig
        check(sig==revision,"mixed revisions")
        batches.append(batch)
        rows.extend(turns)
        for arm,root in zip(PAIR,(prior.run_dir(seed),run_dir(seed)),strict=True):
            manual.extend(tools(seed,arm,root))
        for w in batch["cases"]:
            a,b=w[prior.ALIAS],w[ALIAS]
            windows.append(dict(seed=seed,opponent=w["opponent"],**{k:w[k]["hits"] for k in ROSTER},
                                old_tokens=a["tokens"],new_tokens=b["tokens"],
                                token_change_pct=round(100*(b["tokens"]/a["tokens"]-1),2),
                                old_calls=a["model_calls"],new_calls=b["model_calls"],
                                old_manual=a["manual"],new_manual=b["manual"],automatic=b["automatic"],
                                registered=b["registered"],reused=b["active_reused"],promoted=b["promoted"],
                                same_views_as_v43=" ".join(map(str,w["same_views_as_v43"])),
                                same_actions_as_v43=" ".join(map(str,w["same_actions_as_v43"]))))
    check(len(windows)==4 and len(rows)==80,"incomplete paired cohort")
    out=summarize(rows,batches,ROSTER)
    old,now=(out["totals"]["all"][arm] for arm in PAIR)
    check([old[k] for k in ("n","hits","tokens","model_calls","manual","automatic")]==[16,12,74175,41,25,11],
          "P39 reference")
    out["targets"]=dict(calls=now["model_calls"]<=35,cost=10*now["tokens"]<=9*old["tokens"],
                        hits=now["hits"]>=12,reuse=out["reused"]>=3)
    out["unpriced"]=sum(x["unpriced"] for x in batches)
    out["window_seconds"]=round(sum(x["seconds"] for x in batches),3)
    for k in ("same_views_as_v43","same_actions_as_v43"):
        out[k]=sum(len(w[k]) for b in batches for w in b["cases"])
    out["manual"]={}
    for arm in PAIR:
        entries=[x for x in manual if x["arm"]==arm]
        check(len(entries)==out["totals"]["all"][arm]["manual"],"manual events")
        no_change=[x for x in entries if not x["version_change"]]
        out["manual"][arm]=dict(changes=dict(Counter(e["change"] for e in entries)),no_change=len(no_change),
            referenced_data_or_files_without_change=sum(bool(x["history_ref"] or x["inspection"]) for x in no_change),
            **{k:sum(x[k] for x in entries) for k in ("service_error","traceback","rejected")})
    out["turns"]={}
    for arm in PAIR:
        selected=[r for r in rows if r["arm"]==arm]
        groups={}
        for key in ("registered","active_reused","manual","automatic","review_due","changed_action","promoted"):
            block=[r for r in selected if r[key]]
            groups[key]=dict(n=len(block),hits=sum(r["payoff"]==1 for r in block),
                             tokens=sum(r["tokens"] for r in block),calls=sum(r["model_calls"] for r in block))
        out["turns"][arm]=groups
    csv_report(HERE/"windows.csv",windows)
    csv_report(HERE/"manual.csv",manual)
    csv_report(HERE/"phases.csv",phases(rows,arms=PAIR))
    (HERE/"summary.json").write_text(json.dumps(out,indent=2)+"\n",encoding="utf-8")
    print(out["comparison"],out["targets"],out["manual"][ALIAS])


if __name__=="__main__":
    main()
