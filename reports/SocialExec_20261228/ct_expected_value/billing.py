"""Reconcile the sealed TokenKey ledger with decisions, without any network access."""
from collections import Counter, defaultdict
from contextlib import closing
from decimal import Decimal
import json

from .offline import export
from .study import ARMS, Meter, ROOT, budget, ledger, load, reconcile, require, runner


def audit():
    expected = Counter()
    paired_labels=[]
    for key in load(ROOT/"ready.json")["packets"]:
        tag, case = key.split("/")
        for arm in ARMS:
            labels=[]
            for sample in (tag,tag+"_repeat"):
                result = load(ROOT/"choices"/sample/arm/(case+".json"))
                expected.update(item["label"] for item in result["attempts"])
                labels.append(result["attempts"][0]["label"])
            paired_labels.append(labels)
    require(len(paired_labels)==166 and len(expected)>=332 and max(expected.values())==1, "incomplete decision logs")
    with closing(ledger.open_db(Meter.site, True)) as db:
        require(runner.pinned(db,"closed"), "seal the journal before final accounting")
        cap = runner.pinned(db,"limits")[0]
        stats = budget.status(db)
        require(cap==3_000_000_000 and max(stats["peak_guard"],stats["protected"])<=3, "wrong cap")
        Meter.ceiling_usd = cap / 1e9
        delta = runner.pinned(db,"provider_delta")
        last, info, _ = reconcile.validate_totals(db,delta,Meter)
        pin = runner.pinned(db,"ct_reconciled/"+str(last))
        require(pin and pin["provider"]==delta,"provider delta changed")
        groups = defaultdict(list)
        rows = db.execute("""SELECT scenario,turn,body,model,ni,no,reason,usd
                             FROM req WHERE state='ok' ORDER BY id""").fetchall()
        for r in rows:
            body = json.loads(r["body"])
            require("temperature" not in body and body["reasoning_effort"]=="low"
                    and body["max_tokens"]==32768,"unexpected model parameters")
            groups["/".join(r["scenario"].split("/")[:2])].append(r)
        require(Counter(r["scenario"] for r in rows if r["scenario"]!="valuation/ct")==expected,
                "missing or unassigned paid reply")
        payload={r["scenario"]:r["body"] for r in rows}
        require(all(a!=b and payload[a]==payload[b] for a,b in paired_labels),
                "changed or reused request in second sample")
        require(len({r["model"] for r in rows})==1,"mixed models")
        out = [dict(group=g,requests=len(items),ni=sum(r["ni"] for r in items),
                    no=sum(r["no"] for r in items),reason=sum(r["reason"] or 0 for r in items),
                    usd=str(sum(Decimal(r["usd"]) for r in items))) for g,items in sorted(groups.items())]
        if info["interrupted_ids"]:
            out.append(dict(group="lost_replies",**info["missing"]))
        out.append(dict(group="total",**delta))
        export("billing",out)
        print(rows[0]["model"], "peak guarded",stats["peak_guard"], "states",stats["states"])
        for row in out:
            print(row)


if __name__=="__main__":
    audit()
