"""One pre-specified replication of discard ranking on 12 new development decks."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing,contextmanager
from dataclasses import replace
import json
from pathlib import Path
from statistics import mean
import sys

from socialrsi.adapters.benchmarks.hanabi.adapter import NativeHanabiAdapter
from socialrsi.adapters.benchmarks.hanabi.splits import HanabiDeckSpec, load_hanabi_decks
from socialrsi.experiments.socialexec_loop import plan,ledger
from socialrsi.experiments.socialexec_loop.plan import sha,dump,require
from socialrsi.experiments.socialexec_skill.history import runtime
from socialrsi.experiments.socialexec_study.statistics import clustered
from .analyse import save
from .discards import check
from .fallback import guarded_source
from .panel import panel
from .ranking import MASKS,play
from .risk import MAIN,ROOT,HERE
from .run import protocol
from .screen import files_for

NAMESPACE="factorial_hanabi_discard_replication_dev_v1"
METHODS=("guarded","p80","discard","both","protect")
SEEDS=tuple(810_000_000+int(sha(f"{NAMESPACE}/{i}")[:10],16)%70_000_000 for i in range(12))


def replication(original):
    used={j.data.env_seed for j in original.values()}|{d.deck_seed for d in load_hanabi_decks()}
    require(len(set(SEEDS))==12 and not used.intersection(SEEDS),"overlap with earlier or official deck")
    jobs={}
    for i in range(24):
        prior=original[f"H{i+1:03d}"]
        k=f"F{i+1:03d}"
        seed=SEEDS[i//2]
        unit=f"custom_{seed}"
        task=replace(prior.data,item_id=unit,cluster_key=unit,env_seed=seed,item_payload={"deck_seed":seed},
                     arm="Program",arm_alias="Program",run_mode=NAMESPACE,
                     opening_sha256=HanabiDeckSpec(unit,seed,"custom").opening_sha256())
        spec=dict(prior.spec,condition=k,base_unit=unit,part=NAMESPACE,arm="Program",online="0",
                  environment_seed=str(seed),opening=task.opening_sha256,pair_key=task.pair_key)
        jobs[k]=replace(prior,data=task,spec=spec,arm="Program",scenario=k,record_key=k+"/Program")
    cells=Counter((j.spec["partner"],j.spec["seat"]) for j in jobs.values())
    require(len(cells)==12 and set(cells.values())=={2},"unbalanced replication")
    return jobs


@contextmanager
def opening(task):
    require(task.run_mode==NAMESPACE and task.env_seed in SEEDS and task.split=="custom","development only")
    game=NativeHanabiAdapter()
    state=game.initialize(dict(deck_seed=task.env_seed,evaluated_seat=task.evaluated_seat,
                               other_roles=task.other_roles),seed=task.env_seed)
    try:
        require(state.deck_spec.opening_sha256()==task.opening_sha256 and state.deck_spec.split=="custom"
                and game.evaluated_seat(state)==task.evaluated_seat,"different opening")
        if game.current_actor(state)!=task.evaluated_seat:
            game.advance_non_evaluated(state,None)
        yield game,state
    finally:
        game.close_state(state)


def fixed(job,base):
    game=runtime.episode(job,lambda *args:dump(dict(move="run",auto=True)),opening=opening,
                         workspace_factory=lambda task:runtime.Workspace(task,files=files_for(task,base)))
    require(all(t["program"] and t["move"]==t["base"]["move"] for t in game["turns"]),"policy drift")
    rows=[dict(observation=t["observation_sha256"],move=t["move"],misfire=t["public_feedback"][0]["misfire"])
          for t in game["turns"]]
    return dict(rows=rows,score=game["score"],aux=game["auxiliary"])


def freeze(path,data):
    raw=dump(data)
    if path.exists(): require(path.read_text(encoding="utf8")==raw,"replication drift")
    else: path.write_text(raw,encoding="utf8")


def run(audit):
    plan.check_images(benchmarks=("hanabi",))
    original=panel()
    jobs=replication(original)
    with closing(ledger.open_db(MAIN,True)) as db:
        base=guarded_source(protocol(db,original)[0])
    require(sha(base)==json.loads((MAIN/"fallback.json").read_text(encoding="utf8"))["modified"],"different base")
    source=json.loads(Path("reports/SocialExec_20261220/p66/snapshots/hanabi-h22.json").read_text(encoding="utf8"))["files"]
    design=dict(namespace=NAMESPACE,primary=["discard","guarded"],methods=METHODS,base=sha(base),
                rules=sha(source["strategy.py"]),jobs={k:j.spec for k,j in jobs.items()},
                script={f:sha((HERE/f).read_bytes()) for f in ("ranking.py","fresh.py")})
    freeze(ROOT/"fresh_design.json",design)
    print("design",sha(dump(design)),flush=True)
    output=ROOT/"fresh.json"
    work=[(k,name) for k in jobs for name in METHODS]
    if audit:
        records=json.loads(output.read_text(encoding="utf8"))
        def verify(t):
            k,name=t
            return check(jobs[k],name,records[k][name],opening=opening)
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows=list(pool.map(verify,work))
        save("fresh_audit.csv",rows)
        print("replayed",len(rows))
        return
    records={k:{} for k in jobs}
    def one(t):
        k,name=t
        if name in ("guarded","p80"):
            return fixed(jobs[k],base if name=="guarded" else None)
        return play(jobs[k],base,MASKS.get(name,("DISCARD",)),source,records[k]["guarded"],name,opening=opening)
    with ThreadPoolExecutor(max_workers=5) as pool:
        for controls in (True,False):
            tasks=[t for t in work if (t[1] in ("guarded","p80"))==controls]
            for (k,name),r in zip(tasks,pool.map(one,tasks),strict=True):
                records[k][name]=r
            print("verified",len(tasks),flush=True)
    freeze(output,records)
    rows=[]
    for k,j in jobs.items():
        require(len({v["rows"][0]["observation"] for v in records[k].values()})==1,"different initial views")
        rows.append(dict(id=k,deck=j.spec["base_unit"],partner=j.spec["partner"],seat=j.spec["seat"],
                         **{name:records[k][name]["score"] for name in METHODS}))
    save("fresh.csv",rows)
    for name in METHODS:
        d=[r[name]-r["guarded"] for r in rows]
        x=clustered([(r["deck"],v) for r,v in zip(rows,d,strict=True)])
        print(name,mean(r[name] for r in rows),x["mean"],x["bootstrap95"],
              [sum(t>0 for t in d),d.count(0),sum(t<0 for t in d)])


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--audit"]),"optional --audit only")
    run(bool(sys.argv[1:]))
