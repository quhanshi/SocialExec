"""Export screened candidates and provider receipts. Never expose a prompt, key or account."""
from collections import Counter, defaultdict
from contextlib import closing
from decimal import Decimal as D
import csv
import json

from . import amd, radeon_run
from .audit import save, amd_db, unpacked
from .study import AMD, GW, HERE, SCREEN, MAIN, BUDGET, gateway, ledger, require, getpin, sha
from .review import accepted
from .finish import FINAL, GW_IDS, previous


def selection(db):
    codes = accepted(db)
    build = getpin(db, "build")
    checks = getpin(db,"retry_checks_v2")
    screen = getpin(db,"selection")
    require(screen["winner"]==max(sorted(screen["totals"]),key=screen["totals"].get),"selection drift")
    require((HERE/"selected.py.txt").read_text(encoding="utf8")==codes[screen["winner"]],"changed source")
    paired, rows = [],[]
    for name in sorted(checks):
        port,review = "port/"+name,"review/"+name
        before, after = build["cases"][port], checks[name]["cases"]
        for l,r in zip(before,after,strict=True):
            key = "utility_if_discarded"
            common = {k:v for k,v in l.items() if k!=key}
            require(common=={k:v for k,v in r.items() if k!=key},"changed comparison")
            paired.append(dict(candidate=name,**common,translation=l[key],review=r[key]))
        for tag in (port,review):
            values = {k:screen["rows"][tag][k]["score"] for k in SCREEN}
            require(sum(values.values())==screen["totals"][tag],"wrong screen")
            rows.append(dict(candidate=tag,**values,total=sum(values.values()),
                             selected=int(tag==screen["winner"]),sha256=sha(codes[tag])))
    sibling = "port/"+screen["winner"].split("/")[1]
    (HERE/"translated.py.txt").write_text(codes[sibling],encoding="utf8",newline="\n")
    save("fixtures",paired)
    save("screen",rows)
    save("generation",[dict(candidate=r["scenario"],trial=r["trial"],finish=r["finish"],model=r["model"],
                            input_tokens=r["ni"],output_tokens=r["no"],cached_input=r["hit"],
                            reasoning_tokens=r["reason"],usd=r["usd"])
                       for r in db.execute("SELECT * FROM req WHERE scenario LIKE 'build/%' ORDER BY id")])


def points(u, rates):
    hits = u.get("cached_input_tokens") or 0
    return ((u["input_tokens"]-hits)*D(rates["prompt"])+hits*D(rates["input_cache_read"])
            +u["output_tokens"]*D(rates["completion"]))


def participation(episode):
    if episode["score"] is None:
        return Counter()
    reviews=[t for t in episode["turns"] if t["review"] is not None]
    # A turn can trigger both an eight-turn return and two misses. Count that turn once.
    return Counter(dict(opening=sum("start" in t["reasons"] for t in reviews),
                        remained_manual=sum("manual" in t["reasons"] for t in reviews),
                        handback=sum(not {"start","manual"}.intersection(t["reasons"]) for t in reviews),
                        extra_replies=sum(len(t["attempts"])-1 for t in reviews)))


