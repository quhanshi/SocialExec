"""Reconcile an interrupted batch against the provider's model-specific counters.

Never infer a per-request price for a missing reply. Only resize the pooled
reservation when ALL dropped prompts have a byte-identical paid retry and the
aggregate request and token counts match the missing prompts.
"""
from contextlib import closing
from decimal import Decimal
import json
from socialrsi.experiments.socialexec_loop import gateway, ledger
from .study import Meter, require, runner


def validate_totals(db, delta, meter=Meter):
    history = db.execute("SELECT id,state,reserved,usd,model,ni,no FROM req ORDER BY id").fetchall()
    require(history and not {r["state"] for r in history}-{"ok","limit","denied","unresolved_held"},
            "unsettled journal")
    paid = [r for r in history if r["state"]=="ok"]
    missing = db.execute("""SELECT a.id,a.reserved,
        (SELECT b.ni FROM req b WHERE b.state='ok' AND b.scenario=a.scenario
         AND b.turn=a.turn AND b.trial=a.trial AND b.sig=a.sig AND b.body=a.body AND b.id>a.id LIMIT 1) AS ni
        FROM req a WHERE a.state='unresolved_held' ORDER BY a.id""").fetchall()
    require(all(r["ni"] and r["ni"]>0 for r in missing),"missing identical retry")
    received = dict(requests=len(paid),ni=sum(r["ni"] for r in paid),no=sum(r["no"] for r in paid),
                    usd=sum(Decimal(r["usd"]) for r in paid))
    extra = {k:Decimal(delta[k])-Decimal(v) for k,v in received.items()}
    n = len(missing)
    require(extra["requests"]==n and extra["ni"]==sum(r["ni"] for r in missing),
            "provider request or input counts differ")
    require(0<=extra["no"]<=32768*n and (0<extra["usd"]<=Decimal(".08")*n if n else
            abs(extra["usd"])<Decimal(".000001")),"provider output or charge outside bounds")
    # Keep the 25% margin until independent subsequent meter reads confirm
    # the same completed charge. Never reduce a live request's reservation.
    pool = gateway.guarded(gateway.nano(extra["usd"])) if n else 0
    ids = [r["id"] for r in missing]
    if n:
        snapshots = [json.loads(row[0]) for row in db.execute(
            "SELECT v FROM pin WHERE k LIKE 'ct_reconciled/%' AND k!=?",("ct_reconciled/"+str(history[-1]["id"]),))]
        previous = [s["missing"] for s in snapshots if s["interrupted_ids"]==ids]
        if len(previous)>=5:
            require(all(Decimal(s[k])==extra[k] for s in previous for k in ("requests","ni","no"))
                    and all(abs(Decimal(s["usd"])-extra["usd"])<Decimal(".000001") for s in previous),
                    "interrupted charge changed")
            # Confirmed pooled amount plus one millidollar for reporting precision.
            pool = min(pool,gateway.nano(extra["usd"]+Decimal(".001")))
        pinned = runner.pinned(db,"ct_reconciled/"+str(history[-1]["id"]))
        if pinned:
            require(pinned["provider"]==delta and pinned["interrupted_ids"]==ids,"snapshot changed")
            pool = pinned["pool_nano"]
    per_slot = (pool+n-1)//n if n else 0
    plan = [(gateway.nano(max(Decimal(r["usd"]),gateway.estimated_drop(r["usd"],r["model"]))),
             r["id"],r["reserved"]) for r in paid]
    plan.extend((per_slot,r["id"],r["reserved"]) for r in missing)
    require(all(0<x<=before+1 for x,_,before in plan),"insufficient prior hold")
    protected = sum(min(x,before) for x,_,before in plan)
    require(gateway.nano(delta["usd"])<=protected<=gateway.nano(meter.ceiling_usd),"insufficient cover")
    receipt = dict(provider=delta,missing={k:str(v) for k,v in extra.items()},
                   interrupted_ids=ids,pool_nano=n*per_slot)
    return history[-1]["id"],receipt,[(min(x,before),idx) for x,idx,before in plan]


def main(meter=Meter):
    with ledger.exclusive(meter.site), closing(ledger.open_db(meter.site)) as db:
        require(not runner.pinned(db,"closed"),"sealed")
        acct = meter.bind_account(db)
        before,now = runner.pinned(db,"before"), runner.totals(acct)
        delta = {k:str(Decimal(str(v))-Decimal(str(before[k]))) for k,v in now.items()}
        print("model charges",delta)
        db.execute("BEGIN IMMEDIATE")
        try:
            # A connection failure happens before request delivery. Only
            # classify it as unbilled if the complete provider delta also
            # equals all known receipts plus the previously confirmed pool.
            pending = db.execute("""SELECT id FROM req WHERE state='unknown'
                AND code='ConnectError' AND http=0 AND ni=0 AND no=0 AND usd IS NULL""").fetchall()
            for (idx,) in pending:
                db.execute("UPDATE req SET state='denied',reserved=0 WHERE id=?",(idx,))
            last,info,plan = validate_totals(db,delta,meter)
            for (idx,) in pending:
                ledger.pin(db,"not_delivered/"+str(idx),dict(reason="ConnectError",provider=delta))
            db.executemany("UPDATE req SET reserved=? WHERE id=?",plan)
            ledger.pin(db,"ct_reconciled/"+str(last),info)
            db.commit()
        except BaseException:
            db.rollback()
            raise
        print("interrupted",info["missing"],"reserved",ledger.status(db)["protected"])


if __name__=="__main__":
    main()
