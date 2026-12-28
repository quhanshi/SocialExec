"""Independent post-game checks. Does not need the API, raw program execution or Docker."""
import argparse
import csv
from collections import Counter, defaultdict
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sqlite3
from statistics import mean, median


def dump(x):
    return json.dumps(x,ensure_ascii=False,separators=(",",":"),allow_nan=False,sort_keys=True)


def sha(s):
    return hashlib.sha256(s if isinstance(s,bytes) else s.encode()).hexdigest()


def avg(xs):
    xs = list(xs)
    return round(mean(xs),7) if xs else None


def ensure(value, name):
    if not value:
        raise AssertionError(name)


def target(b,feedback):
    if b=="rhs":
        return feedback[0]["opponent_choice"]
    if len(feedback)<2:
        return None
    if b=="ct":
        return int(feedback[1]["action"]=="accept") if feedback[0]["action"]=="propose" else None
    return int(feedback[1]["move"]["action_type"]=="PLAY")


def applicable(b,v,t):
    if not v or v["status"]=="invalid":
        return False
    return b=="rhs" or (v["move"]==t["move"] and (b!="ct" or t["move"]["action"]=="propose"))


def public_only(x):
    if isinstance(x,dict):
        ensure(not set(x).intersection({"q_truth","offline_q","offline_truth","b_truth","environment_seed",
            "base_unit","pair_key","api_key","deck_order","own_hand","opponent_goal","partner_id","opponent_type",
            "env_seed","true_hand","opening","initial_workspace","item_id","partner","program_sha256"}),"field leak")
        for v in x.values():
            public_only(v)
    elif isinstance(x,list):
        for v in x:
            public_only(v)


def card_stats(rows, col):
    pairs = [(r[col],r["y"]) for r in rows if r["paired"]]
    if not pairs:
        return None
    return dict(n=len(pairs),brier=round(sum((p-y)**2 for p,y in pairs)/len(pairs),6),
                hits=sum(int(p>.5)==y for p,y in pairs if p!=.5),directional=sum(p!=.5 for p,y in pairs))


