"""Two conditionally independent prompts per action pair; no trajectories are read here."""
import argparse
import json
from contextlib import closing, nullcontext
from decimal import Decimal
import time
import httpx

from socialrsi.workspace.policy_file import decode
from socialrsi.experiments.socialexec_loop import ledger
from ..ct_downside import study as previous
from ..ct_compare import reconcile
from ..shadow import runner
from .pairs import (ROOT, ORDERS, flipped, frozen, messages, native, require, load, save, sha, dump)

APPROVED_TOTAL = 1.50


class ConnectingClient:
    """Retry transport setup only. Any failure after connecting stays with the ledger."""
    def __init__(self,client):
        self.client=client

    def post(self,*args,**kwargs):
        for delay in (1,3,None):
            try:
                return self.client.post(*args,**kwargs)
            except (httpx.ConnectError,httpx.ConnectTimeout):
                if delay is None:
                    raise
                time.sleep(delay)

    def close(self):
        self.client.close()


class Meter(previous.prior.Meter):
    site = ROOT/"paid"
    groups = ORDERS
    protocol = "ct-anonymous-pair-1"
    ceiling_usd = 0

    def __init__(self,db,route):
        super().__init__(db,route)
        self.client.timeout=httpx.Timeout(720,connect=60)
        self.client=ConnectingClient(self.client)

    @staticmethod
    def bind_account(db):
        account = previous.prior.Meter.bind_account(db)
        with closing(ledger.open_db(previous.Meter.site, True)) as prior:
            require(runner.pinned(prior,"closed") and runner.pinned(prior,"account")==ledger.binding(account),
                    "previous account not matched and closed")
            amount = Decimal(runner.pinned(prior,"provider_delta")["usd"])
            amount += Decimal(runner.pinned(prior,"carried_from"))
            require(amount==Decimal("2.3727263288"), "prior cost changed")
            require(Meter.ceiling_usd==APPROVED_TOTAL, "authorized budget changed")
            require(runner.pinned(db,"limits")==[10**9,100000000,"1.25"],"missing original terms")
            ledger.pin(db,"approved_completion",dict(original_cap=1.0,total_cap=APPROVED_TOTAL,
                       workers=16,remaining_max=13,request_hold=52_000_000))
            ledger.pin(db,"carried_from",str(amount))
            ledger.pin(db,"packets",sha(dump(load(ROOT/"manifest.json"))))
        return account


class ShortPacketMeter(Meter):
    """Finish short, previously quoted requests after a full reconciliation."""
    # 2x the fitted rate, which also covers the earlier higher rate, plus the usual 25%.
    # 8,192 input tokens is twice the whole wire byte bound; max output stays 32,768.
    request_hold = 52_000_000

    def settings(self,route):
        # Keep the original campaign manifest immutable. The completion grant is additive.
        folder, config = super().settings(route)
        return folder, dict(config,cap_usd=1.0)

    def __init__(self,db,route):
        from socialrsi.experiments.socialexec_loop import gateway
        last=db.execute("SELECT max(id) FROM req").fetchone()[0]
        info=runner.pinned(db,"ct_reconciled/"+str(last))
        require(info and gateway.nano(info["provider"]["usd"])<=gateway.nano(self.ceiling_usd) and
                self.ceiling_usd in (1.0,APPROVED_TOTAL) and route=="second","settle first")
        require(gateway.guarded(gateway.nano(Decimal(2)*(8192+4*32768)/6700000))<=self.request_hold,
                "inadequate coverage")
        ledger.pin(db,"short_request_limit/"+str(last),
                   dict(hold=self.request_hold,max_wire_bytes=4096,output_limit=32768,concurrency=16))
        super().__init__(db,route)
        if self.ceiling_usd==APPROVED_TOTAL:
            grant=runner.pinned(db,"approved_completion")
            require(grant and grant["total_cap"]==APPROVED_TOTAL and grant["request_hold"]==self.request_hold
                    and grant["workers"]==16,"check completion grant")
            self.cap=self.ceiling=gateway.nano(grant["total_cap"])
            self.refresh()

    def encode(self,messages,trial):
        from socialrsi.experiments.socialexec_loop import gateway
        require(trial==3,"unexpected output limit")
        with self.lock:
            history=self.db.execute("SELECT ni,no,hit,usd,model FROM req WHERE state='ok'").fetchall()
        require(len(history)>=75,"insufficient cost data")
        for i,o,h,usd,model in history:
            estimated=(i-Decimal("0.98")*h+4*o)/6700000
            require(model=="deepseek-v4-1-flash-261214" and 0<=h<=i<=8192 and 0<=o<=32768 and
                    abs(Decimal(usd)-estimated)<=Decimal("0.00000001"),"rate or model changed")
        return gateway.wire(messages,trial,byte_limit=4096)


