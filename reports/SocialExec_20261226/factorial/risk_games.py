"""Evaluate the frozen, model-authored risk component in Docker on native trajectories."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sys

from socialrsi.experiments.socialexec_loop import ledger,plan
from socialrsi.experiments.socialexec_loop.plan import require,sha,dump
from socialrsi.experiments.socialexec_skill.history import runtime
from .panel import panel,SCREEN,TEST
from .fallback import guarded_source
from .screen import files_for
from .run import getpin,protocol
from .risk import ROOT,MAIN,HERE,DRAFTS,read_draft


def play(job,baseline,code):
    receipt=[]
    class Guest(runtime.Workspace):
        def __exit__(self,typ,exc,tb):
            try:
                if typ is None:
                    receipt.extend(self.run("import strategy;print(json.dumps(strategy.trace,allow_nan=False))"))
            finally:
                super().__exit__(typ,exc,tb)
    def factory(task):
        files=files_for(task,baseline)
        files["frozen.py"]=files.pop("strategy.py")
        files["strategy.py"]=(HERE/"risk_guest.py").read_bytes()
        files["risk_candidate.py"]=("from starter import Program\nfrom collections import Counter\n"
                                    "import math\nfrom copy import deepcopy\n"+code).encode()
        return Guest(task,files=files)
    r=runtime.episode(job,lambda *args:dump(dict(move="run",auto=True)),workspace_factory=factory)
    switches=[]
    rows=[]
    for t,(base,p,v) in zip(r["turns"],receipt,strict=True):
        move=t["move"]
        actual=t["public_feedback"][0]
        require(t["program"] and actual["move"]==move and actual["player"]==r["seat"],"move drift")
        if move!=base:
            require(move["action_type"]=="PLAY" and base["action_type"]!="PLAY" and 0<=p<=1,"not an extra play")
            switches.append(dict(turn=t["turn"],alternative=base,action=move,p=p,value=v,
                                 success=int(not actual["misfire"])))
        else:
            require(p is None and v is None,"inconsistent replacement")
        rows.append(dict(move=move,misfire=actual["misfire"],observation=t["observation_sha256"]))
    return dict(id=job.scenario,score=r["score"],rows=rows,switches=switches,aux=r["auxiliary"])


def run(screen):
    plan.check_images(benchmarks=("hanabi",))
    jobs=panel()
    reference=json.loads((MAIN/"fallback.json").read_text(encoding="utf8"))
    with closing(ledger.open_db(MAIN,True)) as original:
        source,spec=protocol(original,jobs)
        require(dump(spec)==dump(getpin(original,"play")),"main drift")
        baseline=guarded_source(source)
        require(sha(baseline)==reference["modified"],"different non-play rule")
    files={f:sha((HERE/f).read_bytes()) for f in ("risk_guest.py","risk_games.py","risk.py")}
    with ledger.exclusive(ROOT),closing(ledger.open_db(ROOT)) as db:
        require(getpin(db,"design")["base"]==sha((MAIN/"fallback.json").read_bytes()),"wrong reference")
        ledger.pin(db,"offline_protocol",dict(files=files,baseline=sha(baseline),history=spec["history"],
                                              screen=SCREEN,ids=sorted(reference["records"])))
        codes={}
        for name in DRAFTS:
            try:
                codes[name]=read_draft(db,name)
            except (ValueError,TypeError,SyntaxError,RuntimeError,KeyError) as e:
                print("excluded",name,type(e).__name__)
        if screen:
            tasks=[(n,k) for k in SCREEN for n in codes]
        else:
            fixed=getpin(db,"winner")
            name=fixed["name"]
            require(sha(codes[name])==fixed["digest"],"changed version")
            tasks=[(name,k) for k in sorted(reference["records"])]
        def one(task):
            n,k=task
            try:
                r=play(jobs[k],baseline,codes[n])
                if not screen:
                    old=reference["records"][k]
                    first=r["switches"][0]["turn"] if r["switches"] else None
                    if not first:
                        require(r["score"]==old["score"] and len(r["rows"])==len(old["rows"]),"unexplained change")
                    for i,x in enumerate(r["rows"],1):
                        y=old["rows"][i-1]
                        require(x["observation"]==y["observation"],"different first fork")
                        if i==first:
                            require(y["move"]==r["switches"][0]["alternative"],"altered base")
                            break
                        require(x["move"]==y["move"],"different prior action")
                return n,k,r
            except RuntimeError as e:
                if not screen: raise
                print(n,k,str(e)[-225:])
                return n,k,dict(error=type(e).__name__)
        data={n:{} for n in codes}
        with ThreadPoolExecutor(max_workers=5) as pool:
            for n,k,r in pool.map(one,tasks):
                print(n,k,r.get("score"),len(r.get("switches",[])),flush=True)
                data[n][k]=r
        if screen:
            valid={n:sum(r["score"] for r in cases.values()) for n,cases in data.items()
                   if len(cases)==len(SCREEN) and all("score" in r for r in cases.values())}
            require(valid,"no complete drafts")
            winner=max(sorted(valid),key=valid.get)
            ledger.pin(db,"winner",dict(name=winner,digest=sha(codes[winner]),totals=valid))
            print("selected",winner,valid)
        else:
            require(len(data[name])==42,"missing conditions")
            print("total",sum(r["score"] for r in data[name].values()))
            data=data[name]
        path=ROOT/("screen.json" if screen else "validation.json")
        if path.exists():
            require(path.read_text(encoding="utf8")==dump(data),"different outcomes")
        else:
            path.write_text(dump(data),encoding="utf8")


if __name__=="__main__":
    require(sys.argv[1:] in (["screen"],["validation"]),"choose screen or validation")
    run(sys.argv[1]=="screen")
