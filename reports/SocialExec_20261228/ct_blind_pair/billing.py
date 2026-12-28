"""Verify exact wire payloads and settled model counts before closing this journal."""
import argparse
import json
from collections import Counter,defaultdict
from contextlib import closing, nullcontext
from decimal import Decimal

from socialrsi.experiments.socialexec_main import budget
from .pairs import ROOT,require,load,dump,sha
from .study import APPROVED_TOTAL,ShortPacketMeter,Meter,ledger,previous,reconcile,runner,route,jobs,one
from .score import export


def audit(seal):
    Meter.ceiling_usd=APPROVED_TOTAL
    expected=Counter()
    tasks=jobs("all")
    require(len(tasks)==92,"expected both orders for 46 pairs")
    with runner.client(False,Meter) as ask:
        for pair,order in tasks:
            result=load(route(pair,order))
            require(result==one(ask,pair,order),"prediction replay mismatch")
            expected.update(a["label"] for a in result["attempts"])
    with ledger.exclusive(Meter.site) if seal else nullcontext(), closing(ledger.open_db(Meter.site,not seal)) as db:
        if seal:
            db.execute("BEGIN IMMEDIATE")
            require(not runner.pinned(db,"closed"),"already sealed")
        else:
            require(runner.pinned(db,"closed"),"unsealed journal")
        with closing(ledger.open_db(previous.Meter.site, True)) as prev:
            require(runner.pinned(prev,"closed") and runner.pinned(prev,"account")==runner.pinned(db,"account"),
                    "changed or unsealed previous account")
        require(runner.pinned(db,"packets")==sha(dump(load(ROOT/"manifest.json"))),"manifest drift")
        require(runner.pinned(db,"limits")==[10**9,100_000_000,"1.25"],"unexpected initial terms")
        grant=runner.pinned(db,"approved_completion")
        require(grant==dict(original_cap=1.0,total_cap=APPROVED_TOTAL,workers=16,remaining_max=13,
                            request_hold=ShortPacketMeter.request_hold),"wrong completion terms")
        start=min(int(row[0].split("/")[-1]) for row in db.execute(
            "SELECT k FROM pin WHERE k LIKE 'short_request_limit/%'"))
        original=db.execute("SELECT count(distinct scenario) FROM req WHERE id<=? AND state='ok' AND "+
                            "scenario LIKE '%/r0'",(start,)).fetchone()[0]
        require(0<len(tasks)-original<=grant["remaining_max"] and
                runner.pinned(db,"ct_reconciled/"+str(start)) is not None,"missing transition")
        require(not db.execute("SELECT 1 FROM req WHERE id>? AND length(cast(body AS blob))>4096",
                               (start,)).fetchone(),"oversized completion request")
        prior_peak=db.execute("SELECT max(protected) FROM usage_log WHERE t < "+
                              "(SELECT min(started) FROM req WHERE id>?)",(start,)).fetchone()[0]
        require(prior_peak<=10**9,"pre-extension limit exceeded")
        stats=budget.status(db)
        require(max(float(stats[k]) for k in ("usd","estimated","protected","peak_guard"))<=APPROVED_TOTAL,
                "limit exceeded")
        last=db.execute("SELECT max(id) FROM req").fetchone()[0]
        key="ct_reconciled/"+str(last)
        saved=runner.pinned(db,key)
        require(saved is not None,"reconcile after last request first")
        delta=saved["provider"]
        end,receipt,reserves=reconcile.validate_totals(db,delta,Meter)
        require(end==last and receipt==saved and Decimal(delta["usd"])<=Decimal(str(APPROVED_TOTAL)),
                "inconsistent provider data")
        required=dict((i,x) for x,i in reserves)
        require(all(required[i]==v for i,v in db.execute("SELECT id,reserved FROM req"+
                " WHERE state IN ('ok','unresolved_held')")),"missing cost protection")
        rows=db.execute("SELECT scenario,model,finish,body,ni,no,reason,usd FROM req WHERE state='ok'").fetchall()
        require(len(set(r["model"] for r in rows))==1 and max(expected.values())==1 and
                Counter(r["scenario"] for r in rows)==expected,"receipt mismatch")
        buckets=defaultdict(list)
        for row in rows:
            body=json.loads(row["body"])
            require("temperature" not in body and body["reasoning_effort"]=="low" and
                    body["max_tokens"]==32768,"sampling mismatch")
            order,tag,_,attempt=row["scenario"].split("/")
            buckets[(tag,order,attempt)].append(row)
        out=[dict(stage=t,order=o,attempt=a,requests=len(rs),ni=sum(r["ni"] for r in rs),
                  no=sum(r["no"] for r in rs),reason=sum(r["reason"] or 0 for r in rs),
                  usd=str(sum(Decimal(r["usd"]) for r in rs))) for (t,o,a),rs in sorted(buckets.items())]
        if saved["interrupted_ids"]:
            out.append(dict(stage="interrupted",**saved["missing"]))
        out.append(dict(stage="total",**delta))
        if seal:
            ledger.pin(db,"closed_from",key)
            ledger.pin(db,"provider_delta",delta)
            ledger.pin(db,"closed",True)
            db.commit()
        require(delta==runner.pinned(db,"provider_delta"),"final debit changed")
        export("billing",out)
        print(rows[0]["model"],stats["states"],"peak guarded",stats["peak_guard"],"provider",delta)


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--seal",action="store_true")
    audit(cli.parse_args().seal)