def audit_pair(base,loop,manifest,requests,repairs):
    case,b=loop["scenario"],loop["game"]
    for k in ("game","scenario","pair","opening","seat"):
        ensure(base[k]==loop[k],case+" unpaired "+k)
    ensure(manifest["opening"]==loop["opening"] and manifest["pair_key"]==loop["pair"],"identity")
    ensure(loop["turns"][0]["observation_sha256"]==base["turns"][0]["observation_sha256"],"first observation")
    for row in (base,loop):
        if b=="rhs":
            ensure(len(row["turns"])==50 and row["score"]==sum(
                t["public_feedback"][0]["my_payoff"] for t in row["turns"]),"native RHS score")
        if b=="hanabi":
            a=row["auxiliary"]
            ensure(row["score"]==(0 if a["life_exhausted"] else a["fireworks_total"]),"native HLE score")
        if b=="ct":
            a=row["auxiliary"]
            ensure(row["score"]==a["evaluated_final_utility_raw"]-a["evaluated_initial_utility"]-a["actions_count"],
                   "native negotiation score")
    first=next((i for i,(a,z) in enumerate(zip(base["turns"],loop["turns"]),1) if a["move"]!=z["move"]),None)
    if first is None:
        ensure(len(base["turns"])==len(loop["turns"]) and base["score"]==loop["score"],"identical path")
    v,prev,auto,streak,count,window="base",None,False,0,0,[]
    texts={"base":"base",None:None}
    history=[]
    events=[]
    for i,t in enumerate(loop["turns"],1):
        ev=t["settled"]
        monitor=t["review"]
        if first is None or i<=first:
            ensure(base["turns"][i-1]["observation_sha256"]==t["observation_sha256"],case+" prefix changed")
            ensure(base["turns"][i-1]["move"]==t["base"]["move"],"same input and program, different output")
        if i==1:
            causes=["start"]
        elif not auto:
            causes=["manual"]
        else:
            causes=(["two_misses"] if streak>=2 else [])+(["eight_auto"] if count>=8 else [])
            before=(monitor or t)["active"]
            if before["status"] in ("review","invalid"):
                causes.append(before["status"])
        ensure(t["reasons"]==causes and bool(monitor)==bool(causes),f"{case}/{i} handoff")
        ensure(len(t["attempts"])==len(requests.get((case,i),[])),f"{case}/{i} unaccounted charge")
        if monitor:
            ensure((monitor["version"],monitor["backup"])==(v,prev),"reviewed wrong version")
            card=monitor["audit"]
            ensure((card["automatic"],card["streak"])==(count,streak),"miscount")
            ensure(card["active"]==card_stats(window,"active") and
                   card["previous"]==card_stats(window,"previous"),"paired comparison")
            ensure(card["recent"]==[[r["turn"],r["active"],r["previous"],r["y"]] for r in window[-8:]],"card")
            for idx,r in enumerate(requests[case,i]):
                ensure(r["trial"]==idx and sha(r["body"])==r["sig"],"missing trial")
                packet=json.loads(r["body"])
                ensure(packet["model"]=="deepseek-v4.1-flash-1214" and len(packet["messages"])==2,"request route")
                x=json.loads(packet["messages"][1]["content"])
                public_only(x)
                ensure(x["game"]==b and x["state"]["seat"]==loop["seat"] and x["state"]["round"]==i,"seat")
                ensure(x["audit"]==card and x["active_rule"]==texts[v] and
                       x["previous_rule"]==texts[prev],"sent wrong slot")
                if i==1:
                    history=x["history"]
                    ensure(not history or (b!="rhs" and len(history)==1 and history[0]["player"]!=loop["seat"]),
                           "opening history")
                ensure(x["history"]==history,"wrong event prefix")
            last=t["attempts"][-1]
            ensure(sha(dump(packet["messages"]))==last["prompt_sha256"],"wrong stimulus")
            raw=json.loads(r["answer"])
            if (case,i,idx) in repairs:
                rec=repairs[case,i,idx]
                ensure(raw.pop("type")=="json_object" and sha(r["answer"])==rec["original_sha256"] and
                       sha(dump(raw))==rec["normalized_sha256"],"wrong metadata correction")
            reply=last["reply"]
            ensure(raw==reply and t["auto"]==reply["auto"] and t["program"]==(reply["move"]=="run"),"decision")
            if not t["program"]:
                ensure(t["move"]==reply["move"],"changed manual action")
            edit=reply.get("edit","keep")
            ensure(edit==t["edit"],"review edit")
            proposal=v
            if edit=="install":
                proposal=sha(reply["code"])
                texts[proposal]=reply["code"]
            if edit=="back":
                proposal=prev
            if edit=="reset":
                proposal="base"
            ensure(proposal is not None and (proposal!=v)==t["changed"],"version change")
            if proposal!=v:
                prev,v=v,proposal
                window=[]
            count=streak=0
        else:
            ensure(t["program"] and t["auto"] and not t["changed"],"unprompted action")
        auto=t["auto"]
        ensure((v,prev)==(t["version"],t["backup"]) and (prev is None)==(t["previous"] is None),"rotation")
        ensure(not t["program"] or t["move"]==t["active"]["move"],"automation ignored")
        feedback=t["public_feedback"]
        y=target(b,feedback)
        ensure(ev["y"]==y and i==t["turn"]==ev["turn"],"settlement alignment")
        for slot in ("active","previous"):
            p=t[slot]["p"] if applicable(b,t[slot],t) and y is not None else None
            ensure(ev[slot]==p and (p is None or 0<=p<=1),"inapplicable forecast")
        ensure(ev["paired"]==(ev["active"] is not None and ev["previous"] is not None),"bad pair")
        miss=None if ev["active"] in (.5,None) else int(ev["active"]>.5)!=y
        streak=streak+1 if t["program"] and miss else 0
        count+=int(t["program"])
        ensure((streak,count,miss)==(ev["streak"],ev["automatic"],ev["miss"]),"watch")
        history=history+feedback
        window.append(ev)
        misfire=bool(b=="hanabi" and feedback[0]["misfire"])
        events.append(dict(case=case,game=b,turn=i,review="+".join(causes),op=t["edit"],
                           program=t["program"],delegate_next=t["auto"],changed=t["changed"],
                           version=v,backup=prev,move=dump(t["move"]),base=dump(t["base"]["move"]),
                           changed_move=t["move"]!=t["base"]["move"],has_shadow=prev is not None,
                           manual_override=not t["program"] and t["move"]!=t["active"]["move"],
                           miss=miss,streak=streak,automatic=count,y=y,active=ev["active"],
                           previous=ev["previous"],paired=ev["paired"],misfire=misfire,
                           own_play=b=="hanabi" and t["move"]["action_type"]=="PLAY",
                           base_play=b=="hanabi" and t["base"]["move"]["action_type"]=="PLAY",
                           n_review_calls=len(t["attempts"]),preference_n=(monitor or {}).get("audit",{}).get(
                               "active") and monitor["audit"]["active"]["n"],
                           reviewed_active=(monitor["audit"]["active"] or {}).get("brier") if monitor else None,
                           reviewed_previous=(monitor["audit"]["previous"] or {}).get("brier") if monitor else None))
    row=dict(case=case,game=b,unit=manifest["base_unit"],seat=loop["seat"],partner=manifest["partner"],
             base=base["score"],loop=loop["score"],delta=loop["score"]-base["score"],first_change=first,
             n=len(events),automated=sum(t["program"] for t in events),
             requests=sum(t["n_review_calls"] for t in events),
             handoffs=sum(bool(t["review"]) and t["review"] not in ("start","manual") for t in events),
             installs=sum(t["op"]=="install" and t["changed"] for t in events),
             changes=sum(t["changed"] for t in events),shadow=sum(t["has_shadow"] for t in events),
             paired=sum(t["paired"] for t in events),manual_diff=sum(t["manual_override"] for t in events),
             rule_diff=sum(t["program"] and t["changed_move"] for t in events),
             termination=loop["termination"])
    return row,events


