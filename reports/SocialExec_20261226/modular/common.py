"""Score both frozen forecasters at identical, pre-discard public observations."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, ExitStack
import json
from statistics import mean

from socialrsi.experiments.socialexec_loop import ledger, plan
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from socialrsi.experiments.socialexec_skill.history import runtime
from socialrsi.experiments.socialexec_study.statistics import clustered
from ..factorial.hints import diagnostic
from .audit import LABELS, save
from .generate import ROOT
from .run import settings, extra, opening, fixed, files, read


def frozen_weights(ws,view,move):
    # Only state before the decision and an actually proposed action enter the guest.
    payload=repr(dump([view,move]))
    pred=ws.run(f"""v,a=json.loads({payload})
opts=tuple(m for m in v["legal_moves"] if m["action_type"]=="DISCARD")
p=strategy.Rule().predict(strategy.context(v,opts),"identity",a)
print(json.dumps([p[t] for t in strategy.IDENTITIES],allow_nan=False))""")
    require(len(pred)==len(LABELS) and min(pred)>=0 and abs(sum(pred)-1)<1e-9,"forecast drift")
    return pred


def compare(job,base,programs,ref):
    rows=[]
    with ExitStack() as stack:
        guests={}
        for name in ("joint","split"):
            data=files(job.data,base,name,programs[name])
            guests[name]=stack.enter_context(runtime.Workspace(job.data,files=data))
            labels=guests[name].run("import strategy;print(json.dumps(strategy.IDENTITIES))")
            require(tuple(map(tuple,labels))==LABELS,"different outcomes")

        def record(view,move,shown):
            idx=move["card_index"]
            entry=view["own_card_knowledge"][idx]
            support=[float(c in entry["plausible_colors"] and r in entry["plausible_ranks"])
                     for c,r in LABELS]
            require(sum(support)>0,"empty public mask")
            forecasts={"mask":[p/sum(support) for p in support]}
            for name,guest in guests.items():
                forecasts[name]=frozen_weights(guest,view,move)
            # The revealed card is used only for computing the losses below.
            active=[i for i,(c,r) in enumerate(LABELS) if view["fireworks"][c]==r]
            truth=LABELS.index((shown["color"],shown["rank"]))
            ready=int(truth in active)
            row=dict(id=job.scenario,deck=job.spec["base_unit"],turn=view["round"],slot=idx,
                     view_hash=sha(dump(view)),playable=ready)
            for name,dist in forecasts.items():
                p=sum(dist[i] for i in active)
                row[name+"_identity"]=sum((v-int(i==truth))**2 for i,v in enumerate(dist))
                row[name+"_playable"]=(p-ready)**2
                row[name+"_zero"]=int(dist[truth]==0)
            rows.append(row)
        summary=diagnostic(job,"guarded",ref,discard=record,opening=opening)
        require(len(rows)==summary["discards"] and rows,"coverage")
    return rows


def main():
    plan.check_images(benchmarks=("hanabi",))
    original,base=settings()
    jobs=extra(original)
    with closing(ledger.open_db(ROOT,True)) as db:
        programs=fixed(db)
    data=read(ROOT/"new.json")
    with ThreadPoolExecutor(max_workers=3) as pool:
        results=dict(zip(jobs,pool.map(lambda k:compare(jobs[k],base,programs,data[k]["guarded"]),jobs),strict=True))
    all_rows=[r for rows in results.values() for r in rows]
    save("common",all_rows)
    print("same opportunities",len(all_rows),"games",len(results))
    for metric in ("identity","playable"):
        scores={name:{k:mean(r[name+"_"+metric] for r in rows) for k,rows in results.items()}
                for name in ("mask","joint","split")}
        print(metric,{name:mean(vals.values()) for name,vals in scores.items()})
        for key in ("joint","mask"):
            x=clustered([(jobs[k].spec["base_unit"],scores["split"][k]-scores[key][k]) for k in jobs])
            print(metric,"split minus",key,x["mean"],x["bootstrap95"])


if __name__=="__main__":
    main()
