"""Paired summaries and receipt checks. Do not pool scores from different games."""
from collections import Counter,defaultdict
from contextlib import closing, contextmanager
import sqlite3
from decimal import Decimal
from statistics import mean,median
from .common import (ROOT,HERE,AUTO,records,n,PANEL,done,ledger,gateway,sha,dump,json,write_csv,require,design,CAP)
from socialrsi.experiments.socialexec_study.statistics import clustered
from .common import journals,budget

@contextmanager
def snapshot():
    # Read-only inputs. A temporary in-memory table keeps the account boundary between phases visible.
    with closing(sqlite3.connect(":memory:")) as report:
        report.row_factory=sqlite3.Row
        account=None
        last_end=None
        for index,root in enumerate(journals()):
            with closing(ledger.open_db(root,True)) as db:
                s=ledger.status(db)
                pins={k:json.loads(v) for k,v in db.execute("select k,v from pin")}
                require(pins["design"]==design() and pins["limits"][0]==budget(root),"wrong limits")
                require(max(s["protected"],s["peak_guard"])<=budget(root)/gateway.UNIT,"phase over budget")
                require(account is None or pins["account"]==account,"wrong account")
                account=pins["account"]
                first,last=db.execute("select min(started),max(ended) from req").fetchone()
                require(last_end is None or first>=last_end,"overlapping phases")
                last_end=last
                for table,fields in [("pin","k,v"),("wallet","t,val"),("usage_log","t,protected,active"),
                                     ("done","scenario,game"),
                                     ("req","scenario,turn,trial,body,sig,model,ni,no,reason,usd,finish,state,reserved,started,ended")]:
                    if table=="pin" and index:continue
                    if not index:report.execute(f"create table {table} ({fields})")
                    args=",".join("?" for _ in fields.split(","))
                    report.executemany(f"insert into {table} values({args})",db.execute(f"select {fields} from {table} order by rowid"))
        yield report

def breakdown(receipts):
    grouped=defaultdict(lambda:defaultdict(Counter))
    for (scenario,turn),cost in receipts.items():
        stage,job,action=scenario.split("/")
        if stage=="fixed":arm=job.split("-")[-1]
        elif stage in ("plan","shadow"):arm=job.split(".")[-1]
        elif stage in ("generate","separate"):arm=job.split("_")[0]
        elif stage=="warning":arm=action.rstrip("0123456789")
        else:arm=job.rstrip("0123456789")
        for key in [(stage,arm)]+([("shadow_native",arm)] if stage=="shadow" and job.split(".")[0].startswith("R") else []):
            grouped[key][job,turn]+=cost
    output=[]
    for (stage,arm),items in sorted(grouped.items()):
        total=sum(items.values(),Counter())
        output.append(dict(stage=stage,arm=arm,decisions=len(items),**total,
            median_out=median(v["no"] for v in items.values())))
    write_csv("cost_by_arm.csv",output)