def comparable(tallies):
    """Limit the token comparison to the exact same four-way complete conditions."""
    rows=[]
    for source in ("galaxy","amd","galaxy_initial","live"):
        games=defaultdict(dict)
        for path in sorted([*HERE.glob("galaxy?.csv"),*HERE.glob("amd?.csv")]):
            provider=path.stem[:-1]
            if source not in (provider,"live") and not (source=="galaxy_initial" and provider=="galaxy" and path.stem!="galaxy4"):
                continue
            with path.open(encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    if r["score"]:
                        games[r["id"]][r["method"]]=dict(r,provider=provider)
        ids=sorted(k for k,d in games.items() if set(d)==set(MAIN))
        if not ids:
            continue
        for arm in MAIN:
            chosen=[games[k][arm] for k in ids]
            counts=sum((tallies[games[k][arm]["provider"],arm+"/"+k] for k in ids),Counter())
            require(counts["calls"]==sum(int(r["calls"]) for r in chosen),"receipt mismatch")
            phases=("opening","remained_manual","handback","extra_replies")
            require(counts["calls"]==sum(counts[k] for k in phases),"wrong participation counts")
            rows.append(dict(source=source,method=arm,common=len(ids),
                        score=sum(float(r["score"]) for r in chosen)/len(ids),
                        consultations=sum(int(r["consultations"]) for r in chosen)/len(ids),
                        **{name:counts[name]/len(ids) for name in ("calls","input_tokens","output_tokens",
                                                                   "cached_input","reasoning_tokens",*phases)}))
    if rows:
        save("per_game",rows)


def usage():
    rows, paid = defaultdict(Counter),Counter()
    models = Counter()
    tallies=defaultdict(Counter)
    debit=D(0)
    route_costs=[]
    for directory in (GW,FINAL):
        with closing(ledger.open_db(directory,True)) as db:
            if directory==GW:
                selection(db)
            old_total=sum(x["receipt_usd"] for x in rows.values())
            for job,payload in db.execute("SELECT scenario,payload FROM done"):
                tallies["galaxy",job].update(participation(json.loads(payload)))
            for row in db.execute("SELECT * FROM req ORDER BY id"):
                name,case = row["scenario"].split("/",1)
                tag = "generation" if name=="build" else "galaxy"+str((int(case[1:])-1)//12+1)
                if name=="sibling":
                    tag="optin"
                x = rows[(tag,name)]
                x["attempts"]+=1
                if row["state"]!="ok":
                    x["other_requests"]+=1
                    x["retained_usd"]+=D(row["reserved"])/gateway.UNIT
                    continue
                require(row["model"] in gateway.ALIASES,"check Galaxy receipt model")
                models[tag,row["model"]]+=1
                x.update(dict(receipts=1,input_tokens=row["ni"],output_tokens=row["no"],
                              cached_input=row["hit"] or 0,reasoning_tokens=row["reason"] or 0,
                              truncated=int(row["finish"]=="length"),receipt_usd=D(row["usd"])))
                paid[tag,row["scenario"]]+=1
                tallies["galaxy",row["scenario"]].update(dict(calls=1,input_tokens=row["ni"],output_tokens=row["no"],
                                                                 cached_input=row["hit"] or 0,reasoning_tokens=row["reason"] or 0))
            protected = db.execute("SELECT sum(reserved) FROM req").fetchone()[0]
            balances=[D(w[0]) for w in db.execute("SELECT val FROM wallet ORDER BY rowid")]
            peak = db.execute("SELECT max(protected) FROM usage_log").fetchone()[0]
            usage_usd = sum(x["receipt_usd"] for x in rows.values())
            drop = balances[0]-balances[-1]
            debit+=drop
            prior=0 if directory==GW else previous()[0]
            require(prior+max(protected,peak)<=BUDGET and max(usage_usd,debit)<=D(5),"USD budget exceeded")
            held=D(db.execute("SELECT coalesce(sum(reserved),0) FROM req WHERE state!='ok'").fetchone()[0])/gateway.UNIT
            route_costs.append(dict(batch=directory.name,receipts_usd=usage_usd-old_total,wallet_drop=round(drop,8),
                              retained_usd=held,protected_peak_including_prior=(prior+peak)/gateway.UNIT))
    save("galaxy_costs",route_costs)
    print("Galaxy total receipts",usage_usd,"wallet change",round(debit,8))
    for p in sorted(AMD.glob("native?/study.sqlite3")):
        block = int(p.parent.name[-1])
        tag = "amd"+str(block)
        with closing(amd_db(block)) as db:
            meta = {k:json.loads(v) for k,v in db.execute("SELECT name,value FROM meta")}
            rates = meta["before"]["prices"]
            require(meta["before"]["card"]==amd.CARD and set(meta.get("returned_models",{}))<=
                    {amd.MODEL,amd.CARD,radeon_run.RETURNED}, "AMD model changed")
            for name,count in meta.get("returned_models",{}).items():
                models[tag,name]+=count
            for job,payload in db.execute("SELECT job,data FROM results"):
                tallies["amd",job].update(participation(unpacked(payload)))
            for job,state,http,receipt,finish in db.execute("SELECT job,state,http,usage,finish FROM attempts"):
                label=tag
                if job.split("/")[1] in GW_IDS:
                    label="paused" if job=="H/V047" else "superseded"
                x = rows[label,job.split("/")[0]]
                x["attempts"]+=1
                if state!="ok":
                    x["other_requests"]+=1
                    x["rate_limited"]+=int(http==429)
                    continue
                u = json.loads(receipt)
                x.update(dict(receipts=1,input_tokens=u["input_tokens"],output_tokens=u["output_tokens"],
                              cached_input=u.get("cached_input_tokens") or 0,reasoning_tokens=u["reasoning_tokens"],
                              estimated_points=points(u,rates),truncated=int(finish=="length")))
                paid[label,job]+=1
                tallies["amd",job].update(dict(calls=1,input_tokens=u["input_tokens"],output_tokens=u["output_tokens"],
                                               cached_input=u.get("cached_input_tokens") or 0,
                                               reasoning_tokens=u["reasoning_tokens"] or 0))
            print(tag,"est. points including interrupted jobs",sum(x["estimated_points"] for x in rows.values()))
    fields=("attempts","receipts","other_requests","rate_limited","truncated","input_tokens","output_tokens",
            "cached_input","reasoning_tokens","receipt_usd","retained_usd","estimated_points")
    for path in [*HERE.glob("galaxy?.csv"),*HERE.glob("amd?.csv"),*HERE.glob("optin.csv"),*HERE.glob("superseded.csv")]:
        with path.open(encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                if r["score"]:
                    require(int(r["calls"])==paid[path.stem,r["method"]+"/"+r["id"]], "call count drift")
    save("usage",[dict(group=tag,method=m,**{k:x[k] for k in fields}) for (tag,m),x in sorted(rows.items())])
    save("models",[dict(group=tag,model=model,replies=n) for (tag,model),n in sorted(models.items())])
    comparable(tallies)


if __name__=="__main__":
    usage()
