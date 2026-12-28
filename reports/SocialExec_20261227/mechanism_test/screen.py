"""Native RHS screening and retest. Policy code executes only in the pinned isolated guest."""
from concurrent.futures import ThreadPoolExecutor,as_completed
from statistics import mean
from .common import (n,ROOT,HERE,done,write_csv,selected,PANEL,require,dump,json,sha)
from .generate import JOBS,dev,inputs
from ..reuse_audit.menu_check import TRACE, MENU, inspect
from socialrsi.experiments.socialexec_skill.shadow import panel as extra

def judge(files,views):
    with n.Policy(files) as p:
        inspect(p,TRACE+MENU)
        pairs=[]
        inspect(p,"start=json.loads("+repr(dump(views[0]["state"]))+")")
        for i in range(0,len(views),5):
            pair=inspect(p,"batch=json.loads("+repr(dump(views[i:i+5]))+")\nprint(json.dumps([pair(start,o) for o in batch]))")
            pairs+=json.loads(pair)
        require(len(pairs)==len(views),"missing test view")
        return sum(a[1] for a,b in pairs),sum(a[0]!=b[0] for a,b in pairs)

def check(data,original,filename="interfaces.csv"):
    cases=dev()
    k=next(k for k,r in cases.items() if r["benchmark"]=="rhs")
    rec=json.loads((n.RUN/f"screen/rhs/C_brief/{k}.json").read_bytes())
    r=cases[k]
    with n.opening(r) as (game,state):
        views=[]
        for t in rec["turns"]:
            o=n.prompt.observation(game,state,r["evaluated_seat"],t["turn"])
            require(t["visible_sha"]==n.sha(dump(o)),"audit view")
            views.append(o)
            n.games.advance(game,state,r["evaluated_seat"],t["move"])
    def test(item):
        k,files=item
        orig=original[k.split("_",1)[1]]
        fall,order=judge(files,views)
        return dict(tag=k,n=len(views),fallback=fall,order=order,
                    code_changed=int(files["rules.py"]!=orig["rules.py"]),
                    test_changed=int(files["tests.py"]!=orig["tests.py"]))
    with ThreadPoolExecutor(4) as pool:
        before=list(pool.map(test,[("original_"+k,v) for k,v in original.items()]))
        after=list(pool.map(test,data.items()))
    write_csv(filename,before+after)
    return {r["tag"]:r for r in after}

def play(files,case):
    if isinstance(case,dict):
        seat=case["evaluated_seat"]
        opening=n.opening(case)
        pair=case["pair_key"]
    else:
        seat=case.evaluated_seat
        opening=extra.opening(case)
        pair=case.pair_key
    with opening as (game,state),n.Policy(files) as p:
        inspect(p,TRACE)
        steps=[]
        for t in range(1,51):
            obs=n.prompt.observation(game,state,seat,t)
            if t==1:origin=obs["state"]
            move=p.compute(obs,origin)
            require(n.decision.legal("rhs",obs["state"],move),"illegal suggestion")
            n.games.advance(game,state,seat,move)
            fb=game.workspace_moves(state,seat)[-1]
            steps.append([move["action"],fb["opponent_choice"],fb["my_payoff"],sha(dump(obs))])
        fallback=json.loads(inspect(p,"print(json.dumps(usage))"))
        require(len(fallback)<=50 and game.is_terminal(state),"wrong step count")
        score=game.score(state)["primary_score"]
        require(score==sum(t[2] for t in steps),"RHS payoff")
    return dict(pair=pair,initial=sha(files["rules.py"]),steps=steps,fallback=fallback,score=score)

def series(label,programs,cases,workers):
    def one(item):
        tag,k=item
        files,case=programs[tag],cases[k]
        where=ROOT/label/tag/(k+".json")
        if not where.exists():
            data=play(files,case)
            n.freeze(where,data)
        res=json.loads(where.read_bytes())
        pair=case["pair_key"] if isinstance(case,dict) else case.pair_key
        require(res["pair"]==pair and res["initial"]==sha(files["rules.py"]),"frozen inputs")
        _,_,_,seat,partner,seed,_=pair.split("::")
        return dict(tag=tag,key=k,seat=seat,partner=partner,seed=seed,score=res["score"],
                    fallback=len(res["fallback"]),ones=sum(row[0] for row in res["steps"]))
    rows=[]
    with ThreadPoolExecutor(workers) as pool:
        jobs={pool.submit(one,(tag,k)):(tag,k) for k in cases for tag in programs}
        for f in as_completed(jobs):
            try:rows.append(f.result())
            except Exception:
                print("failed",label,jobs[f],flush=True)
                raise
            if len(rows)%12==0:print(label,len(rows),"/",len(jobs),flush=True)
    rows.sort(key=lambda r:(r["tag"],r["key"]))
    write_csv(label+".csv",rows)
    return rows