def audit():
    with snapshot() as db:
        totals=defaultdict(Counter)
        receipts={}
        pins={k:json.loads(v) for k,v in db.execute("select k,v from pin")}
        require(pins["design"]==design() and pins["limits"][0]==CAP,"changed plan")
        completed={k for k, in db.execute("select scenario from done")}
        for row in db.execute("select scenario,turn,trial,body,sig,model,ni,no,reason,usd,finish,state,reserved from req"):
            k=row["scenario"]
            if row["state"]=="denied":
                require(not row["reserved"] and not row["usd"],"denial charge")
                continue
            if row["state"] in ("limit","unresolved_held"):continue
            require(row["state"]=="ok" and row["trial"]==3 and row["model"] in gateway.ALIASES,"open or wrong request")
            body=json.loads(row["body"])
            require(gateway.wire(body["messages"],3)==row["body"] and sha(row["body"])==row["sig"]
                    and body["max_tokens"]==32768 and "temperature" not in body and body["reasoning_effort"]=="low","wire")
            require((k,row["turn"]) not in receipts and k.rsplit("/",1)[0] in completed,"unused or duplicate")
            group,job,_=k.split("/")
            stats=Counter(calls=1,ni=row["ni"],no=row["no"],reason=row["reason"],usd=Decimal(row["usd"]))
            receipts[k,row["turn"]]=stats
            totals[group]+=stats
        s=ledger.status(db)
        wallet=lambda d:[Decimal(v) for v, in d.execute("select val from wallet order by rowid")]
        w=wallet(db)
        with closing(ledger.open_db(AUTO,True)) as old:
            require(pins["account"]==json.loads(old.execute("select v from pin where k='account'").fetchone()[0]),"account")
            require(abs(wallet(old)[-1]-w[0])<Decimal(".000001"),"wallet start discrepancy")
        current=w[0]-w[-1]
        combined=Decimal(pins["design"]["prior"])+current
        require(combined<=5 and s["peak"]<=16 and gateway.nano(current)<=CAP,"limit")
        costs=[dict(stage=g,**d) for g,d in sorted(totals.items())]
        write_csv("costs.csv",costs)
        breakdown(receipts)
        require(sum(t["usd"] for t in costs)==Decimal(s["usd"]),"dropped receipt")
        result=dict(states=s["states"],prior=pins["design"]["prior"],peak=s["peak"],
            receipts=s["usd"],estimated=s["estimated"],debit=str(current.quantize(Decimal(".00000001"))),
            total=str(combined.quantize(Decimal(".00000001"))),additional_limit=1.68,cap=5,
            settled=abs(current-Decimal(s["estimated"]))<Decimal("0.000001"))
        (HERE/"accounting.json").write_text(dump(result)+"\n",encoding="utf8")
        print(result)
        return receipts

def effect(name,x):
    result=clustered(x)
    scores=[v for k,v in x]
    print(name,len(scores),round(mean(scores),4),result["bootstrap95"])
    return dict(comparison=name,pairs=len(x),openings=result["openings"],delta=mean(scores),
        equal_weight_delta=result["mean"],low=(result["bootstrap95"] or [None])[0],
        high=(result["bootstrap95"] or [None])[-1],better=sum(i>0 for i in scores),
        tied=scores.count(0),worse=sum(i<0 for i in scores))

def stats(d):
    steps=d["turns"]
    return dict(score=d["score"],moves=len(steps),manual=sum("manual" in t["reasons"] for t in steps),
                skipped=sum(not t["attempts"] and not t.get("review") for t in steps),
                alerts=sum("review" in t for t in steps),
                adopted=sum(bool(t.get("review",{}).get("changed")) for t in steps),
                misfire=sum(t["feedback"][0].get("misfire",False) for t in steps),
                plans=sum(t["plan"] is not None for t in steps),
                edits=sum(t["version"]!=t["version_before"] for t in steps))

