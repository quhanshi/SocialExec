"""Shared budget for all five experiments. Further work can only spend a settled remainder."""
from contextlib import closing, nullcontext
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import json
from pathlib import Path
import time
from ..paired_native import native as n, billing
from ..paired_native.billing import ledger,gateway
from ..paired_native.run import selected
from ..paired_auto.checks import ROOT as AUTO
from ..paired_auto.control import Delegated
from ..reuse_audit.check import records
from ..paired_native.native import dump, require, sha
from socialrsi.workspace.policy_file import PolicyFile, decode

HERE=Path(__file__).resolve().parent
ROOT=n.RUN.parent/"mechanisms_20261227"
PANEL=n.panel()
CAP=gateway.nano("1.68")
MORE=ROOT/"extension"

def journals():
    return [ROOT]+([MORE] if (MORE/"loop.sqlite3").is_file() else [])

def confirmed(db):
    from decimal import Decimal
    s=ledger.status(db)
    require(set(s["states"])<={"ok","denied","limit"} and s["drop"] is not None,"pending charges")
    require(abs(Decimal(s["drop"])-Decimal(s["estimated"]))<Decimal("0.000001"),"not yet settled")
    return max(gateway.nano(s[k]) for k in ("estimated","drop","usd"))

def budget(root):
    if root==ROOT:return CAP
    with closing(ledger.open_db(ROOT,True)) as db:
        require(db.execute("select v from pin where k='design'").fetchone()[0]==dump(design()),"first journal changed")
        paid=confirmed(db)
        require(json.loads((ROOT/"CLOSED").read_bytes())=={"settled":paid},"first journal not closed")
        return CAP-paid

def write_csv(file, rows):
    cols=list(dict.fromkeys(k for row in rows for k in row))
    with (HERE/file).open("w",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,fieldnames=cols,lineterminator="\n")
        w.writeheader()
        w.writerows(rows)

def message(system,user):
    if "json" not in system.lower():
        system+="\nRespond with one JSON object."
    return [dict(role="system",content=system),dict(role="user",content=user if isinstance(user,str) else dump(user))]

def design():
    prior=json.loads((HERE.parent/"paired_auto/accounting.json").read_bytes())
    require(prior["debit_matches_receipts"] and prior["requests_by_state"]=={"ok":310},"prior incomplete")
    require(gateway.nano(prior["combined_debit_usd"])+CAP<=gateway.CAP,"cumulative budget")
    return dict(protocol="reuse-v1",total_limit=5,additional=CAP,prior=prior["combined_debit_usd"],
                plan=sha((HERE/"PLAN.md").read_bytes()),model=n.plan.MODEL,temperature="omitted",
                max_tokens=32768,effort="low",max_concurrency=n.WORKERS,
                source={g:sha(dump(selected(g))) for g in ("hanabi","rhs","ct")})

def batch(mode,group,jobs,run,workers=16):
    require(mode in ("live","extend","verify"),"use live, extend or verify")
    live=mode!="verify"
    n.plan.check_images()
    location=MORE if mode=="extend" else ROOT
    if mode=="extend":
        require(budget(MORE)>=gateway.RESERVE,"insufficient settled remainder")
        MORE.mkdir(exist_ok=True)
    with (ledger.exclusive(ROOT) if live else nullcontext()),closing(ledger.open_db(location,not live)) as db:
        meter=None
        if live:
            require(not (location/"CLOSED").exists() and not (ROOT/"PAUSE").exists(),"settled or paused")
            with billing.account():
                meter=ledger.Meter(location,db,design(),cap=budget(location))
        else:
            require(db.execute("select v from pin where k='design'").fetchone()[0]==dump(design()),"design mismatch")
        try:
            saved={group+"/"+k:dump(v) for k,v in done(group).items()}
            todo=[k for k in jobs if not live or group+"/"+k not in saved]
            if not todo:return
            begin=time.monotonic()
            def do(k):
                tag=group+"/"+k
                if live:
                    lag=begin+min(todo.index(k),workers-1)*.48-time.monotonic()
                    if lag>0:time.sleep(lag)
                    if meter.stop:raise ledger.Halt(meter.stop)
                from contextlib import ExitStack
                with ExitStack() as stack:
                    readers=[stack.enter_context(closing(ledger.open_db(root,True))) for root in journals()]
                    def request(label,turn,messages):
                        key=(tag+"/"+label,turn,3)
                        for reader in readers:
                            answer=ledger.lookup(reader,key,gateway.wire(messages,3))
                            if answer is not None:return answer
                        require(live,"missing exact request "+tag)
                        return meter.ask(*key,messages)
                    result=run(k,request)
                payload=dump(result)
                if live:
                    with meter.lock:
                        db.execute("INSERT INTO done VALUES(?,?,?,?)",(tag,group,time.time(),payload))
                else:
                    require(saved.get(tag)==payload,"different replay "+tag)
                print(tag,"verified" if not live else "done",flush=True)
            errors=[]
            with ThreadPoolExecutor(min(workers,16)) as pool:
                running={pool.submit(do,k):k for k in todo}
                for f in as_completed(running):
                    if f.exception():
                        e=f.exception()
                        print(running[f],type(e).__name__,str(e)[:155],flush=True)
                        errors.append(e)
            if errors:raise next((e for e in errors if not isinstance(e,ledger.Halt)),errors[0])
        finally:
            if meter:
                meter.client.close()
                try:meter.refresh()
                finally:ledger.log(**ledger.status(db))

def done(group):
    data={}
    for root in journals():
        with closing(ledger.open_db(root,True)) as db:
            for k,t in db.execute("select scenario,payload from done where game=? order by scenario",(group,)):
                key=k[len(group)+1:]
                require(key not in data,"duplicate result")
                data[key]=json.loads(t)
    return data

def status():
    with closing(ledger.open_db(ROOT,True)) as db:
        ledger.log(**ledger.status(db))
        print("saved",dict(db.execute("select game,count(*) from done group by game")))
        for r in db.execute("select substr(scenario,1,instr(scenario,'/')-1),count(*),round(sum(usd),6),sum(ni),sum(no) from req group by 1"):
            print(tuple(r))

if __name__=="__main__":
    import sys
    if sys.argv[1]=="reconcile":billing.reconcile(journals()[-1])
    elif sys.argv[1]=="settle":
        with billing.account():ledger.poll(journals()[-1])
    elif sys.argv[1]=="close":
        root=journals()[-1]
        with ledger.exclusive(ROOT),closing(ledger.open_db(root,True)) as db:
            paid=confirmed(db)
            require(paid<=budget(root),"budget exceeded")
            n.freeze(root/"CLOSED",{"settled":paid})
            print("closed",root.name,"remaining USD",(budget(root)-paid)/gateway.UNIT)
    elif sys.argv[1]=="status":status()