def route(pair, order):
    return ROOT/"estimates"/order/(pair["uid"]+".json")


def confirmed_quiet(db,delta,stamp):
    """Remote disconnects may arrive after HTTP submission. Wait out the full request
    deadline and compare separated model-counter reads before testing a zero debit."""
    latest=db.execute("SELECT max(started) FROM req").fetchone()[0]
    last=db.execute("SELECT max(id) FROM req").fetchone()[0]
    history=[json.loads(r[0]) for r in db.execute(
        "SELECT v FROM pin WHERE k LIKE ?",(f"quiet/{last}/%",))]
    return (stamp-latest>=720 and bool(history) and all(r["provider"]==delta for r in history)
            and stamp-min(r["at"] for r in history)>=120)


def settle(observe=False):
    """Release connection-stage holds only after exact model-specific reconciliation."""
    with ledger.exclusive(Meter.site),closing(ledger.open_db(Meter.site)) as db:
        require(not runner.pinned(db,"closed"),"sealed")
        account=Meter.bind_account(db)
        before,after=runner.pinned(db,"before"),runner.totals(account)
        delta={k:str(Decimal(str(v))-Decimal(str(before[k]))) for k,v in after.items()}
        print("provider",delta,flush=True)
        stamp=time.time()
        require(not db.execute("SELECT count(*) FROM req WHERE state='held'").fetchone()[0],"responses in flight")
        if observe:
            last=db.execute("SELECT max(id) FROM req").fetchone()[0]
            ledger.pin(db,f"quiet/{last}/{stamp}",dict(at=stamp,provider=delta))
            print("wait and counter checks",confirmed_quiet(db,delta,stamp))
            return
        db.execute("BEGIN IMMEDIATE")
        pending=db.execute("""SELECT id,code FROM req WHERE state='unknown' AND
            code IN ('ConnectError','ConnectTimeout') AND http=0 AND ni=0 AND no=0 AND usd IS NULL""").fetchall()
        interrupted=db.execute("""SELECT id,code FROM req WHERE state='unknown' AND
            code='RemoteProtocolError' AND http=0 AND ni=0 AND no=0 AND usd IS NULL""").fetchall()
        if interrupted:
            require(confirmed_quiet(db,delta,stamp),"check delayed charges first")
            pending.extend(interrupted)
        # Until validate_totals returns successfully, none of the following is committed.
        for idx,code in pending:
            db.execute("UPDATE req SET state='denied',reserved=0 WHERE id=?",(idx,))
            source="no_debit_observed/" if code=="RemoteProtocolError" else "not_delivered/"
            ledger.pin(db,source+str(idx),dict(reason=code,provider=delta,at=stamp))
        last,info,plan=reconcile.validate_totals(db,delta,Meter)
        db.executemany("UPDATE req SET reserved=? WHERE id=?",plan)
        ledger.pin(db,"ct_reconciled/"+str(last),info)
        db.commit()
        print("unbilled connection failures",len(pending),"held",ledger.status(db)["protected"])


def redeliver():
    """Keep the entire lost request covered. Only release confirmed receipts' margins."""
    from socialrsi.experiments.socialexec_loop import gateway
    with ledger.exclusive(Meter.site),closing(ledger.open_db(Meter.site)) as db:
        require(not runner.pinned(db,"closed"),"sealed")
        account=Meter.bind_account(db)
        before,after=runner.pinned(db,"before"),runner.totals(account)
        delta={k:str(Decimal(str(v))-Decimal(str(before[k]))) for k,v in after.items()}
        states=dict(db.execute("SELECT state,count(*) FROM req GROUP BY state"))
        require(set(states)<={"ok","unresolved_held","limit","denied"} and
                states.get("unresolved_held")==1,"not a single interrupted request")
        row=db.execute("SELECT * FROM req WHERE state='unresolved_held'").fetchone()
        require(row["reserved"]==gateway.RESERVE and row["code"]=="RemoteProtocolError","missing full hold")
        readings=[json.loads(r[0]) for r in db.execute(
            "SELECT v FROM pin WHERE k LIKE ?",("quiet/"+str(row["id"])+"/%",))]
        require(readings and all(r["provider"]==delta for r in readings),"unstable debit")
        status=runner.budget.status(db)
        extra={k:Decimal(delta[k])-Decimal(str(v)) for k,v in dict(
            requests=states["ok"],ni=status["input"],no=status["output"],usd=status["usd"]).items()}
        require(extra["requests"]==1 and 0<extra["ni"]<=4096 and 0<extra["no"]<=32768 and
                0<extra["usd"]<=Decimal(".08"),"unmatched model counters")
        confirmed=[]
        for r in db.execute("SELECT * FROM req WHERE state='ok'"):
            amount=gateway.nano(max(Decimal(r["usd"]),gateway.estimated_drop(r["usd"],r["model"])))
            require(0<amount<=r["reserved"],"receipt exceeds hold")
            confirmed.append((amount,r["id"]))
        protected=sum(u for u,i in confirmed)+row["reserved"]
        require(gateway.nano(delta["usd"])<=protected and
                protected+gateway.RESERVE<=gateway.nano(Meter.ceiling_usd),"insufficient retry budget")
        order,group,uid,attempt=row["scenario"].split("/")
        pair,order=next((p,o) for p,o in jobs(group) if p["uid"]==uid and o==order)
        require(attempt=="r0" and row["body"]==gateway.wire(messages(pair,order),row["trial"],
                byte_limit=4096) and not route(pair,order).exists(),"changed retry")
        db.execute("BEGIN IMMEDIATE")
        db.executemany("UPDATE req SET reserved=? WHERE id=? AND state='ok'",confirmed)
        ledger.pin(db,"confirmed_only/"+str(row["id"]),dict(provider=delta,held=row["reserved"]))
        db.commit()
        print("provider",delta,"including interruption, protected with retry",protected+gateway.RESERVE,flush=True)
    with runner.client(True,Meter) as ask:
        save(route(pair,order),one(ask,pair,order))


