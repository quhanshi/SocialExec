"""Meter the original preparation ledger and the main run under a shared limit."""
from contextlib import closing,contextmanager
from pathlib import Path
import os, sys, json, tomllib, time
from socialrsi.experiments.socialexec_loop import ledger, gateway
from ..task_initial import repeat
from .native import HERE,RUN,WORKERS,plan,sha,dump,require
from decimal import Decimal
from .prepare import docs

GW=RUN/"galaxy"
GEN=RUN/"generation"


@contextmanager
def account():
    with closing(ledger.open_db(repeat.ROOT,True)) as db:
        pinned=json.loads(db.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0])
    env='GALAXYWAVE_API_KEY'
    prev=os.environ.get(env)
    try:
        line=Path('llm.toml').read_text(encoding='utf-8-sig').splitlines()[12]
        os.environ[env]=tomllib.loads(line.lstrip('# ').strip())['api_key']
        acct=gateway.safe_account()
        require(ledger.binding(acct)==pinned,'unexpected account')
        yield acct
    finally:
        if prev is None:os.environ.pop(env,None)
        else:os.environ[env]=prev


def manifest(cap):
    files=["native.py","seat.py","prepare.py","panel.csv"]
    return dict(protocol="paired36-model-owned-v1",cap=cap,concurrency=WORKERS,model=plan.MODEL,effort="low",
                max_tokens=32768,temperature="omitted",images=plan.IMAGES,
                source={f:sha((HERE/f).read_bytes()) for f in files},
                documents={n:sha(dump(docs(n))) for n in ("ct","rhs","hanabi")},
                screening="3 tables x 2 programs on 12 separate development episodes each for CT and RHS. "
                   "Maximize mean native score over complete programs after static checks and tests, ties by ID. "
                   "Hanabi fixed to r1_files_brief_C. No baseline results in policy prompts.")


@contextmanager
def live(cap_usd,root=GW):
    cap=gateway.nano(cap_usd)
    require(cap<=gateway.CAP and not (root/'CLOSED').exists(),"budget or closed run")
    if root==GEN:
        first=json.loads((repeat.g.ROOT/'CLOSED').read_bytes())
        last=json.loads((repeat.ROOT/'CLOSED').read_bytes())
        bound=Decimal(first['prior'])+sum(max(Decimal(ch[k]) for k in ('usd','estimated','drop')) for ch in (first,last))
        require(gateway.nano(bound)+cap<=gateway.CAP and cap<=230000000,'prior budget guard')
        print('conservative prior',float(bound),'maximum additional',float(cap_usd),flush=True)
    with ledger.exclusive(root),closing(ledger.open_db(root)) as db:
        with account():
            meter=ledger.Meter(root,db,manifest(cap),cap=cap)
        try:
            yield meter
        finally:
            meter.client.close()
            try:meter.refresh()
            finally:ledger.log(**ledger.status(db))


def status():
    if not (GW/'loop.sqlite3').exists():
        print('No model requests.')
        return
    with closing(ledger.open_db(GW,True)) as db:
        ledger.log(**ledger.status(db))
        print('tokens',list(db.execute('SELECT sum(ni),sum(no),sum(reason) FROM req').fetchone()))
        print('episodes',list(map(tuple,db.execute("SELECT scenario,turn,status FROM progress ORDER BY scenario"))))


def reconcile(root=GW):
    # Hold the full reservation after transport loss even after the wallet has been checked.
    with ledger.exclusive(root),closing(ledger.open_db(root)) as db:
        require(not db.execute("SELECT 1 FROM req WHERE state='held'").fetchone(),"in flight")
        pending=list(db.execute("SELECT * FROM req WHERE state='unknown'"))
        if not pending:return
        with account() as acct:
            require(ledger.binding(acct)==json.loads(db.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0]),'wrong account')
            db.execute("INSERT INTO wallet VALUES(?,?)",(time.time(),str(gateway.balance(acct))))
        for r in pending:
            require(r['http']==0 and r['code'] in ("RemoteProtocolError","ReadTimeout","ConnectTimeout",
                    "WriteTimeout","ReadError","ConnectError") and r['reserved']==gateway.RESERVE
                    and r['ended'] and r['answer'] is None and sha(r['body'])==r['sig'],"check failure")
            key=r['scenario'],r['turn'],r['trial']
            require(db.execute("SELECT count(*) FROM req WHERE scenario=? AND turn=? AND trial=? AND state='unresolved_held'",key).fetchone()[0]<2,"3 transport failures")
            ledger.pin(db,"transport_loss_"+str(r['id']),dict(code=r["code"],sig=r["sig"],reserved=r["reserved"]))
            db.execute("UPDATE req SET state='unresolved_held' WHERE id=?",(r["id"],))
        ledger.log(**ledger.status(db))


if __name__=='__main__':
    cmd=sys.argv[1]
    if cmd=='balance':
        with account() as a:
            amount=gateway.balance(a)
            print('Correct account. Available USD (floor):',int(amount))
    elif cmd=='generate':
        from .prepare import generate
        plan.check_images()
        with live("0.23",GEN) as m:generate(m.ask)
    elif cmd=='status':status()
    elif cmd=='settlement':
        with account():ledger.poll(GW)
        from .audit import audit
        audit()
    elif cmd=='reconcile':
        reconcile(GEN)
        reconcile()
    elif cmd=='remaining':
        from .prepare import generate
        plan.check_images()
        with ledger.exclusive(GEN),closing(ledger.open_db(GEN,True)) as old,live("4.77") as m:
            require(ledger.status(old)['protected']<=0.23,"old holds")
            require(not old.execute("SELECT 1 FROM req WHERE state NOT IN ('ok','unresolved_held','limit','denied')").fetchone(),"reconcile first")
            def combined(k,t,i,messages):
                with m.lock:
                    a=ledger.lookup(old,(k,t,i),gateway.wire(messages,i))
                return a if a is not None else m.ask(k,t,i,messages)
            generate(combined)
    else:raise ValueError(cmd)
