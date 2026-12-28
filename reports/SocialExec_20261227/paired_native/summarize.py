"""Summaries derived only from replay-checked episodes, with all planned rows left in the CSV."""
from collections import Counter, defaultdict
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from statistics import fmean
import csv,json
from .native import RUN,HERE,load_csv,panel,require,sha,dump,decision,plan
from .billing import GEN,GW,ledger
from socialrsi.experiments.socialexec_study.statistics import clustered

OTHER=("CodeAct","CodeActMemory","ToM-Guide","Hypothetical Minds","Sherlock","KR","Structured")


def write(name,rows):
    with (HERE/name).open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def inference(records,refs,usage):
    """Summarize matched online requests only. Separate new initial generation in costs.csv."""
    by_pair={r["pair"]:r["key"] for r in records}
    sources=defaultdict(dict)
    for pair,row in refs.items():
        path=Path(row["text_record"]).parents[1]/"requests.jsonl"
        sources[path][pair+"::text_base"]=(by_pair[pair],"Text")
    root=Path("runs/socialexec_p68")
    for row in load_csv(root/"summary/results.csv"):
        method={"T":"ToM-Guide","H":"Hypothetical Minds"}.get(row["method"],row["method"])
        sources[root/"requests.jsonl"][row["record_key"]]=(by_pair[row["pair_key"]],method)
    calls=defaultdict(Counter)
    for path,keys in sources.items():
        with path.open(encoding="utf-8-sig") as f:
            for line in f:
                req=json.loads(line)
                key=keys.get(req["record_key"])
                if not key:continue
                require(req["ok"] and req["cost_origin"]=="provider_reported" and req["model"]==plan.MODEL,
                        "historical request")
                u=req["usage"]
                calls[key].update(requests=1,input_tokens=u["input_tokens"],output_tokens=u["output_tokens"],
                                  reasoning_in_output=u["reasoning_tokens"],usd=Decimal(str(req["cost_usd"])))
    require(len(calls)==111,"missing historical requests")
    for u in usage:
        if not u["scenario"].startswith("online/"):continue
        key=u["scenario"].split("/")[1]
        calls[key,"SocialExec"].update(requests=u["requests"],input_tokens=u["input_tokens"],
                output_tokens=u["output_tokens"],reasoning_in_output=u["reasoning_in_output"],usd=Decimal(str(u["usd"])))
    rows=[]
    for game in ("hanabi","ct","rhs"):
        pool=[r for r in records if r["game"]==game]
        sets=[("all",pool)]
        if game=="hanabi":sets.append(("P68",[r for r in pool if r["CodeAct"] is not None]))
        for label,group in sets:
            for arm in ("Text","Program","SocialExec",*OTHER):
                if not all(r[arm] is not None for r in group):continue
                total=Counter(requests=0,input_tokens=0,output_tokens=0,reasoning_in_output=0,usd=Decimal(0))
                for r in group:
                    c=calls[r["key"],arm]
                    require(bool(c)==(arm!="Program"),"missing usage")
                    total.update(c)
                rows.append(dict(game=game,panel=label,actor=arm,n=len(group),
                                 score=fmean(r[arm] for r in group),**total))
    write("inference.csv",rows)


def summarize():
    tasks=panel()
    refs={r['pair_key']:r for r in load_csv(HERE/'reference.csv')}
    hist=json.loads((RUN/'historical_replay.json').read_bytes())
    old={(r['key'],r['method']):r for r in hist}
    require(len(old)==111,"historical check")
    results={}
    usage=[]
    if (GW/'loop.sqlite3').exists():
        with closing(ledger.open_db(GW,True)) as db:
            for k,p in db.execute('SELECT scenario,payload FROM done'):
                path=RUN/"verified"/(k+'.json')
                if not path.exists():continue
                require(json.loads(path.read_bytes())['hash']==sha(p),"invalid verification")
                results[k]=json.loads(p)
        for root in (GEN,GW):
            with closing(ledger.open_db(root,True)) as db:
                for scenario,ni,no,reason,usd,count in db.execute("""SELECT scenario,sum(ni),sum(no),sum(reason),
                    sum(cast(usd as real)),count(*) FROM req WHERE state='ok' GROUP BY scenario"""):
                    usage.append(dict(scenario=scenario,requests=count,input_tokens=ni,output_tokens=no,
                                      reasoning_in_output=reason,usd=round(usd,12)))
        if usage:write("usage.csv",usage)
    records=[]
    for k,t in tasks.items():
        prev=refs[t["pair_key"]]
        row=dict(key=k,game=t["benchmark"],unit=t['item_id'],seat=t['evaluated_seat'],partner=t['other_roles'],
                 text_source=t['text_source'],opening=t['opening_sha256'],pair=t['pair_key'])
        for method in ("Text",*OTHER):
            x=prev[method]
            row[method]=float(x) if x!='' else None
            if x!='':
                require(old[k,method]['score']==float(x) and old[k,method]['pair']==t['pair_key'],"history")
        f=RUN/'pure'/(k+'.json')
        direct=json.loads(f.read_bytes()) if f.exists() else None
        social=results.get(k)
        for arm,one in [('Program',direct),('SocialExec',social)]:
            row[arm]=one["score"] if one else None
            row[arm+"_steps"]=len(one["turns"]) if one else None
            if one:
                require(one['opening']==t['opening_sha256'] and one['pair']==t['pair_key'],"case mismatch")
                require(old[k,"Text"]['initial_view']==(one['turns'][0]['visible_sha'] if one['turns'] else None),"view")
        if social:require(social['initial']==direct['initial'],"different initial programs")
        row["initial_sha"]=direct["initial"] if direct else None
        turns=social['turns'] if social else []
        errors=[(p['p1']-p['actual'])**2 for t in turns if (p:=decision.forecast(t))]
        row.update(forecasts=len(errors) if social else None,
                  observed=sum(t['actual'] is not None for t in turns) if social else None,
                  brier=fmean(errors) if errors else None,
                  no_advice=sum(t['suggestion'] is None for t in turns) if social else None,
                  plans=sum(bool(t['plan']) for t in turns) if social else None,
                  file_tools=sum('tool' in a for t in turns for a in t['attempts']) if social else None,
                  edits=sum(t['version_before']!=t['version'] for t in turns) if social else None,
                  override=sum(t['suggestion']!=t['move'] for t in turns if t['suggestion'] is not None) if social else None)
        records.append(row)
    write("scores.csv",records)
    if len(results)==len(tasks):inference(records,refs,usage)
    out=[]
    for name in ("hanabi","ct","rhs"):
        for actor in ("Program","SocialExec"):
            for ref in ("Text","Program",*OTHER):
                if actor==ref:continue
                eligible=[x for x in records if x['game']==name and (ref=='Program' or x[ref] is not None)]
                common=[x for x in eligible if x[actor] is not None and x[ref] is not None]
                if not common:continue
                deltas=[(x["unit"],x[actor]-x[ref]) for x in common]
                stats=clustered(deltas)
                w=sum(x>0 for _,x in deltas)
                l=sum(x<0 for _,x in deltas)
                stat=dict(game=name,actor=actor,ref=ref,scored=len(common),planned=len(eligible),
                      units=len(set(x[0] for x in deltas)),score=fmean(x[actor] for x in common),
                      control=fmean(x[ref] for x in common),delta=fmean(d for u,d in deltas),win=w,
                      tie=len(common)-w-l,loss=l,cluster_summary=dump(stats))
                out.append(stat)
                if ref in ('Text','Program'):print(stat)
    write('paired.csv',out)


if __name__=='__main__':summarize()
