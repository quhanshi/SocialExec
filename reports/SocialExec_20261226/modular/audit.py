"""Replay recorded native actions without the candidates. Score tags after the discard is visible."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import csv
from decimal import Decimal
import sys
from statistics import mean

from socialrsi.adapters.benchmarks.hanabi.adapter import _is_critical_discard
from socialrsi.experiments.socialexec_loop import ledger, plan
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from socialrsi.experiments.socialexec_study.statistics import clustered
from ..factorial import fresh
from ..factorial.hints import diagnostic
from ..factorial.panel import panel
from .generate import ROOT, HERE, ARMS, NAMES, CALLS, SCREEN, candidate, design, getpin, previous
from .run import read, extra, opening, fixed

LABELS=tuple((c,r) for c in "RYGWB" for r in range(5))


def save(name,rows):
    path=HERE/(name+".csv")
    with path.open("w",encoding="utf-8-sig",newline="") as out:
        writer=csv.DictWriter(out,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def generation():
    selection=read(ROOT/"selection.json")
    pricing=[]
    candidates=[]
    _,start,prior,_=previous()
    with closing(ledger.open_db(ROOT,True)) as db:
        require(dump(design())==dump(getpin(db,"design")),"design changed")
        winners=fixed(db)
        for arm in ARMS:
            for key in CALLS:
                if not key.startswith(arm+"/"): continue
                entries=list(db.execute("SELECT * FROM req WHERE scenario=? ORDER BY id",(key,)))
                ok=[r for r in entries if r["state"]=="ok"]
                require(len(ok)==1,"missing or repeated successful charge")
                r=ok[0]
                pricing.append(dict(arm=arm,key=key,attempts=len(entries),finish=r["finish"],model=r["model"],
                                    input=r["ni"],output=r["no"],cost_usd=r["usd"]))
            for name in NAMES:
                tag=arm+"/"+name
                check=selection["tests"][tag]
                attempts=selection["scores"].get(tag,{})
                values={k:attempts.get(k,{}).get("score") for k in SCREEN}
                winner=selection["winners"].get(arm)==tag
                candidates.append(dict(arm=arm,name=name,accepted=int(set(check.values())=={"ok"}),
                    checks=" ".join(k+"="+v for k,v in sorted(check.items())),**values,
                    total=selection["totals"].get(tag),selected=int(winner),
                    digest=selection["digests"].get(tag)))
                if winner:
                    (HERE/(arm+".py.txt")).write_text(winners[arm],encoding="utf8",newline="\n")
            rows=[r for r in pricing if r["arm"]==arm]
            print(arm,"tokens",sum(r["input"] for r in rows),sum(r["output"] for r in rows),
                  "cost",sum(Decimal(r["cost_usd"]) for r in rows))
        w=list(db.execute("select val from wallet order by rowid"))
        require(abs(Decimal(w[0][0])-prior)<Decimal(".0000001"),"gap in balance")
        debit=Decimal(w[0][0])-Decimal(w[-1][0])
        print("receipts",sum(Decimal(r["cost_usd"]) for r in pricing),"debit",round(debit,8),
              "cumulative",round(start-Decimal(w[-1][0]),8))
        require(debit<=Decimal("0.15") and start-Decimal(w[-1][0])<=10,"budget limit")
    save("generation",pricing)
    save("candidates",candidates)


def scenarios(stage):
    jobs=panel()
    if stage=="new":
        return extra(jobs),opening
    if stage=="extension":
        return fresh.replication(jobs),fresh.opening
    require(stage=="original","unknown stage")
    return {k:v for k,v in jobs.items() if k not in SCREEN},None


def replay(job,method,r,opener):
    stats=dict(marked=0,playable=0,marked_playable=0,critical=0,obsolete=0)
    probabilities=[]
    def discard(view,move,card):
        entry=view["own_card_knowledge"][move["card_index"]]
        known=entry["color"] is not None or entry["rank"] is not None
        ready=view["fireworks"][card["color"]]==card["rank"]
        stats["marked"]+=known
        stats["playable"]+=ready
        stats["marked_playable"]+=known and ready
        stats["obsolete"]+=view["fireworks"][card["color"]]>card["rank"]
        stats["critical"]+=_is_critical_discard(card,view["fireworks"],view["discard_pile"])
        row=r["rows"][view["round"]-1]
        dist=row.get("prediction")
        if dist is not None:
            revealed=(card["color"],card["rank"])
            require(revealed in LABELS and row["move"]==move,"observation alignment")
            loss=sum((p-int(x==revealed))**2 for x,p in zip(LABELS,dist,strict=True))
            probabilities.append((loss,dist[LABELS.index(revealed)]))
    d=diagnostic(job,method,r,discard=discard,opening=opener)
    require(len(probabilities)==(d["discards"] if method in ("joint","split") else 0),"forecast coverage")
    lost=(r.get("aux") or r.get("auxiliary"))["life_exhausted"]
    return dict(**d,deck=job.spec["base_unit"],exhausted=int(lost),changes=r.get("changes"),
                partner_score=None if lost else d["score"]-d["success"],**stats,
                forecasts=len(probabilities),brier=mean(x[0] for x in probabilities) if probabilities else None,
                zero_mass=sum(p==0 for _,p in probabilities))


def audit(stage):
    plan.check_images(benchmarks=("hanabi",))
    results=read(ROOT/(stage+".json"))
    jobs,opener=scenarios(stage)
    methods=["guarded","p80","discard",*sorted(read(ROOT/"selection.json")["winners"])]
    require(set(jobs)==set(results) and all(set(d)==set(methods) for d in results.values()),"incomplete panel")
    def one(pair):
        k,m=pair
        return replay(jobs[k],m,results[k][m],opener)
    work=[(k,m) for k in sorted(jobs) for m in methods]
    rows=[]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for i,row in enumerate(pool.map(one,work),1):
            rows.append(row)
            if i%36==0: print("replayed",stage,i,"of",len(work),flush=True)
    save(stage,rows)
    for m in methods:
        subset=[r for r in rows if r["method"]==m]
        print(m,"mean",round(mean(r["score"] for r in subset),3),{f:sum(r[f] for r in subset) for f in
              ("discards","playable","marked_playable","critical","success","exhausted","zero_mass")})


def summary():
    pairs=[]
    totals=[]
    for stage in ("original","extension","new"):
        with (HERE/(stage+".csv")).open(encoding="utf-8-sig") as f:
            rows=list(csv.DictReader(f))
        jobs,_=scenarios(stage)
        methods=["guarded","p80","discard",*sorted(read(ROOT/"selection.json")["winners"])]
        tables={m:{r["id"]:r for r in rows if r["method"]==m} for m in methods}
        require(len(rows)==len(methods)*len(jobs) and all(set(t)==set(jobs) for t in tables.values()),"coverage")
        for m,t in tables.items():
            for k,r in t.items():
                require(all(r[q]==jobs[k].spec[q] for q in ("partner","seat","deck") if q!="deck")
                        and r["deck"]==jobs[k].spec["base_unit"],"condition drift")
            counts=("turns","discards","success","marked_playable","playable","critical",
                    "exhausted","forecasts","zero_mass")
            scores=[float(r["score"]) for r in t.values()]
            brier=[float(r["brier"]) for r in t.values() if r["brier"]]
            totals.append(dict(stage=stage,method=m,n=len(t),score=mean(scores),total=sum(scores),
                               **{f:sum(int(r[f]) for r in t.values()) for f in counts},
                               game_mean_brier=mean(brier) if brier else None))
            for control in ("guarded","p80","discard","free","joint"):
                if control==m or control not in tables or m not in ARMS:
                    continue
                x=[(t[k]["deck"],float(t[k]["score"])-float(tables[control][k]["score"])) for k in sorted(t)]
                s=clustered(x)
                delta=[v for _,v in x]
                loo=s["leave_one_out"].values()
                pairs.append(dict(stage=stage,method=m,control=control,n=len(t),decks=s["openings"],
                                  difference=s["mean"],lower=s["bootstrap95"][0],upper=s["bootstrap95"][1],
                                  wins=sum(v>0 for v in delta),ties=delta.count(0),losses=sum(v<0 for v in delta),
                                  leave_one_low=min(loo),leave_one_high=max(loo)))
                if stage=="new" and (m=="split" or control=="guarded"):
                    print(m,control,s["mean"],s["bootstrap95"],s["win_draw_loss"])
    save("totals",totals)
    save("paired",pairs)


if __name__=="__main__":
    if sys.argv[1:]==["summary"]:
        generation()
        summary()
    elif sys.argv[1:]==["generation"]:
        generation()
    else:
        require(len(sys.argv)==2 and sys.argv[1] in ("original","extension","new"),"unknown stage")
        audit(sys.argv[1])