def parse(raw, pair, order):
    obj = decode(raw)
    if set(obj)!={"A","B"}:
        raise ValueError("two forecasts required")
    values = [obj["A"],obj["B"]]
    if flipped(pair,order):
        values.reverse()
    for value, action in zip(values,pair["data"]["candidates"],strict=True):
        if action["forecast_required"]:
            if not native.decision.probability(value):
                raise ValueError("invalid probability")
        elif value is not None:
            raise ValueError("expected null for immediate result")
    return values


def one(ask,pair,order):
    attempts = []
    for i in range(3):
        msg = messages(pair,order,i>0)
        label = f"{order}/{pair['group']}/{pair['uid']}/r{i}"
        raw = ask(label,1,msg)
        attempts.append(dict(label=label,prompt=sha(dump(msg)),reply=sha(raw)))
        try:
            values = parse(raw,pair,order)
        except (ValueError,TypeError,RecursionError,OverflowError):
            continue
        return dict(uid=pair["uid"], order=order, flip=flipped(pair,order), forecasts=values, attempts=attempts)
    raise RuntimeError("invalid response "+label)


def jobs(stage):
    pairs,_=frozen()
    selected=[p for p in pairs if p["group"]==stage or stage=="all"]
    # Interleave the two orders so elapsed time does not identify the condition.
    return [(p,o) for p in selected for o in ORDERS]


def run(args):
    tasks=jobs(args.stage)
    print(args.stage,"tasks",len(tasks),flush=True)
    def fake(label,turn,msg):
        data=json.loads(msg[1]["content"])
        return dump({k:.5 if data[k]["forecast_required"] else None for k in ("A","B")})
    if args.short:
        require(args.task=="play" and args.workers<=16 and
                sum(not route(p,o).exists() for p,o in tasks)<=13,"only the authorized remaining requests")
    meter=ShortPacketMeter if args.short else Meter
    with nullcontext(fake) if args.task=="smoke" else runner.client(args.task=="play",meter) as ask:
        def worker(job):
            pair,order=job
            path=route(pair,order)
            if path.is_file() and args.task=="play":
                saved=load(path)
                require(saved["uid"]==pair["uid"] and saved["order"]==order and
                        saved["attempts"][0]["prompt"]==sha(dump(messages(pair,order))),"stale output")
                return
            result=one(ask,pair,order)
            if args.task=="verify":
                require(load(path)==result,"recorded estimate changed")
            if args.task=="play":
                save(path,result)
        runner.run(tasks,worker,args.workers)


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("task",choices=("smoke","verify","play","reconcile","observe","recover","redeliver"))
    cli.add_argument("--stage",choices=("fresh","extra","all"),default="all")
    cli.add_argument("--workers",type=int,default=16,choices=range(1,17))
    cli.add_argument("--cap",type=float,default=0)
    cli.add_argument("--short",action="store_true")
    opts=cli.parse_args()
    if opts.task not in ("smoke","verify"):
        require(opts.cap==APPROVED_TOTAL,"specify authorized ceiling")
        if opts.task=="play":
            require(opts.short,"finish using the approved short inputs")
        Meter.ceiling_usd=opts.cap
    if opts.task in ("reconcile","observe"):
        settle(opts.task=="observe")
    elif opts.task=="recover":
        runner.account(opts.task,Meter)
    elif opts.task=="redeliver":
        redeliver()
    else:
        run(opts)