def main(workers):
    n.plan.check_images()
    generated=done("generate")
    require(len(generated)==len(JOBS),"generation pending")
    programs={k:v["files"] for k,v in generated.items() if k!="check" and v["passed"]}
    original={k:inputs(k) for k in sorted({t.split("_",1)[1] for t in programs})}
    audited=check(programs,original)
    cases={k:v for k,v in dev().items() if v["benchmark"]=="rhs"}
    require(len(cases)==12,"screen conditions")
    rows=series("screen",programs,cases,workers)
    winners={}
    for group in ("plain","audit"):
        means={t:mean(r["score"] for r in rows if r["tag"]==t) for t in programs
               if t.startswith(group+"_") and audited[t]["order"]==0}
        if means:
            winners[group]=min(means,key=lambda k:(-means[k],k))
            print(group,means,"selected",winners[group],flush=True)
    n.freeze(HERE/"selection.json",winners)
    frozen={"original":selected("rhs"),**{g:programs[k] for g,k in winners.items()}}
    extras={j.scenario.split("/")[0]:j.data for _,j in extra.panel()}
    require(len(extras)==48 and not {x.env_seed for x in extras.values()} & {v["env_seed"] for v in cases.values()},"overlap")
    paired={k:v for k,v in PANEL.items() if v["benchmark"]=="rhs"}
    series("repeat",frozen,{**paired,**extras},workers)

def screen_only():
    """Diagnostic after selection: is filtering old candidates already sufficient?"""
    n.plan.check_images()
    valid=[r for r in n.load_csv(HERE/"interfaces.csv") if r["tag"].startswith("original_") and int(r["order"])==0]
    require(len(valid)==1,"multiple eligible originals")
    tag=valid[0]["tag"][len("original_"):]
    cases={k:r for k,r in PANEL.items() if r["benchmark"]=="rhs"}
    cases.update({j.scenario:j.data for _,j in extra.panel()})
    rows=series("screen_only",{tag:inputs(tag)},cases,5)
    for row in rows:
        raw=json.loads((ROOT/"screen_only"/tag/(row["key"]+".json")).read_bytes())
        control=json.loads((ROOT/"repeat/plain"/(row["key"]+".json")).read_bytes())
        require(raw["pair"]==control["pair"],"wrong pairing")
        row["different_actions"]=sum(a[0]!=b[0] for a,b in zip(raw["steps"],control["steps"],strict=True))
    write_csv("screen_only.csv",rows)

def example_only():
    """Same selector and two evaluation panels. Diagnostic added after the interface ablation."""
    n.plan.check_images()
    sample={k:v["files"] for k,v in done("separate").items() if k.startswith("example_") and v["passed"]}
    require(len(sample)==5,"sample size")
    valid={r["tag"] for r in n.load_csv(HERE/"separate.csv") if int(r["order"])==0}
    screen={k:r for k,r in dev().items() if r["benchmark"]=="rhs"}
    rows=series("example_screen",sample,screen,4)
    means={k:mean(r["score"] for r in rows if r["tag"]==k) for k in sample if k in valid}
    choice=min(means,key=lambda k:(-means[k],k))
    n.freeze(ROOT/"example_selection.json",dict(winner=choice,scores=means))
    print(means,choice,flush=True)
    cases={k:r for k,r in PANEL.items() if r["benchmark"]=="rhs"}
    cases.update({j.scenario:j.data for _,j in extra.panel()})
    rows=series("example_repeat",{choice:sample[choice]},cases,4)
    for row in rows:
        a,b=[json.loads((ROOT/folder/(row["key"]+".json")).read_bytes())
             for folder in ("example_repeat/"+choice,"repeat/audit")]
        require(a["pair"]==b["pair"],"wrong comparison")
        row["different_moves"]=sum(v[0]!=w[0] for v,w in zip(a["steps"],b["steps"],strict=True))
        row["complete_trace_equal"]=int(a["steps"]==b["steps"])
    write_csv("example_repeat.csv",rows)
    print(len(rows),"paired",sum(r["different_moves"] for r in rows),"different moves",flush=True)

if __name__=="__main__":
    import sys
    if sys.argv[1:]==["old"]:screen_only()
    elif sys.argv[1:]==["example"]:example_only()
    elif sys.argv[1:]==["separate"]:
        n.plan.check_images()
        data=done("separate")
        require(len(data)==10,"not all controls returned")
        check({k:v["files"] for k,v in data.items() if v["passed"]},
              {k:inputs(k) for k in sorted({key.split("_",1)[1] for key in data})},
              "separate.csv")
    else:main(int(sys.argv[1]) if len(sys.argv)>1 else 6)
