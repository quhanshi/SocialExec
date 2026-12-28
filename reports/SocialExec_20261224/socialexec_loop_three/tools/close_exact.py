"""Seal a matched panel if the usage endpoint serialized binary float noise below 1e-10 USD."""
from pathlib import Path
from contextlib import closing
from decimal import Decimal
from argparse import ArgumentParser
from audit import build, ensure, dump
from socialrsi.experiments.socialexec_loop.ledger import exclusive,open_db,status

parser=ArgumentParser()
parser.add_argument('path',type=Path)
root=parser.parse_args().path.resolve()
with exclusive(root),closing(open_db(root,True)) as db:
    s=status(db)
    a,pairs,events=build(root)
    ensure(a["replay"] and a["finished"]==36 and len(pairs)==36 and sum(r["requests"] for r in pairs)==a["calls"],
           'replay or count mismatch')
    ensure(set(s["states"])<={"ok","limit","denied"} and s["peak"]<=16 and s["peak_guard"]<=5,"unresolved")
    ensure(Decimal(a["estimated"])==Decimal(a["change"])==Decimal(s["estimated"])<=5,"balance mismatch")
    ensure(0<=Decimal(s["drop"])<=5 and abs(Decimal(s["drop"])-Decimal(a["change"]))<Decimal("0.0000000001"),
           "unexpected wallet noise")
    ensure(s["since_last_response"]>=60, "allow delayed postings")
    last=list(db.execute("SELECT val,t FROM wallet ORDER BY rowid DESC LIMIT 2"))
    ensure(len(last)==2 and last[0][0]==last[1][0] and last[0][1]-last[1][1]>=10, "wait for a stable balance")
    with (root/"CLOSED").open("x",encoding="utf8") as f:
        f.write(dump({**s,"audited_usd":a["change"]}))
    print("closed",a["change"],s["states"])