def summary(b,rows,events,base,loop,reqs):
    a=[r for r in rows if r["game"]==b]
    ts=[t for t in events if t["game"]==b]
    names=[r["case"] for r in a]
    calls=[r for r in reqs if r["scenario"] in names]
    fs=[t for t in ts if t["active"] is not None]
    paired=[t for t in ts if t["paired"]]
    diffs=[r["delta"] for r in a]
    reasons=Counter(t["review"] for t in ts if t["review"])
    comparisons=[t for t in ts if t["preference_n"]]
    switches=[t for t in ts if t["changed"]]
    used=[t for t in ts if t["version"]!="base" and t["program"]]
    ans=dict(n=len(a),base=avg(r["base"] for r in a),loop=avg(r["loop"] for r in a),
        delta=avg(diffs),median_delta=median(diffs),win=sum(d>0 for d in diffs),tie=diffs.count(0),
        loss=sum(d<0 for d in diffs),turns=len(ts),review=sum(reasons.values()),
        auto=sum(t["program"] for t in ts),unsupervised=sum(not t["review"] for t in ts),
        pilot_start=sum(t["program"] and t["turn"]==1 for t in ts),
        pilot_next=sum(t["delegate_next"] and t["turn"]==1 for t in ts),
        adopted=sum(t["manual_override"] for t in ts),rule_changes=sum(t["changed_move"] for t in used),
        changes=len(switches),versions=Counter(t["op"] for t in switches),
        installed_games=len({t["case"] for t in switches if t["op"]=="install"}),
        rule_auto=len(used),dual=sum(t["has_shadow"] for t in ts),paired=len(paired),
        reviews_with_scores=len(comparisons),returned_after_scores=sum(t["op"]=="back" for t in comparisons),
        handoffs=sum(r["handoffs"] for r in a),reasons=reasons,
        calls=len(calls),quoted=str(sum((Decimal(r["usd"]) for r in calls),Decimal(0))),
        truncations=sum(r["finish"]=="length" for r in calls),extra=len(calls)-sum(reasons.values()),
        tokens_in=sum(r["ni"] for r in calls),tokens_out=sum(r["no"] for r in calls),
        coverage=len(fs),directional=sum(t["active"]!=.5 for t in fs),
        brier=avg((t["active"]-t["y"])**2 for t in fs),
        paired_brier_active=avg((t["active"]-t["y"])**2 for t in paired),
        paired_brier_previous=avg((t["previous"]-t["y"])**2 for t in paired))
    ensure(len(calls)==sum(r["requests"] for r in a),"unaccounted requests")
    if b=="hanabi":
        ans["plays"]={}
        for key,sub in (
            ("program",[t for t in ts if t["program"]]),
            ("manual_same",[t for t in ts if not t["program"] and not t["manual_override"]]),
            ("manual_other",[t for t in ts if t["manual_override"]]),
            ("manual_added_play",[t for t in ts if t["manual_override"] and not t["base_play"]]),
        ):
            ans["plays"][key]=[sum(t["own_play"] for t in sub),sum(t["misfire"] for t in sub)]
        for k in ("misfires","critical_discards","life_exhausted","fireworks_total"):
            ans[k]=[sum(src[s]["auxiliary"][k] for s in names) for src in (base,loop)]
    elif b=="rhs":
        ans["truth_mse"]=[avg((t["settled"]["active"]-t["offline_q"])**2 for s in names
                for t in src[s]["turns"] if t["offline_q"] is not None and t["settled"]["active"] is not None)
                for src in (base,loop)]
        ans["split"]={p:[avg(src[x]["score"] for x in names if next(
            r for r in a if r["case"]==x)["partner"]==p) for src in (base,loop)] for p in sorted({r["partner"] for r in a})}
        ans["first10"]=[avg(sum(t["public_feedback"][0]["my_payoff"] for t in src[x]["turns"][:10])
                            for x in names) for src in (base,loop)]
        ans["ceiling"]=[sum(src[x]["score"]==50 for x in names) for src in (base,loop)]
    else:
        ans["deals"]=[sum(src[x]["auxiliary"]["deal_reached"] for x in names) for src in (base,loop)]
    return ans


