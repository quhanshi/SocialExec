"""Separate $5 receipt journal for this experiment. No other campaign is writable."""
from contextlib import closing, contextmanager, nullcontext
from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal
from threading import Lock
import json
import time

from socialrsi.experiments.socialexec_loop import gateway, ledger
from socialrsi.experiments.socialexec_main import budget
from .inputs import ROOT, require

SITE = ROOT/"paid"
CAP = 5
GROUPS = ("contrast", "shadow", "spontaneous", "offered", "prompted", "extended")


class StudyMeter(budget.CampaignMeter):
    shared_study = True
    site, groups, ceiling_usd, protocol = SITE, GROUPS, CAP, "rhs-shadow-1"

    def settings(self,route):
        require(route=="second","wrong endpoint")
        return self.site, dict(budget.design(route),protocol=self.protocol,cap_usd=self.ceiling_usd)

    @staticmethod
    def bind_account(db):
        return bind(db)


def totals(account):
    snapshot = account._get_json()
    models = [r for r in snapshot["model_stats"] if r["model"] in gateway.ALIASES]
    require(len(models)==1 and snapshot["unit"].upper()=="USD","unexpected account counters")
    row = models[0]
    ni = int(row["total_tokens"])-int(row["output_tokens"])
    require(ni==sum(int(row.get(k) or 0) for k in
                    ("input_tokens","cache_creation_tokens","cache_read_tokens")),"provider token mismatch")
    return dict(requests=row["requests"],ni=ni,no=row["output_tokens"],usd=str(row["cost"]))


def pinned(db,name):
    x = db.execute("SELECT v FROM pin WHERE k=?",(name,)).fetchone()
    return json.loads(x[0]) if x else None


def bind(db):
    account = budget.credentials("second")
    binding = ledger.binding(account)
    with closing(ledger.open_db(budget.ROOT/"judge",True)) as prev:
        require(pinned(prev,"closed") and pinned(prev,"account")==binding,"previous account changed")
    ledger.pin(db,"account",binding)
    return account


@contextmanager
def client(live,study=StudyMeter):
    reads = Lock()
    with ledger.exclusive(study.site) if live else nullcontext(), closing(ledger.open_db(study.site,not live)) as db:
        meter = None
        if live:
            require(not pinned(db,"closed"),"sealed")
            account = study.bind_account(db)
            if not pinned(db,"before"):
                require(not db.execute("SELECT 1 FROM req").fetchone(),"missing start")
                ledger.pin(db,"before",totals(account))
            meter = study(db,"second")

        def ask(label,turn,msg):
            require(label.split("/")[0] in study.groups,"outside this study")
            if live:
                return meter.ask(label,turn,budget.TRIAL,msg)
            body = gateway.wire(msg,budget.TRIAL,byte_limit=budget.INPUT_BYTES)
            # Offline workers share one SQLite statement cache.
            with reads:
                raw = ledger.lookup(db,(label,turn,budget.TRIAL),body)
            require(raw is not None,"missing offline reply "+label)
            return raw
        try:
            yield ask
        finally:
            if meter:
                meter.client.close()
                meter.refresh()
                print(budget.status(db),flush=True)


def run(jobs,work,workers):
    require(1<=workers<=16,"bad worker count")
    with ThreadPoolExecutor(workers) as pool:
        tasks = [pool.submit(work,x) for x in jobs]
        try:
            for i,task in enumerate(as_completed(tasks),1):
                task.result()
                if i%4==0 or i==len(tasks):
                    print("finished",i,len(tasks),flush=True)
        except BaseException:
            for task in tasks:
                task.cancel()
            raise


def settle(db,delta):
    """Only reconcile returned receipts. Keep 100% of every unknown request's hold."""
    s = budget.status(db)
    ok = s["states"]["ok"]
    outstanding = s["states"].get("unresolved_held",0)
    extra = {k:Decimal(delta[k])-Decimal(v) for k,v in
             dict(requests=ok,ni=s["input"],no=s["output"],usd=s["usd"]).items()}
    matched = extra["requests"]==extra["ni"]==extra["no"]==0 and abs(extra["usd"])<Decimal(".000001")
    # A lost reply can be charged. Its identical retry must agree on prompt token count.
    if not matched and outstanding==1 and extra["requests"]==1:
        repeated = db.execute("""SELECT b.ni FROM req a JOIN req b ON a.sig=b.sig AND a.body=b.body
            AND a.scenario=b.scenario AND a.turn=b.turn AND a.trial=b.trial
            WHERE a.state='unresolved_held' AND b.state='ok'""").fetchall()
        matched = (len(repeated)==1 and extra["ni"]==repeated[0][0] and 0<=extra["no"]<=32768
                   and 0<=extra["usd"]<=Decimal(".08"))
    require(matched,"provider counters do not isolate the completed requests")
    rows = db.execute("SELECT id,usd,model,reserved FROM req WHERE state='ok' ORDER BY id").fetchall()
    final = [(gateway.nano(max(Decimal(usd),gateway.estimated_drop(usd,model))),idx)
             for idx,usd,model,_ in rows]
    require(all(0<value<=r[3] for (value,_),r in zip(final,rows,strict=True)),"insufficient hold")
    require(sum(x for x,_ in final)+outstanding*gateway.RESERVE>=gateway.nano(delta["usd"]),"excess debit")
    db.execute("BEGIN IMMEDIATE")
    try:
        db.executemany("UPDATE req SET reserved=? WHERE id=? AND state='ok'",final)
        ledger.pin(db,"settled/"+str(rows[-1][0]),dict(requests=ok,provider=delta,unknown=outstanding))
        db.commit()
    except BaseException:
        db.rollback()
        raise


def account(task,study=StudyMeter):
    with ledger.exclusive(study.site), closing(ledger.open_db(study.site)) as db:
        require(not pinned(db,"closed"),"already sealed")
        acct = study.bind_account(db)
        if task=="recover":
            for r in db.execute("SELECT id,http,code FROM req WHERE state IN ('unknown','held')").fetchall():
                require(r["http"] in (None,0,500,502,503,504,520,524),"inspect charge")
                db.execute("UPDATE req SET state='unresolved_held' WHERE id=?",(r["id"],))
        if task in ("close","settle"):
            s = budget.status(db)
            require(not (set(s["states"])-{"ok","limit","denied","unresolved_held"}),"unsettled")
            require(max(float(s[k]) for k in ("usd","protected","peak_guard","estimated"))<=study.ceiling_usd,"cap exceeded")
            after = totals(acct)
            before = pinned(db,"before")
            db.execute("INSERT INTO wallet VALUES(?,?)",(time.time(),str(gateway.balance(acct))))
            delta = {k:str(Decimal(str(v))-Decimal(str(before[k]))) for k,v in after.items()}
            print("provider change",delta)
            if task=="settle":
                settle(db,delta)
            else:
                ledger.pin(db,"provider_delta",delta)
                ledger.pin(db,"closed",True)
        print(budget.status(db))
