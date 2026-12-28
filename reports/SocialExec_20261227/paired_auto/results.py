"""Offline, matched 36-condition analysis. Refuse partial panels or unverifiable requests."""
from collections import Counter, defaultdict
from contextlib import closing
from decimal import Decimal
from statistics import fmean
import csv, json

from .run import ROOT, OLD, HERE, RUN, GAMES, CAP, ledger, gateway, dump, sha, require, plan, panel, billing, design
from .checks import check_turns
from ..paired_native.native import load_csv
from ..paired_native.summarize import OTHER
from socialrsi.experiments.socialexec_study.statistics import clustered


def write(name, rows):
    with (HERE/name).open("w",encoding="utf-8-sig",newline="") as f:
        out=csv.DictWriter(f,fieldnames=list(rows[0]))
        out.writeheader()
        out.writerows(rows)


def verified(db, k):
    payload=db.execute("select payload from done where scenario=?",(k,)).fetchone()[0]
    tag=json.loads((ROOT/"verified"/(k+".json")).read_bytes())
    require(tag["key"]==k and tag["hash"]==sha(payload),"unverified "+k)
    return json.loads(payload)


def audit(db):
    get=lambda k:json.loads(db.execute("select v from pin where k=?",(k,)).fetchone()[0])
    require(get("design")==design() and get("limits")[0]==CAP,"method or budget drift")
    s=ledger.status(db)
    times=[]
    receipts=defaultdict(Counter)
    signatures={}
    complete=set()
    for r in db.execute("SELECT * FROM req ORDER BY id"):
        kind,k,attempt=r["scenario"].split("/")
        key=(k,r["turn"],int(attempt))
        require(kind=="online" and 1<=key[2]<=5 and r["trial"]==3,"unexpected job")
        require(r["ended"] and r["state"] in ("ok","limit","unresolved_held"),"unsettled traffic")
        require(key not in complete and signatures.setdefault(key,r["sig"])==sha(r["body"])==r["sig"],"duplicate or changed retry")
        body=json.loads(r["body"])
        require(gateway.wire(body["messages"],3)==r["body"] and "temperature" not in body
                and body["reasoning_effort"]=="low" and body["max_tokens"]==32768 and body["model"]==plan.MODEL,"wrong settings")
        times.extend([(r["started"],1),(r["ended"],-1)])
        if r["state"]=="ok":
            require(r["model"] in gateway.ALIASES and 0<=r["reason"]<=r["no"]<=32768,"wrong receipt")
            complete.add(key)
            receipts[k].update(requests=1,input_tokens=r["ni"],output_tokens=r["no"],reasoning_in_output=r["reason"],
                               usd=Decimal(r["usd"]),truncated=int(r["finish"]=="length"))
    require(complete==set(signatures) and set(receipts)==set(panel()),"missing replies")
    active=peak=0
    for _,change in sorted(times):
        active+=change
        peak=max(peak,active)
    require(not active and peak==s["peak"]<=16 and max(s["peak_guard"],s["protected"])<=CAP/gateway.UNIT,"limits")
    wallet=lambda conn:[Decimal(x[0]) for x in conn.execute("select val from wallet order by t")]
    with closing(ledger.open_db(billing.GEN,True)) as old:
        require(json.loads(old.execute("select v from pin where k='account'").fetchone()[0])==get("account"),"account")
        first=wallet(old)[0]
    w=wallet(db)
    usd=lambda x:str(x.quantize(Decimal("0.00000001")))
    prior=json.loads((OLD/"accounting.json").read_bytes())
    require(usd(first-w[0])==prior["last_wallet_decrease_usd"],"prior settlement mismatch")
    require(first-w[-1]<=Decimal(5) and w[0]-w[-1]<=Decimal("2.53"),"over budget")
    record=dict(previous_debit_usd=usd(first-w[0]),new_quote_usd=s["usd"],new_estimated_usd=s["estimated"],
                new_debit_usd=usd(w[0]-w[-1]),combined_debit_usd=usd(first-w[-1]),limit_usd=5,
                additional_limit_usd=CAP/gateway.UNIT,requests_by_state=s["states"],peak=peak,
                debit_matches_receipts=usd(w[0]-w[-1])==s["estimated"])
    print(dump(record))
    (HERE/"accounting.json").write_text(dump(record)+"\n",encoding="utf8")
    return receipts


