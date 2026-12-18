"""Offline transcript, prompt, scoring and token checks for the reference experiments."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
from random import Random
import sys

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[3]/"src"))
import upper_play as base
from upper_play import check, fingerprint, run, TOKENS, read
import upper_live as live
import upper_exchange as exchange
import upper_ncp as nc
import upper_list
from upper_games import OUT
from measure_social import write

PANELS = ("hb","exchange","list","av","live","nc","games")


def compare(rows,ref,arm,scope="all"):
    groups = defaultdict(list)
    for r in rows:
        groups[r["case"]].append(int(r[arm])-int(r[ref]))
    diffs = [sum(g)/len(g) for _,g in sorted(groups.items())]
    n = len(diffs)
    rng = Random(181255)
    boot = sorted(sum(rng.choices(diffs,k=n))*100/n for _ in range(10000))
    return dict(scope=scope,ref=ref,arm=arm,n=len(rows),clusters=n,base=sum(int(r[ref]) for r in rows),
                treated=sum(int(r[arm]) for r in rows),gain=sum(r[arm]>r[ref] for r in rows),
                loss=sum(r[arm]<r[ref] for r in rows),delta_pp=round(sum(diffs)*100/n,3),
                lo=round(boot[249],3),hi=round(boot[9749],3))


def spec_for(panel):
    if panel in ("av","hb"):
        items,data,refs=base.build(panel)
        return items,data,base.plan(panel,items,refs)
    if panel=="exchange":
        return exchange.design()
    if panel=="list":
        return upper_list.design()
    if panel=="nc":
        return nc.design()
    items,spec=live.design()
    return items,{},spec


def fixed(panel,t,ctx,r,tr):
    key=t.record_key
    check(tr["record_key"]==key and tr["order"]==base.order(key),"Branch order")
    check(tr["queries"]==fingerprint(ctx["queries"]) and tr["table"]==ctx["table"],"Input or output changed")
    check(tr["costs"]==r["usage"] and r["draft"]==ctx["draft"],"Usage/draft")
    for arm in base.BRANCHES:
        check(ctx["grade"](tr["answers"][arm])==r["scores"][arm],"Regrade")
    details = dict(draft=r["draft"]["correct"])
    if panel=="av":
        for strategy in ("hard","votes","full"):
            teams = ctx["table"][strategy]
            successes = [ctx["grade"](json.dumps({"action":"propose_team","team":team}))["correct"]
                         for team in teams]
            check(sum(successes)==1,"Actual side missing from candidates")
            details["n_"+strategy]=len(teams)
            details["if_unique_"+strategy]=successes[0] if len(teams)==1 else details["draft"]
        details["adopt_unique"]=int(len(teams)==1 and r["scores"]["result"]["correct"])
    else:
        details["cited"]=int(bool(ctx["table"]["citations"]))
    return details,[(b,r["usage"][b]) for b in tr["order"]]


def natural_quotes(task, posts):
    # Offline only. Compare the same first peer turns after the focal speaker.
    adapter,state,_ = run.hb.opening(task)
    def facts(seat):
        return adapter.seat_view(state,seat).extra_visible["facts"]
    ref = exchange.ref
    own = ref.normalize(ref.request(facts(task.focus)))
    start = state.seats.index(task.focus)+1
    replies = posts[start:start+len(state.seats)-1]
    check({p["seat"] for p in replies}==set(state.seats)-{task.focus},"Peer order")
    matches = [ref.normalize(f) in ref.normalize(p["text"])
               for p in replies for f in facts(p["seat"]) if ref.normalize(f) not in own]
    return len(matches),sum(matches)


def replay(panel,t,ctx,r,tr):
    calls = tr["turns"] if panel=="live" else tr["calls"]
    todo = iter(calls)
    def fake(model,system,messages,**kw):
        c = next(todo)
        # NCP records the whole system message, including its role.
        first = {"role":"system","content":system} if panel=="nc" else system
        check(model==run.MODEL and c["prompt"]==fingerprint([first,messages]),"Prompt mismatch")
        usage = c["budget"] if panel=="live" else c["usage"]
        return dict(text=c["answer"],usage=usage)
    details = {}
    if panel=="live":
        rec,copy = live.play(t,fake)
        check(copy==tr,"Game replay")
        check(rec["pass"]==r["pass"] and rec["reached_three_quest_successes"]==r["reached_three_quest_successes"],
              "Game score mismatch")
        return {},[(t.arm,c["budget"]) for c in calls]
    if panel in ("exchange","list"):
        rec,copy = (exchange if panel=="exchange" else upper_list).play(*ctx,fake)
        check(rec["checks"]==r["checks"],"Disclosure mismatch")
        if panel=="exchange":
            eligible,matches = natural_quotes(ctx[0],tr["discussions"]["natural"])
            check(eligible==rec["checks"]["ask"]["eligible"],"Different comparison facts")
            details.update(natural_eligible=eligible,natural_verbatim=matches)
        for b in (("ask","quote") if panel=="exchange" else ("brief","list")):
            details[b+"_eligible"]=rec["checks"][b]["eligible"]
            details[b+"_verbatim"]=rec["checks"][b]["verbatim"]
        labels = [c["tag"] if "." not in c["tag"] else c["tag"].split(".")[0]+"_peers" for c in calls]
    else:
        rec,copy = nc.play(*ctx,fake)
        labels = [c["arm"] for c in calls]
        plan = tr["plan"]
        answers = [json.loads(c["answer"]) for c in calls if c["arm"]=="result"]
        prefix = next((i for i,(a,b) in enumerate(zip(plan,answers)) if a!=b),
                      min(len(plan),len(answers)))
        details.update(plan_steps=len(plan),matching_prefix=prefix,
                       finish_early=int(answers[-1]==nc.FINISH and len(answers)-1<len(plan)),
                       followed=int(answers==plan+[nc.FINISH]))
        for b in ("method","result","direct"):
            for k in ("parse","native","failed"):
                details[b+"_"+k]=r["scores"][b][k]
    check(rec["scores"]==r["scores"] and copy==tr,"Transcript mismatch")
    return details,[(b,c["usage"]) for b,c in zip(labels,calls,strict=True)]


def load(panel,allow_partial=False):
    folder=base.directory(panel)
    items,contexts,expected=spec_for(panel)
    spec=json.loads((folder/"frozen_manifest.json").read_bytes())
    check(all(spec[k]==json.loads(json.dumps(v)) for k,v in expected.items()),"Frozen plan mismatch")
    planned = {t.record_key:t for t in items}
    attempts = defaultdict(dict)
    for evt in read(folder/"requests.jsonl"):
        check(evt["model"]==run.MODEL and evt["record_key"] in planned,"Unexpected request")
        attempts[evt["record_key"]].setdefault(evt["attempt_id"],[]).append(evt)
    totals=defaultdict(Counter)
    rows={}
    for r in read(folder/"episodes.jsonl"):
        if r.get("error"):
            continue
        key=r["record_key"]
        t=planned.pop(key)
        tr=json.loads((folder/r["trace"]).read_bytes())
        if panel in ("av","hb"):
            d,calls=fixed(panel,t,contexts[key],r,tr)
        else:
            d,calls=replay(panel,t,contexts.get(key),r,tr)
        if panel=="live":
            row=rows.setdefault(t.opening.opening_id,dict(case=t.opening.opening_id,seed=t.repeat))
            row[t.arm]=int(r["pass"])
            row[t.arm+"_three"]=int(r["reached_three_quest_successes"])
            row[t.arm+"_invalid"]=int(r["parse_failed"])
        else:
            row=rows[key]=dict(key=key,case=r["case"],seed=r["seed"],**d)
            for b,g in r["scores"].items():
                row[b]=g["correct"]
                if "valid" in g:
                    row[b+"_invalid"]=1-g["valid"]
        journal=attempts[key].popitem()[1]
        check(len(calls)==r["model_calls"]==len(journal),"Lost request")
        for k in TOKENS:
            check(sum(u[k] for _,u in calls)==r[k],"Token total")
        for (b,u),request in zip(calls,journal,strict=True):
            check(request["ok"] and all(u[k]==request["usage"][k] for k in TOKENS),"Usage mismatch")
            totals[b]["requests"]+=1
            for k in TOKENS:
                totals[b][k]+=u[k]
                row[b+"_"+k]=row.get(b+"_"+k,0)+u[k]
    if planned:
        check(allow_partial and panel in ("list","nc"),"Incomplete "+panel)
        print(panel,len(planned),"incomplete; include only complete pairs")
        write(OUT/(panel+"_missing.csv"),[dict(key=k) for k in sorted(planned)])
    elif panel in ("list","nc") and (OUT/(panel+"_missing.csv")).exists():
        (OUT/(panel+"_missing.csv")).write_text("key\n",encoding="utf-8-sig")
    for values in attempts.values():
        for failed in values.values():
            for e in failed:
                totals["extra"]["requests"]+=1
                totals["extra"].update({k:e["usage"].get(k) or 0 for k in TOKENS})
    progress=json.loads((folder/"progress.json").read_bytes())
    for k in ("requests",*TOKENS):
        check(sum(c[k] for c in totals.values())==progress["usage"][k],"Batch totals")
    write(OUT/(panel+"_costs.csv"),[dict(branch=k,**v) for k,v in sorted(totals.items())])
    result=[rows[k] for k in sorted(rows)]
    write(OUT/(panel+".csv"),result)
    return result


def panel_results(panel,allow_partial=False):
    if panel=="games":
        with (OUT/"avalon_games.csv").open(encoding="utf-8-sig") as stream:
            data=[{k:int(v) if k not in ("key","case") else v for k,v in r.items()} for r in csv.DictReader(stream)]
    else:
        data=load(panel,allow_partial)
    pairs={
        "av":[("method","result"),("plain","result"),("plain","method"),("draft","result"),
              ("draft","if_unique_hard"),("draft","if_unique_votes"),("draft","if_unique_full")],
        "hb":[("method","result"),("plain","result"),("plain","method"),("draft","result")],
        "exchange":[("ask","quote"),("natural","ask"),("quote","ledger"),("natural","quote"),("natural","ledger")],
        "list":[("brief","list")],
        "nc":[("method","result"),("method","direct"),("result","direct")],
        "live":[("method","result"),("method_three","result_three")],
        "games":[("model_win","full_win"),("model_win","votes_win"),("model_three","full_three"),
                 ("hard_win","full_win"),("votes_win","full_win")]
    }[panel]
    effects=[compare(data,a,b) for a,b in pairs]
    if panel=="av":
        for name,rows in (("seeds_0_7",[r for r in data if r["seed"]<8]),
                          ("seeds_8_15",[r for r in data if r["seed"]>=8]),
                          ("unique",[r for r in data if r["n_full"]==1]),
                          ("ambiguous",[r for r in data if r["n_full"]>1])):
            effects.extend(compare(rows,a,b,name) for a,b in pairs[:2])
    if panel=="hb":
        effects.extend(compare([r for r in data if r["cited"]==i],"method","result","cited_"+str(i))
                       for i in (0,1))
    write(OUT/(panel+"_effects.csv"),effects)
    for e in effects:
        print(panel,*(e[k] for k in ("scope","ref","arm","n","base","treated","gain","loss","delta_pp","lo","hi")))


if __name__=="__main__":
    p=ArgumentParser()
    p.add_argument("panels",nargs="*")
    p.add_argument("--allow-partial",action="store_true")
    opts=p.parse_args()
    OUT.mkdir(parents=True,exist_ok=True)
    for name in opts.panels or PANELS:
        panel_results(name,opts.allow_partial)
