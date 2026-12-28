"""Check release hashes, matched scores, trigger accounting and fees offline with just Python."""
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from hashlib import sha256
import csv
import json

here = Path(__file__).resolve().parent.parent
folder = here/"data"


def rows(name):
    with (folder/name).open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))


def check(ok, why):
    if not ok:
        raise RuntimeError(why)


def run():
    with (here/"proof.csv").open(encoding="utf-8-sig",newline="") as f:
        for r in csv.DictReader(f):
            path = here/r["path"]
            check(path.resolve().is_relative_to(here) and sha256(path.read_bytes()).hexdigest()==r["sha256"],
                  "report changed: "+r["path"])
    meta=json.loads((folder/"summary.json").read_bytes())
    proof=json.loads((folder/"replay.json").read_bytes())
    pairs=rows("pairs.csv")
    turns=rows("turns.csv")
    reqs=rows("invoices.csv")
    check(len(pairs)==len(set(t["case"] for t in pairs))==36,"opening count")
    check(set(proof["exact"])==set(t["case"] for t in pairs) and meta["closed"],"closure proof")
    for k,r in meta["by_game"].items():
        cells=[x for x in pairs if x["game"]==k]
        events=[x for x in turns if x["game"]==k]
        check(len(cells)==12 and len(events)==r["turns"],"game count")
        for x in cells:
            check(float(x["loop"])-float(x["base"])==float(x["delta"]),"delta")
            steps=[t for t in events if t["case"]==x["case"]]
            check([int(t["turn"]) for t in steps]==list(range(1,int(x["n"])+1)),"missing turn")
            for prev,now in zip(steps,steps[1:]):
                if prev["delegate_next"]=="True":
                    check(("eight_auto" in now["review"])==(int(prev["automatic"])>=8),"period")
                    check(("two_misses" in now["review"])==(int(prev["streak"])>=2),"streak")
                else:
                    check(now["review"]=="manual","manual continuation")
        for metric in ("base","loop","delta"):
            check(abs(sum(float(p[metric]) for p in cells)/12-r[metric])<1e-6,"paired mean")
        check(sum(bool(x["review"]) for x in events)==r["review"],"review count")
        check(sum(x["program"]=="True" for x in events)==r["auto"],"program count")
        check(sum(int(x["n_review_calls"]) for x in events)==r["calls"],"calls")
        check(sum(x["paired"]=="True" for x in events)==r["paired"],"paired forecasts")
        print(k,r["base"],r["loop"],r["delta"],len(events),"actions")
    fees=sum(Decimal(x["usd"]) for x in reqs)
    total=sum((Decimal(x["usd"])*(Decimal("1.06") if x["model"]=="deepseek-v4.1-flash-1214" else 1))
              .quantize(Decimal("0.00000001"),rounding=ROUND_HALF_UP) for x in reqs)
    check(len(reqs)==meta["calls"] and fees==Decimal(meta["fees"]),"quoted fees")
    check(Decimal(meta["change"])==total<=5 and meta["peak"]<=16,"budget")
    print("verified",len(pairs),"pairs",len(turns),"actions",len(reqs),"requests",total,"USD")


if __name__=="__main__":
    run()
