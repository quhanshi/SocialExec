"""Selection by prediction only. Future and scorer fields never enter the prompt."""
from ast import parse,get_source_segment
from concurrent.futures import ThreadPoolExecutor
from statistics import mean
import sys
from .common import (n,ROOT,HERE,selected,done,write_csv,require,sha,dump,json,decode,message,batch,PolicyFile)
from ..reuse_audit.menu_check import inspect
from socialrsi.experiments.socialexec_skill.shadow import panel as extra

SOURCE=HERE.parent.parent/"SocialExec_20261224/rhs_workspace_evidence/data/fresh.json"
SYS="""Choose a prediction version to use for the following rounds of the simultaneous binary game. You seek low squared error when forecasting the opponent's choice (probability of 1). Both available functions use revealed outcomes only. Prior success can be noisy; assess the evidence available now. Previous is the prior version, current the candidate in use. Return only {"version":"previous"} to revert or {"version":"current"} to keep it. Do not change either version."""

def files():
    pick=json.loads((HERE/"selection.json").read_bytes())["audit"]
    require(pick=="audit_B_pure","predictor interface changed")
    return {"previous":selected("rhs"),"current":done("generate")[pick]["files"]}

def tracks():
    rows={}
    for k in range(1,49):
        code=f"R{k:03d}"
        path=ROOT/f"repeat/audit/{code}.json"
        if not path.exists():continue
        rec=json.loads(path.read_bytes())
        steps=rec["steps"]
        rows[code]=dict(own=[s[0] for s in steps],opp=[s[1] for s in steps],cut=25,window=25,
                        branch="native",start=code,role=rec["pair"].split("::")[3],score=rec["score"])
    for case in json.loads(SOURCE.read_bytes()):
        for b in ("stable","switch"):
            key=case["case"]+b[0:2]+b[-1]
            cut=case["s"]-1+4
            z=case["focal"]
            # Scorer only. This is the published former development generator.
            prob=[.5]+[1-case["noise"] if z[i-1]^case["mode"]^int(b=="switch" and i+1>=case["s"])
                          else case["noise"] for i in range(1,50)]
            require(key not in rows and cut+8<=50,"duplicate or short synthetic track")
            rows[key]=dict(own=z,opp=case[b],cut=cut,window=8,branch=b,role=case["role"],start=case["case"],prob=prob)
    return rows

def calc(arm,source,tracks_):
    expr={"previous":"r._p1(them)","current":"r._predict_opp1(us,them)"}[arm]
    with n.Policy(source) as agent:
        inspect(agent,"import json,seat\nr=seat.Rules()")
        for k,x in tracks_.items():
            path=ROOT/f"forecasts/{arm}/{k}.json"
            if path.exists():continue
            length=x["cut"]+x["window"]
            past=[[x["own"][:i],x["opp"][:i]] for i in range(length)]
            forecasts=[]
            for j in range(0,length,16):
                inp="batch=json.loads("+repr(dump(past[j:j+16]))+")\n"
                forecasts.extend(json.loads(inspect(agent,inp+"print(json.dumps(["+expr+" for us,them in batch]))")))
            require(len(forecasts)==length and all(n.decision.probability(p) for p in forecasts),"bad forecast")
            n.freeze(path,dict(version=sha(source["rules.py"]),prefix=sha(dump(past)),p=forecasts))

def prepare():
    n.plan.check_images()
    data=tracks()
    with ThreadPoolExecutor(2) as pool:
        jobs=[pool.submit(calc,arm,src,data) for arm,src in files().items()]
        for f in jobs:f.result()
    print(len(data),"tracks",flush=True)

def predictions(k,x,sources):
    output={}
    length=x["cut"]+x["window"]
    past=[[x["own"][:i],x["opp"][:i]] for i in range(length)]
    for arm in sources:
        record=json.loads((ROOT/f"forecasts/{arm}/{k}.json").read_bytes())
        require(record["version"]==sha(sources[arm]["rules.py"]) and record["prefix"]==sha(dump(past)),"wrong version")
        output[arm]=record["p"]
    return output

def function_body(code,name):
    node=next(v for v in parse(code).body[0].body if getattr(v,"name",None)==name)
    return get_source_segment(code,node)

def prompt(x,forecasts,sources,arm):
    cut=x["cut"]
    public=dict(our_actions=x["own"][:cut],their_actions=x["opp"][:cut],
                previous=function_body(sources["previous"]["rules.py"],"_p1"),
                current=function_body(sources["current"]["rules.py"],"_predict_opp1"),
                next_p={a:round(p[cut],5) for a,p in forecasts.items()})
    if arm=="evidence":
        public["paired_replay"]={a:dict(brier=round(mse(p[:cut],x["opp"][:cut]),6),
            last_eight_brier=round(mse(p[cut-8:cut],x["opp"][cut-8:cut]),6),
            last_eight_forecasts=[round(t,4) for t in p[cut-8:cut]]) for a,p in forecasts.items()}
    n.prompt.public_only(public)
    return message(SYS,public)

def mse(p,y):
    return mean((a-b)**2 for a,b in zip(p,y,strict=True))

def subset(data,count):
    return [k for k,x in data.items() if (x["branch"]=="native" and int(k[1:])<=count*2)
        or (x["branch"]!="native" and (int(x["start"][1:])-1)%8==0)]

