"""Post-hoc action-type ablation of the same frozen component. No model calls."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from statistics import mean

from socialrsi.experiments.socialexec_loop import ledger,plan
from socialrsi.experiments.socialexec_loop.plan import require,sha,dump
from socialrsi.experiments.socialexec_study.statistics import clustered
from .panel import panel,TEST,SCREEN
from .risk import MAIN,ROOT,read_draft
from .risk_games import play
from .run import protocol,getpin
from .fallback import guarded_source
from .analyse import save

ALLOW={"only_discard":("DISCARD",),"only_hint":("REVEAL_COLOR","REVEAL_RANK")}


def gated(code,allowed):
    # Limit the decision, preserving the exact probability, payoff and threshold functions.
    return code+f"""
class Risk(Risk):
    def suggest(self,c,rows):
        if c.view['alternative']['action_type'] not in {allowed!r}:
            return None
        return super().suggest(c,rows)
"""


def check(old,full,result,allowed):
    def kind(t): return t["alternative"]["action_type"]
    require(all(kind(t) in allowed for t in result["switches"]),"changed a protected action")
    # At the first refused suggestion the two versions must have seen exactly the same state.
    for a,b,should in ((old,result,result["switches"]),
                       (result,full,[s for s in full["switches"] if kind(s) not in allowed])):
        if not should:
            require(a["score"]==b["score"] and len(a["rows"])==len(b["rows"]),"unexplained outcome")
        cutoff=should[0]["turn"] if should else len(b["rows"])+1
        for i in range(1,cutoff):
            x,y=a["rows"][i-1],b["rows"][i-1]
            require(all(x[f]==y[f] for f in ("observation","move","misfire")),"changed prefix")
        if should:
            x,y=a["rows"][cutoff-1],b["rows"][cutoff-1]
            require(x["observation"]==y["observation"] and x["move"]==should[0]["alternative"]
                    and y["move"]==should[0]["action"],"wrong fork")


def run():
    plan.check_images(benchmarks=("hanabi",))
    jobs=panel()
    ref=json.loads((MAIN/"fallback.json").read_text(encoding="utf8"))
    old=ref["records"]
    full=json.loads((ROOT/"validation.json").read_text(encoding="utf8"))
    ids=sorted(old)
    require(set(ids)==set(full)==set(jobs)-set(SCREEN),"wrong validation conditions")
    with closing(ledger.open_db(MAIN,True)) as db:
        baseline=guarded_source(protocol(db,jobs)[0])
        require(sha(baseline)==ref["modified"],"different base")
    with closing(ledger.open_db(ROOT,True)) as db:
        chosen=getpin(db,"winner")
        code=read_draft(db,chosen["name"])
        require(sha(code)==chosen["digest"],"different risk component")
    def one(task):
        k,key=task
        r=play(jobs[k],baseline,gated(code,ALLOW[key]))
        check(old[k],full[k],r,ALLOW[key])
        return r
    work=[(k,key) for k in ids for key in ALLOW]
    with ThreadPoolExecutor(max_workers=5) as pool:
        records=dict(zip(work,pool.map(one,work),strict=True))
    raw=dump({key:{k:records[k,key] for k in ids} for key in ALLOW})
    path=ROOT/"selective.json"
    if path.exists(): require(path.read_text(encoding="utf8")==raw,"inconsistent rerun")
    else: path.write_text(raw,encoding="utf8")
    rows=[]
    for k in ids:
        spec=jobs[k].spec
        row=dict(id=k,deck=spec["base_unit"],partner=spec["partner"],seat=spec["seat"],
                 sample="main" if k in TEST else "supplement",guarded=old[k]["score"],risk=full[k]["score"])
        for key in ALLOW:
            r=records[k,key]
            row.update({key:r["score"],key+"_changes":len(r["switches"]),
                        key+"_hit":sum(t["success"] for t in r["switches"]),
                        key+"_exhausted":int(r["aux"]["life_exhausted"])})
        rows.append(row)
    save("selective.csv",rows)
    for key in ("risk",*ALLOW):
        d=[r[key]-r["guarded"] for r in rows]
        est=clustered([(r["deck"],v) for r,v in zip(rows,d,strict=True)])
        loo=est["leave_one_out"].values()
        print(key,mean(r[key] for r in rows),sum(d),est["mean"],est["bootstrap95"],min(loo),max(loo),
              [sum(x>0 for x in d),d.count(0),sum(x<0 for x in d)])
        for name in ("main","supplement"):
            print(name,mean(r[key]-r["guarded"] for r in rows if r["sample"]==name))
        if key in ALLOW:
            print("hit,changes,exhausted",*(sum(r[key+"_"+x] for r in rows) for x in ("hit","changes","exhausted")))


if __name__=="__main__":
    run()
