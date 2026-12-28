"""Keep full USD holds after a network loss. Retry a bounded number of times via the same ledger."""
from contextlib import closing
from pathlib import Path
import os
import sys
import time
import tomllib

from . import online
from .study import GW, BUDGET, gateway, ledger, getpin, require, sha


def protect():
    with ledger.exclusive(GW), closing(ledger.open_db(GW)) as db:
        require(not db.execute("SELECT 1 FROM req WHERE state='held'").fetchone(),"still active")
        rows=list(db.execute("SELECT * FROM req WHERE state='unknown'"))
        if not rows:
            return 0
        require(all(r["http"]==0 and r["code"] in {"RemoteProtocolError","ReadTimeout","ConnectTimeout",
                        "ReadError","ConnectError"} and r["reserved"]==gateway.RESERVE and r["ended"]
                        and r["answer"] is None and sha(r["body"])==r["sig"] for r in rows),
                "inspect nontransport failure")
        env="GALAXYWAVE_API_KEY"
        prev=os.environ.get(env)
        try:
            line=Path("llm.toml").read_text(encoding="utf-8-sig").splitlines()[12]
            os.environ[env]=tomllib.loads(line.lstrip("# ").strip())["api_key"]
            acct=gateway.safe_account()
        finally:
            if prev is None:
                os.environ.pop(env,None)
            else:
                os.environ[env]=prev
        require(ledger.binding(acct)==getpin(db,"account"), "unexpected account")
        db.execute("INSERT INTO wallet VALUES(?,?)",(time.time(),str(gateway.balance(acct))))
        status=ledger.status(db)
        require(max(float(status["drop"]), status["protected"])+gateway.RESERVE/gateway.UNIT<=BUDGET/gateway.UNIT,
                "insufficient remaining budget")
        for r in rows:
            failures=db.execute("SELECT count(*) FROM req WHERE scenario=? AND turn=? AND trial=? AND state='unresolved_held'",
                                (r["scenario"],r["turn"],r["trial"])).fetchone()[0]
            require(failures<2, "three consecutive losses on one prompt")
            ledger.pin(db,"transport_loss_"+str(r["id"]),dict(code=r["code"],signature=r["sig"],
                     original=r["state"],reserved=r["reserved"],wallet_drop=status["drop"]))
            db.execute("UPDATE req SET state='unresolved_held' WHERE id=? AND state='unknown'",(r["id"],))
        require(ledger.status(db)["protected"]==status["protected"], "lost the original reserve")
        print("kept full holds",len(rows),"USD protected",status["protected"],flush=True)
        return len(rows)


def run(block,workers):
    protect()
    for retry in range(16):
        try:
            online.run(True,block,workers)
            return
        except ledger.Halt:
            if not protect():
                raise
            time.sleep(min(45,5+retry*4))
    raise RuntimeError("unstable gateway")


if __name__=="__main__":
    require(len(sys.argv)==3,"BLOCK WORKERS")
    run(int(sys.argv[1]),int(sys.argv[2]))