def compare():
    records=[]
    handoffs=[]
    prior={r["key"]:r for r in load_csv(OLD/"scores.csv")}
    with closing(ledger.open_db(ROOT,True)) as db:
        costs=audit(db)
        for k,row in panel().items():
            d=verified(db,k)
            ref=prior[k]
            pure=json.loads((RUN/"pure"/(k+".json")).read_bytes())
            require(d["pair"]==row["pair_key"]==ref["pair"]==pure["pair"] and
                    d["opening"]==ref["opening"]==row["opening_sha256"] and
                    d["initial"]==ref["initial_sha"]==pure["initial"],"not paired")
            check_turns(d,row)
            ts=d["turns"]
            require(ts[0]["visible_sha"]==pure["turns"][0]["visible_sha"],"first observation")
            require(sum(len(t["attempts"]) for t in ts)==costs[k]["requests"],"request count")
            ask=[t for t in ts if t["attempts"]]
            errors=[]
            for t in ts:
                active=t["watch"]["active"]
                if active is not None and t["watch"]["y"] is not None:
                    errors.append((active-t["watch"]["y"])**2)
                if not t["attempts"]:continue
                handoffs.append(dict(key=k,game=ref["game"],turn=t["turn"],reason="+".join(t["reasons"]),
                        run=int(t["program"]),authorized_after=int(t["auto"]),calls=len(t["attempts"]),
                        advice=dump(t["suggestion"]),move=dump(t["move"]),
                        changed=int(t["suggestion"] is not None and t["move"]!=t["suggestion"])))
            counts=Counter(x for t in ask for x in t["reasons"])
            records.append(dict(key=k,game=ref["game"],unit=ref["unit"],seat=ref["seat"],partner=ref["partner"],
                    pair=ref["pair"],Text=ref["Text"],Program=ref["Program"],EveryTurn=ref["SocialExec"],
                    Delegated=d["score"],end=d["termination"],turns=len(ts),no_call=len(ts)-len(ask),
                    consulted=len(ask),authorized=sum(t["auto"] for t in ask),run_now=sum(t["program"] for t in ask),
                    manual=counts["manual"],handoffs=len(ask)-1-counts["manual"],two_misses=counts["two_misses"],
                    eight_auto=counts["eight_auto"],abstain=counts["review"],invalid_rule=counts["invalid"],
                    override=sum(t["suggestion"] is not None and t["suggestion"]!=t["move"] for t in ask),
                    no_advice=sum(t["suggestion"] is None for t in ask),
                    file_tools=sum("tool" in a for t in ts for a in t["attempts"]),
                    rejected_replies=sum("invalid" in a for t in ts for a in t["attempts"]),
                    edits=sum(t["version_before"]!=t["version"] for t in ts),
                    plans=sum(t["plan"] is not None for t in ts),watch_scored=len(errors),
                    watch_brier=fmean(errors) if errors else None,**costs[k]))
    write("scores.csv",records)
    write("decisions.csv",handoffs)
    pairs=[]
    usage=[]
    for game in GAMES:
        batch=[x for x in records if x["game"]==game]
        usage.append(dict(game=game,episodes=len(batch),
                          **{field:sum(r[field] for r in batch) for field in (
                              "turns","no_call","consulted","authorized","run_now","manual","handoffs",
                              "two_misses","eight_auto","abstain","invalid_rule","override","no_advice","file_tools",
                              "rejected_replies","edits","plans","requests","input_tokens","output_tokens","reasoning_in_output","usd")}))
        for arm in ("EveryTurn","Program","Text",*OTHER):
            z=[(x,float(x[arm] if arm in x else prior[x["key"]][arm])) for x in batch
               if arm in x or prior[x["key"]][arm]!=""]
            if not z:continue
            changes=[(x["unit"],x["Delegated"]-v) for x,v in z]
            c=clustered(changes)
            pairs.append(dict(game=game,ref=arm,episodes=len(z),openings=c["openings"],
                     delegated=fmean(x["Delegated"] for x,v in z),control=fmean(v for x,v in z),
                     delta=c["mean"],win=sum(d>0 for k,d in changes),tie=sum(d==0 for k,d in changes),
                     loss=sum(d<0 for k,d in changes),low=c["bootstrap95"][0] if c["bootstrap95"] else None,
                     high=c["bootstrap95"][1] if c["bootstrap95"] else None))
    write("paired.csv",pairs)
    write("usage.csv",usage)
    for r in usage:print(dump({k:str(v) if isinstance(v,Decimal) else v for k,v in r.items()}))


if __name__=="__main__":compare()
