"""Read only completed receipts and pinned provider totals, with no new requests."""
from collections import defaultdict,Counter
from contextlib import closing
from decimal import Decimal
import json

from .study import Meter,runner,ledger,budget,reconcile,route,require,load,jobs
from .score import export


def audit():
    expected=Counter()
    for stage in ("archive","initial","fresh"):
        for tag,key,arm,_ in jobs(stage):
            r=load(route(tag,key,arm))
            expected.update(a["label"] for a in r["attempts"])
    groups=defaultdict(list)
    with closing(ledger.open_db(Meter.site,True)) as db:
        require(runner.pinned(db,"closed"),"unsealed journal")
        stats=budget.status(db)
        cap=Decimal(str(Meter.ceiling_usd))
        earlier=Decimal(runner.pinned(db,"carried_from"))
        require(runner.pinned(db,"limits")[0]==int(cap*10**9) and
                max(stats["peak_guard"],stats["protected"])<=float(cap) and cap+earlier<=3,"wrong ceiling")
        delta=runner.pinned(db,"provider_delta")
        last,info,_=reconcile.validate_totals(db,delta,Meter)
        require(runner.pinned(db,"ct_reconciled/"+str(last))["provider"]==delta,"provider discrepancy")
        rows=db.execute("SELECT scenario,body,model,ni,no,reason,usd,finish FROM req WHERE state='ok'").fetchall()
        require(len({r["model"] for r in rows})==1 and expected==Counter(r["scenario"] for r in rows)
                and max(expected.values())==1,"orphaned choice or receipt")
        for r in rows:
            body=json.loads(r["body"])
            require(body["reasoning_effort"]=="low" and body["max_tokens"]==32768 and
                    "temperature" not in body,"unexpected sampling")
            arm,tag,key,attempt=r["scenario"].split("/")
            group="fresh" if tag=="fresh" else ("value" if tag.startswith("value_") else "draft")
            groups[(group,arm)].append(r)
        out=[dict(sample=g,arm=a,requests=len(rs),ni=sum(r["ni"] for r in rs),no=sum(r["no"] for r in rs),
                  reason=sum(r["reason"] or 0 for r in rs),usd=str(sum(Decimal(r["usd"]) for r in rs)))
             for (g,a),rs in sorted(groups.items())]
        if info["interrupted_ids"]:
            out.append(dict(sample="interrupted",**info["missing"]))
        out.append(dict(sample="total",**delta))
        export("billing",out)
        print("provider",rows[0]["model"],"states",stats["states"],"peak guarded",stats["peak_guard"])
        print("total prior",earlier,"new",delta,"combined",earlier+Decimal(delta["usd"]))


if __name__=="__main__":
    audit()