def csv_out(path,rows):
    with path.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def build(root,out=None):
    db=sqlite3.connect((root/"loop.sqlite3").resolve().as_uri()+"?mode=ro",uri=True)
    db.row_factory=sqlite3.Row
    db.execute("begin")
    pins={k:json.loads(v) for k,v in db.execute("select * from pin")}
    meta={r["condition"]:r for r in pins["design"]["jobs"]}
    repairs={(r["scenario"],r["turn"],r["trial"]):r for k,v in pins.items() if k.startswith("format_D") for r in v}
    raw=dict(db.execute("select scenario,payload from done"))
    loop={s:json.loads(d) for s,d in raw.items()}
    base={s:json.loads((root/"base"/(s+".json")).read_bytes()) for s in meta}
    for s in base:
        ensure(sha(dump(base[s]))==pins["design"]["control"][s],"control changed")
    ok=list(db.execute("select * from req where state='ok' order by id"))
    states=dict(db.execute("select state,count(*) from req group by state"))
    reqs=defaultdict(list)
    for r in ok:
        ensure(r["model"] in ("deepseek-v4.1-flash-1214","deepseek-v4-1-flash-261214"),"provider model")
        reqs[r["scenario"],r["turn"]].append(r)
    paired,events=[],[]
    for s in sorted(loop):
        r,ts=audit_pair(base[s],loop[s],meta[s],reqs,repairs)
        paired.append(r)
        events.extend(ts)
    results={b:summary(b,paired,events,base,loop,ok) for b in ("ct","hanabi","rhs") if any(r["game"]==b for r in paired)}
    peak=db.execute("select max(active),max(protected) from usage_log").fetchone()
    wallets=[Decimal(r[0]) for r in db.execute("select val from wallet order by rowid")]
    paid=sum((Decimal(r["usd"]) for r in ok),Decimal(0))
    estimated=sum(((Decimal(r["usd"])*(Decimal("1.06") if r["model"]=="deepseek-v4.1-flash-1214" else 1)).
                   quantize(Decimal("0.00000001"),rounding="ROUND_HALF_UP") for r in ok),Decimal(0))
    raw_change=wallets[0]-wallets[-1] if wallets else None
    change=raw_change.quantize(Decimal('0.00000001'),rounding="ROUND_HALF_UP") if wallets else None
    proof=json.loads((root/"replay.json").read_bytes()) if (root/"replay.json").exists() else {}
    verified=(set(proof.get("exact",[]))==set(meta) and proof.get("rows",{})=={s:sha(v) for s,v in raw.items()})
    summary_row=dict(by_game=results,finished=len(loop),model_counts=Counter(r["model"] for r in ok),
        states=states,peak=peak[0],guard=peak[1]/1e9 if peak[1] else 0,calls=len(ok),fees=str(paid),
        estimated=str(estimated),change=str(change),unrounded_wallet_change=str(raw_change),repairs=list(repairs.values()),
        total_in=sum(r["ni"] for r in ok),total_out=sum(r["no"] for r in ok),
        length=sum(r["finish"]=="length" for r in ok),trials=Counter(r["trial"] for r in ok),
        replay=verified,closed=(root/"CLOSED").exists(),turns=len(events),
        started=min(r["started"] for r in ok),ended=max(r["ended"] for r in ok))
    db.close()
    if out is not None:
        ensure(set(meta)==set(loop) and len(loop)==36 and verified,"replay missing")
        ensure(set(states)<={"ok","limit","denied"} and peak[0]<=16 and peak[1]<=5*10**9,"budget check")
        ensure(sum(r["requests"] for r in paired)==len(ok),"surplus call")
        ensure(0<=change==estimated<=5 and abs(raw_change-change)<Decimal('0.0000000001') and
               summary_row["closed"],"wallet not reconciled")
        out.mkdir(exist_ok=True,parents=True)
        csv_out(out/"pairs.csv",paired)
        csv_out(out/"turns.csv",events)
        charge_rows=[dict(id=r["id"],case=r["scenario"],turn=r["turn"],attempt=r["trial"]+1,
                           model=r["model"],finish=r["finish"],ni=r["ni"],no=r["no"],cache_hit=r["hit"],
                           reasoning=r["reason"],usd=r["usd"],duration=round(r["ended"]-r["started"],2)) for r in ok]
        csv_out(out/"invoices.csv",charge_rows)
        (out/"summary.json").write_text(json.dumps(summary_row,ensure_ascii=False,indent=2),encoding="utf-8")
        (out/"replay.json").write_text(dump(proof),encoding="utf-8")
        (out/"protocol.json").write_text(dump(pins["design"]),encoding="utf-8")
    return summary_row,paired,events


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("root",type=Path)
    p.add_argument("--out",type=Path)
    a=p.parse_args()
    print(dump(build(a.root,a.out)[0]))

