"""Close an idle billing interval before resuming. Preserve original holds and all wire evidence.

Applies only to the observed simultaneous transport loss. Incoming and outgoing USD are
matched at two independent stable checkpoints. No unknown request is relabelled a success.
This command performs no network operations.
"""
from contextlib import closing
from decimal import Decimal
import sqlite3

from socialrsi.experiments.socialexec_loop import ledger, gateway
from socialrsi.experiments.socialexec_loop.plan import require, sha
from .draft import TARGET

D=Decimal


def settle():
    with ledger.exclusive(TARGET),closing(ledger.open_db(TARGET)) as db:
        rows=list(db.execute("SELECT * FROM req ORDER BY id"))
        require(len(rows)==687 and rows[-1]["id"]==687,"only this idle checkpoint")
        require(not db.execute("SELECT 1 FROM pin WHERE k='closed_interval_687'").fetchone(),"already closed")
        wallets=list(db.execute("SELECT t,val FROM wallet ORDER BY rowid"))
        start=wallets[10]
        require(start["val"]==wallets[11]["val"] and rows[247]["ended"]<start["t"]<rows[248]["started"],
                "unexpected first balance boundary")
        stop=wallets[-1]
        require(stop["t"]-wallets[23]["t"]>=310 and stop["t"]-max(r["ended"] for r in rows)>=500
                and stop["val"]==wallets[23]["val"], "wait for a second settled balance")
        require(all(r["state"] in ("ok","unresolved_held") for r in rows),"pending or unverified charge")
        old_losses=[r["id"] for r in rows[:248] if r["state"]!="ok"]
        lost=[r for r in rows[248:] if r["state"]!="ok"]
        require(old_losses==[65] and len(lost)==12 and
                max(r["ended"] for r in lost)-min(r["ended"] for r in lost)<2,"wrong loss group")
        require(all(r["http"]==0 and r["code"]=="RemoteProtocolError" and r["reserved"]==gateway.RESERVE
                    and r["answer"] is None and r["usd"] is None for r in lost),"unexpected loss")
        debit=D(start["val"])-D(stop["val"])
        invoiced=sum(gateway.estimated_drop(r["usd"],r["model"]) for r in rows[248:] if r["state"]=="ok")
        require(abs(invoiced-debit)<D("0.00000001"),"balance differs from successful receipts")
        # Independent snapshot in the same private run directory. Nothing from it goes in reports.
        dest=TARGET/"before_settlement_687.sqlite3"
        require(not dest.exists(),"preserve existing snapshot")
        with closing(sqlite3.connect(dest)) as backup:
            db.backup(backup)
            require(backup.execute("PRAGMA integrity_check").fetchone()[0]=="ok","bad snapshot")
        receipt=dict(start=248,end=687,readings=[wallets[23]["t"],stop["t"]],debit=str(debit),quoted=str(invoiced),
                     losses=[r["id"] for r in lost],snapshot=sha(dest.read_bytes()),retained_per_loss=20_000_000)
        # The first loss still holds its full 0.10. For this matched interval only,
        # retain 0.02 extra per transport loss. All future calls use normal holds.
        db.execute("BEGIN IMMEDIATE")
        try:
            db.execute("CREATE TABLE reserve_687 AS SELECT id,reserved AS original FROM req WHERE id>248")
            for r in rows[248:]:
                if r["state"]=="ok":
                    cost=max(gateway.nano(r["usd"]),gateway.nano(gateway.estimated_drop(r["usd"],r["model"])))
                    require(0<cost<=r["reserved"],"receipt discrepancy")
                else:
                    cost=receipt["retained_per_loss"]
                db.execute("UPDATE req SET reserved=? WHERE id=?",(cost,r["id"]))
            ledger.pin(db,"closed_interval_687",receipt)
            retained=db.execute("SELECT SUM(reserved) FROM req").fetchone()[0]
            require(retained>gateway.nano(D(wallets[0]["val"])-D(stop["val"]))+300_000_000,
                    "insufficient margin")
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        print("balanced interval",str(debit),"retained USD",retained/gateway.UNIT)


def confirmed_prefix():
    """Settle only previously successful receipts matched to a wallet checkpoint."""
    with ledger.exclusive(TARGET), closing(ledger.open_db(TARGET)) as db:
        require((TARGET/"PAUSE").exists(),"pause first")
        require(not db.execute("SELECT 1 FROM pin WHERE k='paid_checkpoint'").fetchone(),"already settled")
        rows=list(db.execute("SELECT * FROM req ORDER BY id"))
        require(not any(r["state"]!="ok" for r in rows[687:]),"unresolved new request")
        wallets=list(db.execute("SELECT t,val FROM wallet ORDER BY rowid"))
        require(wallets[23]["val"]==wallets[24]["val"]==wallets[25]["val"],"wrong opening debit")
        held=sum(r["reserved"] for r in rows if r["state"]!="ok")
        require(held==340_000_000,"do not change loss reserves")
        debit=D(wallets[24]["val"])-D(wallets[-1]["val"])
        extra=D(0)
        matched=[]
        for r in sorted(rows[687:],key=lambda r:(r["ended"],r["id"])):
            extra+=gateway.estimated_drop(r["usd"],r["model"])
            matched.append(r)
            if abs(extra-debit)<D("0.00000001"): break
        require(debit>0 and abs(extra-debit)<D("0.00000001"),"no matching receipts")
        initial=[r for r in rows[:248] if r["state"]=="ok"]
        initial_charge=sum(gateway.estimated_drop(r["usd"],r["model"]) for r in initial)
        first_debit=D(wallets[0]["val"])-D(wallets[10]["val"])
        require(len(initial)==247 and D(0)<=first_debit-initial_charge<D("0.10"),"first loss not covered")
        dest=TARGET/"before_paid_checkpoint.sqlite3"
        require(not dest.exists(),"backup already present")
        with closing(sqlite3.connect(dest)) as backup:
            db.backup(backup)
            require(backup.execute("PRAGMA integrity_check").fetchone()[0]=="ok","snapshot")
        db.execute("BEGIN IMMEDIATE")
        try:
            db.execute("CREATE TABLE confirmed_paid(id INTEGER PRIMARY KEY, original INTEGER, settled INTEGER)")
            for r in initial+matched:
                cost=max(gateway.nano(r["usd"]),gateway.nano(gateway.estimated_drop(r["usd"],r["model"])))
                require(r["state"]=="ok" and 0<cost<=r["reserved"],"invalid receipt")
                db.execute("INSERT INTO confirmed_paid VALUES(?,?,?)",(r["id"],r["reserved"],cost))
                db.execute("UPDATE req SET reserved=? WHERE id=? AND state='ok'",(cost,r["id"]))
            ledger.pin(db,"paid_checkpoint",dict(snapshot=sha(dest.read_bytes()),first=str(first_debit),
                       matched_debit=str(debit),matched_receipts=len(matched),held_for_losses=held))
            total=db.execute("SELECT SUM(reserved) FROM req").fetchone()[0]
            require(total>=gateway.nano(D(wallets[0]["val"])-D(wallets[-1]["val"]))+300_000_000,
                    "insufficient reserve")
            require(db.execute("SELECT SUM(reserved) FROM req WHERE state!='ok'").fetchone()[0]==held,
                    "loss reserves changed")
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        print("matched",len(initial)+len(matched),"successful receipts; retained",total/gateway.UNIT)


if __name__=="__main__":
    import sys
    (confirmed_prefix if "--paid" in sys.argv else settle)()
