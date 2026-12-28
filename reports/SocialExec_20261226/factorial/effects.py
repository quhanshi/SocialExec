"""Decompose the observed score change by playing through one extra choice at a time."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from collections import defaultdict

from reports.SocialExec_20261220.p66.hanabi import enables
from socialrsi.experiments.socialexec_loop import ledger,plan
from socialrsi.experiments.socialexec_loop.plan import require,sha,dump
from socialrsi.experiments.socialexec_skill.history import runtime
from .risk import ROOT,MAIN
from .panel import panel
from .run import protocol
from .screen import files_for
from .fallback import guarded_source
from .analyse import save


def fork(job,base,trajectory,count):
    # Force only the first 'count' optional plays. All other moves are recomputed
    # against actual observations from a fresh native game with the same deck.
    picks=trajectory["switches"][:count]
    fixed={p["turn"]:p for p in picks}
    cutoff=picks[-1]["turn"]
    snapshot={}
    class Workspace(runtime.Workspace):
        def send(self,op,data):
            if op=="begin" and data["state"]["round"]==cutoff:
                snapshot.update(data["state"])
            return super().send(op,data)

    def choose(k,t,trial,messages,eligible):
        require(trial==0,"bad forced action")
        move=fixed[t]["action"] if t in fixed else "run"
        require(move=="run" or move["action_type"]=="PLAY","force PLAY only")
        return dump({"move":move,"auto":False})
    game=runtime.episode(job,choose,workspace_factory=lambda task:Workspace(task,files=files_for(task,base)))
    rows=[]
    for t in game["turns"]:
        i=t["turn"]
        if i in fixed:
            require(t["base"]["move"]==fixed[i]["alternative"],"different decision to replace")
        rows.append(dict(move=t["move"],observation=t["observation_sha256"],misfire=t["public_feedback"][0]["misfire"]))
    require(rows[:cutoff]==trajectory["rows"][:cutoff],"not the same prefix")
    if count==len(trajectory["switches"]):
        require(rows==trajectory["rows"] and game["score"]==trajectory["score"],"failed to reconstruct final run")
    alternative=picks[-1]["alternative"]
    clue=alternative["action_type"].startswith("REVEAL_")
    enabling=int(enables(snapshot,alternative)) if clue else ""
    return dict(score=game["score"],rows=rows,aux=game["auxiliary"],enabling=enabling,
                tokens=snapshot["information_tokens"],deck=snapshot["deck_size"],lives=snapshot["life_tokens"])


def diagnostic():
    plan.check_images(benchmarks=("hanabi",))
    jobs=panel()
    reference=json.loads((MAIN/"fallback.json").read_text(encoding="utf8"))
    data=json.loads((ROOT/"validation.json").read_text(encoding="utf8"))
    with closing(ledger.open_db(MAIN,True)) as db:
        base=guarded_source(protocol(db,jobs)[0])
    require(sha(base)==reference["modified"],"base drift")
    work=[(k,n) for k,r in data.items() for n in range(1,len(r["switches"])+1)]
    with ThreadPoolExecutor(max_workers=5) as pool:
        runs=dict(zip(work,pool.map(lambda x:fork(jobs[x[0]],base,data[x[0]],x[1]),work),strict=True))
    rows=[]
    for k,r in sorted(data.items()):
        old=reference["records"][k]
        start=old["score"]
        for n,pick in enumerate(r["switches"],1):
            new=runs[(k,n)]
            idx=pick["turn"]-1
            prior=old["rows"][idx]
            require(prior["observation"]==new["rows"][idx]["observation"] and prior["move"]==pick["alternative"],
                    "different state before switch")
            require(all(old["rows"][i]["observation"]==new["rows"][i]["observation"] and
                        old["rows"][i]["move"]==new["rows"][i]["move"] for i in range(idx)), "prefix changed")
            rows.append(dict(id=k,turn=idx+1,order=n,partner=jobs[k].spec["partner"],
                             replaced=pick["alternative"]["action_type"],enabling=new["enabling"],
                             info=new["tokens"],deck_size=new["deck"],lives=new["lives"],
                             p=pick["p"],success=pick["success"],before=old["score"],after=new["score"],
                             delta=new["score"]-old["score"]))
            old=new
        require(old["score"]==r["score"] and sum(x["delta"] for x in rows if x["id"]==k)==r["score"]-start,
                "not additive")
    save("switch_effects.csv",rows)
    for key in ("replaced","success","enabling"):
        groups=defaultdict(list)
        for r in rows:
            groups[r[key]].append(r)
        for label,part in sorted(groups.items(),key=lambda p:str(p[0])):
            ds=[r["delta"] for r in part]
            print(key,label,"n",len(part),"played",sum(r["success"] for r in part),
                  "delta",sum(ds),"WTL",sum(v>0 for v in ds),ds.count(0),sum(v<0 for v in ds))
    print("total",len(rows),sum(r["delta"] for r in rows))


if __name__=="__main__":
    diagnostic()
