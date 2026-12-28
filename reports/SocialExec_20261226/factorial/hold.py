"""Reconcile a transport loss. Keep its full reserve, even after a successful retry."""
from contextlib import closing
import os
from pathlib import Path
import time
import tomllib
from socialrsi.experiments.socialexec_loop import ledger, gateway
from socialrsi.experiments.socialexec_loop.plan import require, dump
from .draft import TARGET, CAP


def reconcile():
    with ledger.exclusive(TARGET), closing(ledger.open_db(TARGET)) as db:
        require(not db.execute("SELECT 1 FROM req WHERE state='held'").fetchone(),"still running")
        rows=db.execute("SELECT id,http,code,reserved,ended,answer FROM req WHERE state='unknown'").fetchall()
        require(rows and all(http==0 and code in {"RemoteProtocolError","ReadTimeout","ConnectTimeout"}
                            and reserve==gateway.RESERVE and end and msg is None
                            for _,http,code,reserve,end,msg in rows),"inspect before reconciling")
        line=Path("llm.toml").read_text(encoding="utf-8-sig").splitlines()[12]
        os.environ["GALAXYWAVE_API_KEY"]=tomllib.loads(line.lstrip("# ").strip())["api_key"]
        acct=gateway.safe_account()
        del os.environ["GALAXYWAVE_API_KEY"]
        require(dump(ledger.binding(acct))==db.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0],
                "different account")
        db.execute("INSERT INTO wallet VALUES(?,?)",(time.time(),str(gateway.balance(acct))))
        status=ledger.status(db)
        require(max(float(status["drop"]),status["protected"])<CAP/gateway.UNIT, "no budget")
        for r in rows:
            key=r["id"]
            ledger.pin(db,"transport_loss_"+str(key),dict(id=key,original="unknown",code=r["code"],
                                                           reserve=r["reserved"],drop=status["drop"]))
            db.execute("UPDATE req SET state='unresolved_held' WHERE id=? AND state='unknown'", (key,))
        require(ledger.status(db)["protected"]==status["protected"],"lost reserve")
        ledger.log(**ledger.status(db))


if __name__=="__main__":
    reconcile()
