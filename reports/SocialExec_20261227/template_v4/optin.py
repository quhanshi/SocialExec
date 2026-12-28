"""Separate follow-up of the shipped translation on V001..V012. Never replaces the four main arms."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import sys
import threading
import time

from . import local, resume, online
from .audit import replay, save
from .native import play, setup
from .results import compare
from .study import GW, MAIN, dump, galaxy, getpin, ledger, plan, require, sha, HERE

EXTRA="sibling"
PIN="posthoc_translation/"


def run(live):
    plan.check_images(benchmarks=("hanabi",))
    jobs,bundles,info=setup()
    ids=sorted(jobs)[:12]
    require(info["sibling"]=="port/A" and len(ids)==12 and all(
        local.initial_files(jobs[k].data)==bundles[EXTRA] for k in ids),"changed initial workspace")
    spec=dict(ids=ids,arm=EXTRA,source=info["workspaces"][EXTRA],compare_to="v4",
              purpose="post hoc opt-in workspace check",code=sha((HERE/"optin.py").read_bytes()))
    with (galaxy() if live else closing(ledger.open_db(GW,True))) as handle:
        db=handle.db if live else handle
        lock=handle.lock if live else threading.RLock()
        require(dump(getpin(db,"online"))==dump(online.manifest(info)), "main settings changed")
        main=dict(db.execute("SELECT scenario,payload FROM done"))
        require(set(main)=={a+"/"+k for k in sorted(jobs)[:36] for a in MAIN},"finish main groups first")
        if live:
            ledger.pin(db,"extra_protocol",spec)
        else:
            require(dump(getpin(db,"extra_protocol"))==dump(spec),"changed extra settings")
        completed={k:v for k,v in db.execute("SELECT k,v FROM pin WHERE k LIKE 'posthoc_translation/%'")}
        def one(k):
            if live and PIN+k in completed:
                return
            def cached(*args):
                with lock:
                    return ledger.offline(db)(*args)
            result=play(jobs[k],EXTRA,local.initial_files(jobs[k].data),handle.ask if live else cached)
            if live:
                with lock:
                    ledger.pin(db,PIN+k,result)
                    print(k,result["score"],"protected",round(handle.held/1e9,5),flush=True)
                return
            require(dump(result)==completed[PIN+k],"missed replay "+k)
            return replay(jobs[k],EXTRA,result,False)
        with ThreadPoolExecutor(max_workers=3) as pool:
            rows=list(pool.map(one,ids))
        if not live:
            columns=next(r for r in rows if r["score"] is not None)
            save("optin",[{k:r.get(k) for k in columns} for r in rows])
            diffs=[]
            for a in ("v4","split","free","H"):
                pairs=[]
                for k,left in zip(ids,rows,strict=True):
                    record=json.loads(main[a+"/"+k])
                    j=jobs[k]
                    right=dict(id=k,deck=j.spec["base_unit"],partner=j.spec["partner"],
                               seat=j.data.evaluated_seat,score=record["score"],
                               moves_sha256=sha(dump([t["move"] for t in record.get("turns",[])])))
                    pairs.append((left,right))
                r=compare("posthoc",pairs,EXTRA,a)
                print(a,r["paired"],round(r["delta"],3),r["win"],r["tie"],r["loss"])
                diffs.append(r)
            save("optin_paired",diffs)


if __name__=="__main__":
    require(sys.argv[1:] in (["live"],["replay"]),"live or replay")
    if sys.argv[1]=="replay":
        run(False)
    else:
        resume.protect()
        for retry in range(4):
            try:
                run(True)
                break
            except ledger.Halt:
                if not resume.protect() or retry==3:
                    raise
                time.sleep(10)
