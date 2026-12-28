"""Paired diagnostic tables for the optional play component."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import sys
from statistics import mean
from socialrsi.experiments.socialexec_loop import ledger
from socialrsi.experiments.socialexec_loop.plan import require,sha
from socialrsi.experiments.socialexec_study.statistics import clustered
from .risk import MAIN,ROOT,HERE,read_draft
from .run import getpin
from .panel import panel,TEST,SCREEN
from .fallback import pure
from .analyse import save


def report(filename="validation.json",prefix="risk"):
    jobs=panel()
    guard=json.loads((MAIN/"fallback.json").read_text(encoding="utf8"))["records"]
    bases=pure()
    results=json.loads((ROOT/filename).read_text(encoding="utf8"))
    require(set(results)==set(jobs)-set(SCREEN),"wrong validation panel")
    rows,changes=[],[]
    for k,r in sorted(results.items()):
        old=guard[k]
        desc=jobs[k].spec
        picks=r["switches"]
        rows.append(dict(id=k,deck=desc["base_unit"],partner=desc["partner"],seat=desc["seat"],
                         sample="main" if k in TEST else "supplement",p80=bases["P80/"+k]["score"],
                         original=bases["Starter/"+k]["score"],guarded=old["score"],risk=r["score"],
                         delta=r["score"]-old["score"],switches=len(picks),
                         hit=sum(t["success"] for t in picks),misfires=r["aux"]["misfires"],
                         exhausted=int(r["aux"]["life_exhausted"])))
        for t in picks:
            changes.append(dict(id=k,turn=t["turn"],replaced=t["alternative"]["action_type"],
                                slot=t["action"]["card_index"],prediction=t["p"],value=t["value"],
                                success=t["success"]))
    save(prefix+".csv",rows)
    if changes: save(prefix+"_actions.csv",changes)
    for label in ("all","main","supplement",*sorted({r["partner"] for r in rows})):
        subset=[r for r in rows if label in {"all",r["sample"],r["partner"]}]
        x=[r["delta"] for r in subset]
        print(label,len(x),[round(mean(r[k] for r in subset),3) for k in ("p80","original","guarded","risk","delta")],
              [sum(d>0 for d in x),x.count(0),sum(d<0 for d in x)],
              sum(r["hit"] for r in subset),sum(r["switches"] for r in subset),sum(r["exhausted"] for r in subset))
    print("changed games",sum(r["switches"]>0 for r in rows))
    print("intervals",[(k,clustered([(r["deck"],r["risk"]-r[k]) for r in rows])["bootstrap95"])
                       for k in ("guarded","p80","original")])
    if changes:
        print("p,accuracy,brier",mean(c["prediction"] for c in changes),mean(c["success"] for c in changes),
              mean((c["prediction"]-c["success"])**2 for c in changes))
    return rows


def replay_actions():
    """Check the saved actions directly in HLE without any of the policy code."""
    from socialrsi.experiments.socialexec_loop import plan
    from .hints import diagnostic
    plan.check_images(benchmarks=("hanabi",))
    jobs=panel()
    guard=json.loads((MAIN/"fallback.json").read_text(encoding="utf8"))["records"]
    variants={"guarded":guard,"risk":json.loads((ROOT/"validation.json").read_text(encoding="utf8"))}
    for f in ("selective.json","ranking.json"):
        variants.update(json.loads((ROOT/f).read_text(encoding="utf8")))
    require(set(variants)=={"guarded","risk","only_discard","only_hint","discard","hint","both"},
            "missing comparison")
    require(all(set(v)==set(jobs)-set(SCREEN) for v in variants.values()),"unequal panels")
    def one(item):
        name,k=item
        r=variants[name][k]
        d=diagnostic(jobs[k],name,r)
        require(not r.get("aux",r.get("auxiliary"))["life_exhausted"],"cannot split score on life loss")
        require(d["success"]==sum(t["move"]["action_type"]=="PLAY" and not t["misfire"]
                                 for t in r["rows"]),"different number of successful plays")
        return dict(**d,partner_score=r["score"]-d["success"],deck=jobs[k].spec["base_unit"],
                    sample="main" if k in TEST else "supplement")
    work=[(name,k) for name in variants for k in sorted(guard)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows=list(pool.map(one,work))
    save("component_turns.csv",rows)
    for name in variants:
        s=[r for r in rows if r["method"]==name]
        print(name,len(s),{f:sum(r[f] for r in s) for f in
              ("score","success","partner_score","hints","enabling","discards","partner_succeeded")})


if __name__=="__main__" and sys.argv[1:]==["--audit"]:
    replay_actions()
elif __name__=="__main__":
    with closing(ledger.open_db(ROOT,True)) as db:
        chosen=getpin(db,"winner")
        code=read_draft(db,chosen["name"])
        require(sha(code)==chosen["digest"],"wrong candidate")
        (HERE/"risk_selected.py.txt").write_text(code,encoding="utf8",newline="\n")
    report()
