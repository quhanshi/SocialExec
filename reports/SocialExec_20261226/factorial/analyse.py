"""Build score, mechanism and billing tables solely from sealed, paired local receipts."""
from contextlib import closing
import csv
from decimal import Decimal
import json
from statistics import mean

from socialrsi.experiments.socialexec_loop import ledger, gateway
from socialrsi.experiments.socialexec_loop.plan import require, dump, sha
from socialrsi.experiments.socialexec_study.statistics import clustered
from .panel import TEST, SCREEN, panel, reference
from .draft import TARGET, HERE
from .run import getpin, protocol
from .audit import inspect
from .fallback import fallback_turn, pure

CELLS=("P80_Auto","P80_Manual","Starter_Auto","Starter_Manual")
PURE=("P80","Starter")
COSTS=("requests","responses","input","output","length","usd","estimated")
METRICS=("turns","reviews","automatic","take_run","different_base","different_active","changed",
         "tests","delegation_disabled","misfires","critical_discards","life_exhausted")


def usage(db,scenario):
    rows=db.execute("SELECT state,ni,no,finish,usd,model FROM req WHERE scenario=? ORDER BY id",
                    (scenario,)).fetchall()
    ok=[r for r in rows if r["state"]=="ok"]
    return dict(requests=len(rows),responses=len(ok),input=sum(r["ni"] for r in ok),
                output=sum(r["no"] for r in ok),length=sum(r["finish"]=="length" for r in ok),
                usd=sum(Decimal(r["usd"]) for r in ok),
                estimated=sum(gateway.estimated_drop(r["usd"],r["model"]) for r in ok))


def row(job,name,r,bill):
    s=job.spec
    case=dict(id=job.scenario,deck=s["base_unit"],partner=s["partner"],seat=s["seat"],
              method=name,score=r["score"],failure=r.get("failure",""),failed_turn=r.get("turn",""))
    if r["score"] is None:
        return dict(**case,**{k:"" for k in METRICS},**bill)
    require(r["opening"]==s["opening"] and r["seat"]==s["seat"] and r["pair"]==s["pair_key"],
            "opening drift")
    aux=r["auxiliary"]
    if name in PURE:
        metrics=dict.fromkeys(METRICS,0)
        metrics.update(turns=len(r["rows"]),automatic=len(r["rows"]))
    else:
        seq=r["turns"]
        attempts=[a for t in seq for a in t["attempts"]]
        require(len(attempts)==bill["responses"],"billing misalignment")
        metrics=dict(turns=len(seq),reviews=sum(bool(t["attempts"]) for t in seq),
                     automatic=sum(not t["attempts"] for t in seq),
                     take_run=sum(bool(t["attempts"]) and t["program"] for t in seq),
                     different_base=sum(t["base"]["move"]!=t["move"] for t in seq),
                     different_active=sum(t["active"]["move"]!=t["move"] for t in seq),
                     changed=sum(t["changed"] for t in seq),tests=sum("pytest" in a for a in attempts),
                     delegation_disabled=sum(t["attempts"][-1]["reply"].get("auto") is True for t in seq)
                         if name.endswith("_Manual") else 0)
        if name.endswith("_Manual"):
            require(metrics["automatic"]==0 and all(not t["auto"] for t in seq),"delegated")
    metrics.update(misfires=aux["misfires"],critical_discards=aux["critical_discards"],
                   life_exhausted=int(aux["life_exhausted"]))
    return dict(**case,**metrics,**bill)


def records(jobs,db,old,ids):
    data=json.loads((TARGET/"pure.json").read_text(encoding="utf8"))
    require(data["program"]==getpin(db,"screen")["digest"],"pure program changed")
    saved=dict(db.execute("SELECT scenario,payload FROM done"))
    for k in ids:
        for name in CELLS:
            if name=="P80_Auto":
                v=json.loads(old.execute("SELECT payload FROM done WHERE scenario=?",(k,)).fetchone()[0])["H"]
                bill=usage(old,"H/"+k)
            else:
                key=name+"/"+k
                if key not in saved: continue
                v=json.loads(saved[key])
                bill=usage(db,key)
            yield row(jobs[k],name,v,bill)
        for name in PURE:
            yield row(jobs[k],name,data["records"][name+"/"+k],dict.fromkeys(COSTS,0))


def contrast(score,ids,decks,a,b):
    ds=[score[(k,a)]-score[(k,b)] for k in ids]
    effect=clustered([(decks[k],d) for k,d in zip(ids,ds,strict=True)])
    lo,hi=effect["bootstrap95"] or ("","")
    deleted=[v for v in effect["leave_one_out"].values() if v is not None]
    return dict(left=a,right=b,n=len(ds),difference=round(mean(ds),6),wins=sum(d>0 for d in ds),
                ties=ds.count(0),losses=sum(d<0 for d in ds),decks=effect["openings"],
                deck_average=effect["mean"],bootstrap_lo=lo,bootstrap_hi=hi,
                leave_one_low=min(deleted,default=""),leave_one_high=max(deleted,default=""))