def compare(receipts):
    old=records("Delegated")
    skill,guard=done("skill"),done("warning")
    reference=n.load_csv(HERE.parent/"paired_auto/scores.csv")
    costs={r["key"]:r for r in reference}
    with closing(ledger.open_db(AUTO,True)) as db:
        src={(r["scenario"].split("/")[1],r["turn"],int(r["scenario"].split("/")[2])-1):
            Counter(calls=1,ni=r["ni"],no=r["no"],reason=r["reason"],usd=Decimal(r["usd"]))
            for r in db.execute("select scenario,turn,ni,no,reason,usd from req where state='ok'")}
    output=[]
    plays=[]
    baseline_impact={(r["key"],int(r["turn"])):float(r["delta"]) for r in n.load_csv(HERE.parent/"paired_auto/impact.csv")}
    for k,r in PANEL.items():
        for arm in ("old","skill","warning"):
            if arm=="skill" and k not in skill:continue
            if arm=="warning" and r["benchmark"]!="hanabi":continue
            d=old[k] if arm=="old" else skill[k] if arm=="skill" else guard.get(k,old[k])
            base=old[k]
            for f in ("pair","opening","initial"):require(d[f]==base[f],"input mismatch")
            require(base["turns"][0]["visible_sha"]==d["turns"][0]["visible_sha"],"observation")
            c=Counter()
            for t in d["turns"]:
                turn=t["turn"]
                if r["benchmark"]=="hanabi" and t["move"]["action_type"]=="PLAY":
                    require(t["suggestion"] is not None,"no suggestion for comparison")
                    other=t["move"]!=t["suggestion"]
                    impact=None
                    if arm=="old" and other:
                        require(t["suggestion"]==t["initial_suggestion"],"current differs from frozen program")
                        impact=baseline_impact[k,turn]
                    plays.append(dict(group=arm,key=k,turn=turn,alternative=int(other),via_program=int(t["program"]),
                        reviewed=int("review" in t),misfire=int(t["feedback"][0]["misfire"]),prior_fork_delta=impact))
                prefix=t.get("cached_prefix",True)
                for j in range(len(t["attempts"])):
                    c+=src[k,turn,j] if arm=="old" or (arm=="warning" and prefix) else receipts[f"{arm}/{k}/decision{j}",turn]
                if arm=="warning" and "review" in t:
                    for j in range(t["review"]["calls"]):
                        code=f"fixed/{k}-{turn}-evidence/json_review{j}" if prefix else f"warning/{k}/review{j}"
                        c+=receipts[code,turn]
            if arm=="old":
                require(c["calls"]==int(costs[k]["requests"]) and c["usd"]==Decimal(costs[k]["usd"]),"base cost")
            output.append(dict(group=arm,key=k,game=r["benchmark"],opening=r["item_id"],seat=r["evaluated_seat"],
                opponent=r["other_roles"],**stats(d),**c))
    write_csv("games.csv",output)
    write_csv("play_decisions.csv",plays)
    summary=[]
    deltas=[]
    for arm in ("skill","warning"):
        for game in ("hanabi","ct","rhs"):
            sample=[a for a in output if a["group"]==arm and a["game"]==game]
            if not sample:continue
            name=arm+"_"+game
            base=[v for v in output if v["group"]=="old" and v["key"] in {r["key"] for r in sample}]
            for g,rows in (("old",base),(arm,sample)):
                summary.append(dict(comparison=name,group=g,n=len(rows),score=mean(v["score"] for v in rows),
                    zero=sum(v["score"]==0 for v in rows),**{key:sum(v.get(key,0) for v in rows) for key in
                    ("misfire","manual","skipped","moves","edits","plans","alerts","adopted","calls","ni","no","reason","usd")}))
            for b,a in zip(base,sample,strict=True):require(b["key"]==a["key"],"wrong order")
            deltas.append(effect(name,[(v["opening"],v["score"]-old[v["key"]]["score"]) for v in sample]))
            if arm=="warning":
                for prior in ("Program","Text","EveryTurn"):
                    deltas.append(effect("warning_vs_"+prior,[(v["opening"],v["score"]-float(costs[v["key"]][prior])) for v in sample]))
    write_csv("native.csv",summary)
    return deltas

def contrasts():
    out=[]
    rows=n.load_csv(HERE/"repeat.csv")
    for ref in ("original","plain"):
        base={r["key"]:float(r["score"]) for r in rows if r["tag"]==ref}
        out.append(effect("RHS_audit_vs_"+ref,[(r["seed"],float(r["score"])-base[r["key"]]) for r in rows
                    if r["tag"]=="audit" and r["key"].startswith("R")]))
    rows=n.load_csv(HERE/"plan.csv")
    groups=[]
    for prior in ("all","1","0"):
        for arm in ("no_return","note","table"):
            group=[r for r in rows if r["arm"]==arm and (prior=="all" or r["prior_auto"]==prior)]
            require(len({r["case"] for r in group})==len(group),"repeat plan")
            groups.append(dict(prior_auto=prior,arm=arm,n=len(group),decks=len({r["deck"] for r in group}),
                **{k:sum(int(r[k]) for r in group) for k in ("valid_hit","valid_exact","valid_equivalent",
                    "valid_saved","changed_saved","changed_stale","both")}))
    write_csv("plan_summary.csv",groups)
    for treatment,control in (("note","no_return"),("table","note"),("table","no_return")):
        for col in ("both","valid_hit","changed_saved","changed_stale"):
            base={r["case"]:int(r[col]) for r in rows if r["arm"]==control}
            out.append(effect(treatment+"_vs_"+control+"_"+col,[(r["deck"],int(r[col])-base[r["case"]])
                       for r in rows if r["arm"]==treatment]))
    return out

if __name__=="__main__":
    write_csv("contrasts.csv",compare(audit())+contrasts())