def choose(mode,count):
    data=tracks()
    sources=files()
    ids=subset(data,count)
    require(len(ids)==2*count+16,"missing cases")
    def pick(key,request):
        k,arm=key.split(".")
        x=data[k]
        pred=predictions(k,x,sources)
        msg=prompt(x,pred,sources,arm)
        for j in range(3):
            try:
                name=decode(request("choose"+str(j),1,msg))["version"]
                if name in sources:break
            except (ValueError,KeyError,TypeError):pass
        else:raise RuntimeError("bad decision")
        f=PolicyFile(sources["previous"]["rules.py"])
        f.apply(dict(tool="Write",content=sources["current"]["rules.py"]))
        if name=="previous":f.apply(dict(tool="Revert"))
        require(f.source==sources[name]["rules.py"],"restore failed")
        return dict(version=name,prompt=sha(dump(msg)),installed=sha(f.source))
    batch(mode,"shadow",[k+"."+a for k in ids for a in ("plain","evidence")],pick)

def forks(count,forecast_only=None):
    n.plan.check_images()
    tasks={j.scenario:j.data for _,j in extra.panel()}
    sources=files()
    # Continue from the exact current-policy prefix and switch to the previous policy at turn 26.
    def replay(k):
        t=tasks[k]
        row=json.loads((ROOT/f"repeat/audit/{k}.json").read_bytes())
        require(row["pair"]==t.pair_key and row["initial"]==sha(sources["current"]["rules.py"]),"history")
        if forecast_only is None:
            restored=PolicyFile(sources["previous"]["rules.py"])
            restored.apply(dict(tool="Write",content=sources["current"]["rules.py"]))
            restored.apply(dict(tool="Revert"))
            old={**sources["previous"],"rules.py":restored.source}
            require(old==sources["previous"],"not reverted")
            folder="reverts"
        else:
            old=forecast_only
            folder="forecast_only"
        with extra.opening(t) as (game,state),n.Policy(old) as actor:
            moves=[]
            for i,step in enumerate(row["steps"]):
                obs=n.prompt.observation(game,state,t.evaluated_seat,i+1)
                if not i:initial=obs["state"]
                if i<26:require(sha(dump(obs))==step[3],"state drift")
                act={"action":step[0]} if i<25 else actor.compute(obs,initial)
                require(n.decision.legal("rhs",obs["state"],act),"invalid")
                n.games.advance(game,state,t.evaluated_seat,act)
                moves.append(act["action"])
            require(game.is_terminal(state),"not terminal")
            n.freeze(ROOT/f"{folder}/{k}.json",dict(pair=t.pair_key,previous=game.score(state)["primary_score"],
                      current=row["score"],moves=moves,version=sha(old["rules.py"])))
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(replay,list(tasks)[:2*count]))

def report():
    data,sources,answers=tracks(),files(),done("shadow")
    rows=[]
    for k,x in sorted(data.items()):
        p=predictions(k,x,sources)
        cut=x["cut"]
        end=cut+x["window"]
        row=dict(key=k,case=x["start"],role=x["role"],branch=x["branch"],cut=cut,end=end)
        for name,seq in p.items():
            row["past_"+name]=mse(seq[:cut],x["opp"][:cut])
            row["future_"+name]=mse(seq[cut:end],x.get("prob",x["opp"])[cut:end])
        for group in ("plain","evidence"):
            r=answers.get(k+"."+group)
            if not r:continue
            choice=r["version"]
            require(r["installed"]==sha(sources[choice]["rules.py"]),"unverified choice")
            row[group]=choice
            row[group+"_future"]=row["future_"+choice]
            if x["branch"]=="native":
                pair=json.loads((ROOT/f"reverts/{k}.json").read_bytes())
                row[group+"_score"]=pair[choice]
                row["keep_score"]=pair["current"]
                row["revert_score"]=pair["previous"]
        rows.append(row)
    write_csv("shadow.csv",rows)
    summary=[]
    for b in ("native","stable","switch"):
        all_rows=[r for r in rows if r["branch"]==b]
        summary.append(dict(branch=b,group="all",n=len(all_rows),
            previous=mean(r["future_previous"] for r in all_rows),current=mean(r["future_current"] for r in all_rows)))
        rs=[r for r in rows if r["branch"]==b and "plain" in r and "evidence" in r]
        if not rs:continue
        for g in ("plain","evidence"):
            summary.append(dict(branch=b,group=g,n=len(rs),previous=mean(r["future_previous"] for r in rs),
                current=mean(r["future_current"] for r in rs),rollback=sum(r[g]=="previous" for r in rs),
                pick_past_best=sum(r["past_"+r[g]]==min(r["past_previous"],r["past_current"]) for r in rs),
                pick_future_best=sum(r["future_"+r[g]]==min(r["future_previous"],r["future_current"]) for r in rs),
                future=mean(r[g+"_future"] for r in rs),
                score=mean(r[g+"_score"] for r in rs) if b=="native" else None,
                keep_score=mean(r["keep_score"] for r in rs) if b=="native" else None,
                revert_score=mean(r["revert_score"] for r in rs) if b=="native" else None))
    write_csv("shadow_summary.csv",summary)
    for row in summary:print(row)

if __name__=="__main__":
    op=sys.argv[1]
    if op=="prepare":prepare()
    elif op=="results":report()
    elif op=="forks":forks(int(sys.argv[2]))
    else:choose(op,int(sys.argv[2]))