def table(rows):
    scores={(r["id"],r["method"]):r["score"] for r in rows}
    matched=[k for k in TEST if all(scores.get((k,m)) is not None for m in CELLS)]
    totals=[]
    for m in CELLS+PURE:
        games=[r for r in rows if r["method"]==m]
        valid=[r for r in games if r["score"] is not None]
        if not games: continue
        totals.append(dict(method=m,attempted=len(games),scored=len(valid),
                           available=round(mean(r["score"] for r in valid),6) if valid else "",
                           complete_pairs=len(matched),
                           paired=round(mean(scores[(k,m)] for k in matched),6) if matched else "",
                           **{f:sum(r[f] for r in valid) for f in METRICS},
                           **{f:sum(r[f] for r in games) for f in COSTS}))
    diffs=[]
    if matched:
        a,b,c,d=CELLS
        decks={r["id"]:r["deck"] for r in rows}
        for x,y in ((d,a),(b,a),(d,c),(c,a),(d,b),(a,"P80"),(c,"Starter"),(b,"P80"),(d,"Starter"),
                    ("Starter","P80")):
            diffs.append(contrast(scores,matched,decks,x,y))
        for k in matched:
            scores[k,"Starter_manual_gain"]=scores[k,d]-scores[k,c]
            scores[k,"P80_manual_gain"]=scores[k,b]-scores[k,a]
        diffs.append(contrast(scores,matched,decks,"Starter_manual_gain","P80_manual_gain"))
    return totals,diffs,matched


def save(name,rows):
    with (HERE/name).open("w",encoding="utf-8-sig",newline="") as out:
        writer=csv.DictWriter(out,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def diagnose(jobs):
    base=pure()
    alt=json.loads((TARGET/"fallback.json").read_text(encoding="utf8"))
    ids=sorted(set(jobs)-set(SCREEN))
    require(set(alt["records"])==set(ids),"incomplete alternative")
    output=[]
    for k in ids:
        a,b,c=base["P80/"+k],base["Starter/"+k],alt["records"][k]
        s=jobs[k].spec
        require(all(r["opening"]==s["opening"] and r["pair"]==s["pair_key"] and r["seat"]==s["seat"]
                    for r in (a,b,c)),"different task or opening")
        turns=[r for r in b["rows"] if fallback_turn(r)]
        metrics={}
        for label,g in zip(("P80","Starter","hint_if_stuck"),(a,b,c)):
            metrics[label]=g["score"]
            metrics[label+"_life_exhausted"]=int(g["auxiliary"]["life_exhausted"])
            metrics[label+"_plays"]=sum(t["move"]["action_type"]=="PLAY" for t in g["rows"])
            metrics[label+"_errors"]=sum(t["misfire"] for t in g["rows"])
            metrics[label+"_critical"]=g["auxiliary"]["critical_discards"]
        output.append(dict(id=k,deck=s["base_unit"],partner=s["partner"],seat=s["seat"],
                           set="main" if k in TEST else "supplement",
                           fallback=len(turns),fallback_misfires=sum(t["misfire"] for t in turns),
                           **metrics))
    save("controls.csv",output)
    for subset in ("main","supplement","all",*sorted({r["partner"] for r in output})):
        rows=[r for r in output if subset in {r["partner"],r["set"],"all"}]
        print(subset,len(rows),*[round(mean(r[k] for r in rows),3) for k in ("P80","Starter","hint_if_stuck")],
              *[sum(r[k] for r in rows) for k in ("fallback","fallback_misfires","Starter_life_exhausted",
                                                  "hint_if_stuck_life_exhausted")])


def run(write=False):
    jobs=panel()
    origin=inspect(jobs)
    with closing(ledger.open_db(TARGET,True)) as db,closing(ledger.open_db(reference.TARGET,True)) as old:
        code,spec=protocol(db,jobs)
        require(dump(spec)==dump(getpin(db,"play")),"protocol changed")
        rows=list(records(jobs,db,old,sorted(TEST)))
        totals,diffs,matched=table(rows)
        for r in totals:
            print(r["method"],r["scored"],r["available"],r["paired"],r["reviews"],r["turns"],
                  r["different_base"],r["changed"],r["requests"],round(r["usd"],5))
        print("paired",len(matched),"deltas",[(d["left"],d["right"],d["difference"]) for d in diffs[:5]])
        if write:
            require(len(rows)==len(TEST)*6 and not db.execute("SELECT 1 FROM req WHERE state='held'").fetchone(),
                    "not finished")
            save("games.csv",rows)
            save("totals.csv",totals)
            save("paired.csv",diffs)
            stage=[dict(id=k,**usage(db,k)) for k, in db.execute(
                "SELECT DISTINCT scenario FROM req WHERE scenario NOT LIKE '%/H%' ORDER BY 1")]
            save("generation.csv",stage)
            status=ledger.status(db)
            require(sum(r["usd"] for r in stage)+sum(r["usd"] for r in totals[1:4])==Decimal(status["usd"]),
                    "cost mismatch")
            print("receipt",status["usd"],status["estimated"],status["drop"])
            print("original",origin)
            print("draft",sha(code))
            (HERE/"selected.py.txt").write_text(code,encoding="utf8",newline="\n")
            diagnose(jobs)


if __name__=="__main__":
    import sys
    run("--write" in sys.argv)
