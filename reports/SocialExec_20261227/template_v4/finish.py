"""User-requested move from AMD to GalaxyWave. Freeze complete route-matched conditions."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal
import os
import sys
import threading
import time
from pathlib import Path
import tomllib

from .audit import amd_db
from .native import setup, play
from .online import tasks, manifest
from .study import ROOT,GW,MAIN,ledger,gateway,plan,require,getpin,dump,sha,run,BUDGET

FINAL=ROOT/"galaxy_finish"
AMD_IDS=tuple(f"V{i:03d}" for i in range(37,47))
GW_IDS=("V047","V048")


def previous():
    frozen=run.read(GW/"CLOSED")
    with closing(ledger.open_db(GW,True)) as db:
        last=ledger.status(db)
        require(all(last[k]==frozen["status"][k] for k in ("usd","drop","states","peak_guard")),
                "changed prior bill")
        account=getpin(db,"account")
    # Keep every unresolved hold, even after matching the full settled wallet decrease.
    prior=gateway.nano(max(Decimal(last[k]) for k in ("drop","estimated","usd"))+Decimal(frozen["extra_hold"]))
    limit=min(gateway.UNIT,BUDGET-prior)
    require(limit>=gateway.RESERVE,"no remaining funds")
    return prior,limit,account


def meter(db,info):
    prior,cap,account=previous()
    require(not (FINAL/"CLOSED").exists(),"closed")
    env="GALAXYWAVE_API_KEY"
    saved=os.environ.get(env)
    try:
        line=Path("llm.toml")
        line=line.read_text(encoding="utf-8-sig").splitlines()[12]
        os.environ[env]=tomllib.loads(line.lstrip("# ").strip())["api_key"]
        require(ledger.binding(gateway.safe_account())==account,"wrong account")
        return ledger.Meter(FINAL,db,info,cap=cap)
    finally:
        if saved is None:
            os.environ.pop(env,None)
        else:
            os.environ[env]=saved


def execute(live):
    plan.check_images(benchmarks=("hanabi",))
    jobs,bundles,info=setup()
    with closing(amd_db(4)) as db:
        require(db.execute("SELECT value FROM meta WHERE name='pause'").fetchone()[0]=="true","AMD still active")
        saved={r[0] for r in db.execute("SELECT job FROM results")}
    require({m+"/"+k for m in MAIN for k in AMD_IDS}<=saved,"incomplete AMD condition")
    batch=[(k,m) for k,m in tasks(jobs,4) if k in GW_IDS]
    prior,cap,_=previous()
    design=dict(base=manifest(info),switch="AMD paused at 42/48, entire V047 and V048 now Galaxy",
                batch=batch,previous=prior,script=sha(Path(__file__).read_bytes()))
    with ledger.exclusive(FINAL),closing(ledger.open_db(FINAL,not live)) as db:
        if not live:
            require(dump(getpin(db,"design"))==dump(design),"changed plan")
        cache=dict(db.execute("SELECT scenario,payload FROM done"))
        active=meter(db,design) if live else None
        lock=active.lock if live else threading.RLock()
        def cached(*args):
            with lock:
                return ledger.offline(db)(*args)
        def one(pair):
            k,m=pair
            tag=m+"/"+k
            if live and tag in cache:
                return
            result=play(jobs[k],m,bundles[m],active.ask if live else cached)
            with lock:
                if live:
                    db.execute("INSERT INTO done VALUES(?,?,?,?)",(tag,"hanabi",time.time(),dump(result)))
                else:
                    require(dump(result)==cache[tag],"replay mismatch "+tag)
                print(tag,result["score"],flush=True)
        try:
            print("previous settled plus holds",prior/gateway.UNIT,"additional cap",cap/gateway.UNIT,flush=True)
            with ThreadPoolExecutor(max_workers=8 if live else 4) as pool:
                list(pool.map(one,batch))
            require({r[0] for r in db.execute("SELECT scenario FROM done")}=={m+"/"+k for k,m in batch},
                    "incomplete replacement")
        finally:
            if live:
                active.client.close()
                active.refresh()
            summary=ledger.status(db)
            ledger.log(**summary)
            require(prior+max(gateway.nano(summary["drop"] or 0),gateway.nano(summary["peak_guard"]),
                              gateway.nano(summary["protected"]))<=BUDGET,"combined guard")


if __name__=="__main__":
    require(sys.argv[1:] in (["live"],["replay"]),"live or replay")
    execute(sys.argv[1]=="live")
