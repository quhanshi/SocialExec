"""Diagnostic only. Compare all repairs to each original author program's flat action convention."""
from concurrent.futures import ThreadPoolExecutor
from .common import n,HERE,done,records,dump,json,require,write_csv
from .generate import prepare,inputs
from ..reuse_audit.menu_check import TRACE,MENU,inspect,frames

# Unlike a game or agent, this offline control supplies rows in the format assumed by the old code.
FLAT="""
target=seat.Rules.suggest
def normalized(self,c,rows):
    plain=[{**m,"action":m["action"]["action"]} for m in rows]
    value=target(self,c,plain)
    assert value in (0,1)
    return {"action":value}
seat.Rules.suggest=normalized
"""
CAPTURE="""
samples=[]
base=seat.Rules.suggest
def captured(self,c,rows):
    if not samples: samples.append(list(rows))
    return base(self,c,rows)
seat.Rules.suggest=captured
"""

def observe(item):
    tag,files,startpoints=item
    with n.Policy(files) as p:
        inspect(p,TRACE+MENU+CAPTURE+(FLAT if tag.startswith("flat_") else ""))
        all_rows=[]
        for k,views in startpoints.items():
            inspect(p,"start=json.loads("+repr(dump(views[0]["state"]))+")")
            for j in range(0,len(views),5):
                cmd="batch=json.loads("+repr(dump(views[j:j+5]))+")\n"
                rows=json.loads(inspect(p,cmd+"print(json.dumps([pair(start,o) for o in batch]))"))
                all_rows+=rows
        if not tag.startswith("flat_"):
            expected=prepare("example_"+tag.split("_",1)[1])[-1]["runtime_check"]["sample_rows"]
            actual=json.loads(inspect(p,"print(json.dumps(samples[0]))"))
            require([r["action"] for r in actual]==[r["action"] for r in expected],"unexpected nested sample")
            if tag=="original_A_pure":print("sample matches all fields",actual==expected,actual)
    require(len(all_rows)==100,"wrong history")
    return tag,all_rows

def main():
    n.plan.check_images()
    old=records("Delegated")
    views={k:frames(k,old[k]) for k in ("rhs01","rhs02")}
    tags=[r["tag"][9:] for r in n.load_csv(HERE/"interfaces.csv") if r["tag"].startswith("original_") and int(r["order"])]
    require(len(tags)==4,"unexpected inputs")
    generated={**done("generate"),**done("separate")}
    group=["flat","original","plain","example","trace","audit"]
    items=[(arm+"_"+t,inputs(t) if arm in group[:2] else generated[arm+"_"+t]["files"],views)
           for arm in group for t in tags]
    with ThreadPoolExecutor(4) as pool:
        data=dict(pool.map(observe,items))
    out=[]
    for k,steps in data.items():
        arm,t=k.split("_",1)
        ref=data["flat_"+t]
        out.append(dict(treatment=arm,program=t,steps=len(steps),
                 selected_one=sum(a[0] for a,b in steps),fallback=sum(a[1] for a,b in steps),
                 flipped=sum(a[0]!=b[0] for a,b in steps),
                 same=sum(a[0]==u[0] for (a,b),(u,v) in zip(steps,ref,strict=True)),
                 old_nonfallback=sum(not u[1] for u,v in ref),
                 same_nonfallback=sum(not u[1] and a[0]==u[0] for (a,b),(u,v) in zip(steps,ref,strict=True))))
    write_csv("alignment.csv",out)
    for g in group:
        print(g,{field:sum(d[field] for d in out if d["treatment"]==g)
                for field in ("fallback","flipped","same","old_nonfallback","same_nonfallback")})

if __name__=="__main__":main()
