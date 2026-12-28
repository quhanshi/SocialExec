"""One new arm on the 36 fixed conditions. Use saved replies for verification or resumption."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
import json, sys, time
from pathlib import Path

from ..paired_native import billing
from ..paired_native.native import (plan, dump, require, sha, panel, RUN, WORKERS, HERE as OLD, freeze,
                                     modules, checked)
from ..paired_native.run import schedule, selected, config
from ..paired_native.billing import account, ledger, gateway
from .checks import ROOT, one
from .control import GUEST

HERE = Path(__file__).resolve().parent
GAMES = ("hanabi","ct","rhs")
CAP = gateway.nano("2.53")


def design():
    prior = json.loads((OLD/"accounting.json").read_bytes())
    require(not prior["unrecovered"] and prior["last_wallet_decrease_usd"]==prior["estimated_debit_usd"],
            "settle previous wave first")
    used = max(gateway.nano(prior[k]) for k in ("quote_usd","estimated_debit_usd","last_wallet_decrease_usd"))
    require(used+CAP<=gateway.CAP,"cumulative budget")
    with closing(ledger.open_db(billing.GW,True)) as db:
        for game in GAMES:
            cfg=db.execute("SELECT v FROM pin WHERE k=?",("online/"+game,)).fetchone()
            require(cfg[0]==dump(config(game)),"initial programs differ from prior arm")
        require(db.execute("SELECT count(*) FROM done").fetchone()[0]==36,"incomplete previous arm")
    m = billing.manifest(CAP)
    m.update(protocol="paired36-delegated-v1",prior_nano=used,screening="reuse exact paired_native policies",
             delegation="H explicit authorization, two misses or eight program moves, abstention or invalid",
             initial={g:sha(dump(selected(g))) for g in GAMES},
             modules={g:sha(dump(modules(checked(selected(g))))) for g in GAMES},
             implementation={f.name:sha(f.read_bytes()) for f in (
                HERE/"control.py", HERE/"checks.py", HERE/"run.py", OLD/"controller.py",
                GUEST/"loop_events.py", GUEST/"loop_watch.py", GUEST/"loop_evidence.py")})
    return m


def live():
    plan.check_images()
    rows, order = panel(), schedule(GAMES)
    files={g:selected(g) for g in GAMES}
    require(not (ROOT/"CLOSED").exists(),"already settled")
    with ledger.exclusive(ROOT),closing(ledger.open_db(ROOT)) as db:
        with account() as acct:
            with closing(ledger.open_db(billing.GW,True)) as old:
                require(dump(ledger.binding(acct))==old.execute("select v from pin where k='account'").fetchone()[0],
                        "wrong account")
            meter=ledger.Meter(ROOT,db,design(),cap=CAP)
        try:
            todo=[k for k in order if not db.execute("SELECT 1 FROM done WHERE scenario=?",(k,)).fetchone()]
            print("remaining",len(todo),"workers",WORKERS,"additional USD cap",CAP/gateway.UNIT,flush=True)

            begun=time.monotonic()
            def task(k):
                # Stagger local Docker cold starts without shrinking the 16 inference slots.
                delay=begun+min(todo.index(k),WORKERS-1)*0.65-time.monotonic()
                if delay>0:time.sleep(delay)
                if meter.stop:return
                row=rows[k]
                name=row["benchmark"]
                def progress(t,status,version=""):
                    with meter.lock:
                        db.execute("INSERT OR REPLACE INTO progress VALUES(?,?,?,?,?,?)",
                                   (k,name,time.time(),t,status,version))
                def checkpoint(step):
                    progress(step["turn"],"playing",step["version"])
                progress(0,"opening")
                try:
                    data=one(k,row,files[name],meter.ask,checkpoint)
                    with meter.lock:
                        db.execute("INSERT INTO done VALUES(?,?,?,?)",(k,name,time.time(),dump(data)))
                        progress(len(data["turns"]),"done",data["initial"])
                        print(k,"done",len(data["turns"]),"decisions",
                              sum(len(t["attempts"]) for t in data["turns"]),"calls",flush=True)
                except BaseException as exc:
                    with meter.lock:
                        db.execute("UPDATE progress SET status=?,t=? WHERE scenario=?",
                                   (type(exc).__name__,time.time(),k))
                        meter.stop = meter.stop or ("inspect "+k)
                        meter.lock.notify_all()
                    raise
            errors=[]
            with ThreadPoolExecutor(WORKERS) as pool:
                jobs={pool.submit(task,k):k for k in todo}
                for f in as_completed(jobs):
                    if f.exception():
                        print(jobs[f],type(f.exception()).__name__,str(f.exception())[:140],flush=True)
                        errors.append(f.exception())
            if errors:raise next((e for e in errors if not isinstance(e,ledger.Halt)),errors[0])
            require(db.execute("SELECT count(*) FROM done").fetchone()[0]==len(rows),"incomplete")
        finally:
            meter.client.close()
            try:meter.refresh()
            finally:ledger.log(**ledger.status(db))


def verify():
    plan.check_images()
    rows=panel()
    with closing(ledger.open_db(ROOT,True)) as db:
        require(db.execute("select v from pin where k='design'").fetchone()[0]==dump(design()),"run changed")
        done=dict(db.execute("select scenario,payload from done"))
    def check(k):
        row=rows[k]
        with closing(ledger.open_db(ROOT,True)) as db:
            result=one(k,row,selected(row["benchmark"]),ledger.offline(db))
            require(dump(result)==done[k],"different replay "+k)
            calls=db.execute("select count(*) from req where state='ok' and scenario like ?",("online/"+k+"/%",)).fetchone()[0]
            require(calls==sum(len(t["attempts"]) for t in result["turns"]),"unattributed response")
            freeze(ROOT/"verified"/(k+".json"),dict(key=k,hash=sha(done[k]),calls=calls))
            print(k,"verified",calls,flush=True)
    with ThreadPoolExecutor(5) as pool:
        list(pool.map(check,sorted(done)))
    print("verified",len(done),"out of",len(rows))


if __name__=="__main__":
    cmd=sys.argv[1]
    if cmd=="live":live()
    elif cmd=="verify":verify()
    elif cmd=="reconcile":billing.reconcile(ROOT)
    elif cmd=="settlement":
        with account():ledger.poll(ROOT)
    elif cmd=="check":print("frozen panel",len(panel()),"prior USD",design()["prior_nano"]/gateway.UNIT)
    else:raise ValueError(cmd)
