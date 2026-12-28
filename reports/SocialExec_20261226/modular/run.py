"""Contract tests, six-game selection, and paired native episodes. No network calls."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
import json
from math import isfinite
from pathlib import Path
import sys

from socialrsi.adapters.benchmarks.hanabi.adapter import NativeHanabiAdapter
from socialrsi.adapters.benchmarks.hanabi.splits import HanabiDeckSpec, load_hanabi_decks
from socialrsi.experiments.socialexec_loop import plan, ledger
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from socialrsi.experiments.socialexec_skill.history import runtime
from socialrsi.experiments.socialexec_study import games
from ..factorial import fresh, ranking
from ..factorial.fallback import guarded_source, pure
from ..factorial.panel import panel
from ..factorial.run import protocol, getpin
from ..factorial.screen import files_for
from .generate import MAIN, ROOT, LIB, HERE, ARMS, NAMES, NAMESPACE, SEEDS, SCREEN, candidate, design

OLD = MAIN/"optional_play"
H22 = Path("reports/SocialExec_20261220/p66/snapshots/hanabi-h22.json")


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def settings():
    jobs=panel()
    with closing(ledger.open_db(MAIN,True)) as db:
        code,spec=protocol(db,jobs)
        require(dump(spec)==dump(getpin(db,"play")),"starter changed")
    base=guarded_source(code)
    require(sha(base)==read(MAIN/"fallback.json")["modified"],"base mismatch")
    return jobs,base


def extra(jobs):
    used={j.data.env_seed for j in jobs.values()}|{d.deck_seed for d in load_hanabi_decks()}|set(fresh.SEEDS)
    require(len(set(SEEDS))==12 and not used.intersection(SEEDS),"reused deck")
    result={}
    for i in range(24):
        j=jobs[f"H{i+1:03d}"]
        k=f"M{i+1:03d}"
        seed=SEEDS[i//2]
        unit=f"custom_{seed}"
        task=replace(j.data,item_id=unit,cluster_key=unit,env_seed=seed,item_payload={"deck_seed":seed},
                     arm="Program",arm_alias="Program",run_mode=NAMESPACE,
                     opening_sha256=HanabiDeckSpec(unit,seed,"custom").opening_sha256())
        spec=dict(j.spec,condition=k,base_unit=unit,part=NAMESPACE,arm="Program",online="0",
                  environment_seed=str(seed),opening=task.opening_sha256,pair_key=task.pair_key)
        result[k]=replace(j,data=task,spec=spec,arm="Program",scenario=k,record_key=k+"/Program")
    cells=Counter((j.spec["partner"],j.spec["seat"]) for j in result.values())
    require(len(cells)==12 and set(cells.values())=={2},"unbalanced replication")
    return result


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


def files(task,base,arm,code,*,test=False):
    data=files_for(task,base)
    data["frozen.py"]=data.pop("strategy.py")
    data["strategy.py"]=(HERE/"guest.py").read_bytes()
    data["component_starter.py"]=(LIB/"starter.py").read_bytes()
    data["component_engine.py"]=(LIB/"engine.py").read_bytes()
    data["mode.py"]=f"structured={arm!='free'!r}\n".encode()
    data["candidate.py"]=("from component_starter import Program\nimport math\n"
                          "from collections import Counter\n"+code).encode()
    if test:
        data["probes.py"]=(HERE/"probes.py").read_bytes()
    return data


def probe(task,base,arm,code):
    with runtime.Workspace(task,files=files(task,base,arm,code,test=True)) as ws:
        return ws.run("import probes;print(json.dumps(probes.run()))")


def control(job,base,opener):
    r=runtime.episode(job,lambda *args:dump(dict(move="run",auto=True)),opening=opener,
                      workspace_factory=lambda task:runtime.Workspace(task,files=files_for(task,base)))
    require(all(t["program"] and t["base"]["move"]==t["move"] for t in r["turns"]),"control drift")
    rows=[dict(observation=t["observation_sha256"],move=t["move"],misfire=t["public_feedback"][0]["misfire"])
          for t in r["turns"]]
    return dict(rows=rows,score=r["score"],aux=r["auxiliary"])


def play(job,base,arm,code,ref=None,opener=None):
    trace=[]
    class Guest(runtime.Workspace):
        def __exit__(self,typ,exc,tb):
            try:
                if typ is None:
                    # Only the serialized trace may exceed the per-message cap. Keep every
                    # probability at its original precision and read a few turns at a time.
                    size,n=self.run("import strategy;print(json.dumps([len(json.dumps(strategy.trace,allow_nan=False)),len(strategy.trace)]))")
                    require(0<=n<=100,"bad trace length")
                    if size>=self.session.budget.max_tool_output_chars and ref is None:
                        print("screen trace",arm,job.scenario,size,"characters",flush=True)
                    step=6 if size>=self.session.budget.max_tool_output_chars else max(n,1)
                    for start in range(0,n,step):
                        trace.extend(self.run(f"print(json.dumps(strategy.trace[{start}:{start+step}],allow_nan=False))"))
                    require(len(trace)==n,"lost trace rows")
            finally:
                super().__exit__(typ,exc,tb)
    factory=lambda task:Guest(task,files=files(task,base,arm,code))
    result=runtime.episode(job,lambda *args:dump(dict(move="run",auto=True)),
                           workspace_factory=factory,opening=opener)
    rows=[]
    changes=0
    for idx,(t,(orig,distribution)) in enumerate(zip(result["turns"],trace,strict=True)):
        a=t["move"]
        fb=t["public_feedback"][0]
        require(t["program"] and fb["move"]==a and fb["player"]==result["seat"],"unexpected move")
        if ref is not None and not changes:
            before=ref["rows"][idx]
            require(t["observation_sha256"]==before["observation"] and orig==before["move"],"prefix changed")
        if a!=orig:
            require(a["action_type"]==orig["action_type"]=="DISCARD","non-discard changed")
            changes+=1
        expected=arm!="free" and a["action_type"]=="DISCARD"
        require(expected==(distribution is not None),"missing chosen distribution")
        if expected:
            require(len(distribution)==25 and all(isfinite(p) and p>=0 for p in distribution)
                    and abs(sum(distribution)-1)<1e-9,"bad distribution")
        rows.append(dict(move=a,original=orig,observation=t["observation_sha256"],misfire=fb["misfire"],
                         prediction=distribution))
    if ref is not None and not changes:
        require(len(rows)==len(ref["rows"]) and result["score"]==ref["score"],"unexplained change")
    return dict(score=result["score"],changes=changes,rows=rows,aux=result["auxiliary"])


def screen(db,jobs,base):
    codes,tests={},{}
    for arm in ARMS:
        for name in NAMES:
            tag=arm+"/"+name
            try:
                codes[tag]=candidate(db,arm,name)
            except (ValueError,TypeError,SyntaxError,KeyError,IndexError,RuntimeError) as exc:
                tests[tag]={"parse":type(exc).__name__}
    def validate(tag):
        try:
            return probe(jobs[SCREEN[0]].data,base,tag.split("/")[0],codes[tag])
        except RuntimeError as exc:
            print("probe error",tag,str(exc)[-140:],flush=True)
            return {"guest":"error"}
    with ThreadPoolExecutor(max_workers=4) as pool:
        tests.update(dict(zip(codes,pool.map(validate,codes),strict=True)))
    print("independent checks",tests,flush=True)
    passing=[tag for tag,res in tests.items() if res and set(res.values())=={"ok"}]
    require(passing,"no viable candidates")
    work=[(tag,k) for k in SCREEN for tag in passing]
    def one(pair):
        tag,k=pair
        try:
            r=play(jobs[k],base,tag.split("/")[0],codes[tag])
            return dict(score=r["score"],identity=sha(dump(r)))
        except RuntimeError as exc:
            print("screen error",tag,k,str(exc)[-120:],flush=True)
            return dict(score=None,error=type(exc).__name__)
    scores={tag:{} for tag in passing}
    with ThreadPoolExecutor(max_workers=5) as pool:
        for (tag,k),r in zip(work,pool.map(one,work),strict=True):
            scores[tag][k]=r
    totals={t:sum(v["score"] for v in s.values()) for t,s in scores.items()
            if len(s)==len(SCREEN) and all(v["score"] is not None for v in s.values())}
    winners={}
    for arm in ARMS:
        valid=sorted(t for t in totals if t.startswith(arm+"/"))
        if valid:
            winners[arm]=max(valid,key=totals.get)
    record=dict(tests=tests,scores=scores,totals=totals,winners=winners,
                digests={t:sha(code) for t,code in codes.items()})
    archive=ROOT/"selection_single_read.json"
    if archive.exists():
        prior=read(archive)
        require(prior["tests"]==tests and prior["digests"]==record["digests"],"altered candidates")
        recovered=matched=0
        for tag,games_before in prior["scores"].items():
            for k,old in games_before.items():
                if old["score"] is not None:
                    require(scores[tag][k]==old,"earlier result did not reproduce")
                    matched+=1
                else:
                    require(scores[tag][k]["score"] is not None,"unresolved trace")
                    recovered+=1
        print("unchanged",matched,"recovered",recovered)
    print("six-game sums",totals,"fixed",winners,flush=True)
    fresh.freeze(ROOT/"selection.json",record)
    require(winners,"no complete candidates")


def fixed(db):
    s=read(ROOT/"selection.json")
    chosen={}
    for arm,tag in s["winners"].items():
        code=candidate(db,arm,tag.split("/")[1])
        require(sha(code)==s["digests"][tag],"different program")
        chosen[arm]=code
    return chosen


def run(name):
    require(name in ("screen","original","extension","new"),"choose screen/original/extension/new")
    plan.check_images(benchmarks=("hanabi",))
    jobs,base=settings()
    with ledger.exclusive(ROOT), closing(ledger.open_db(ROOT,True)) as db:
        require(dump(getpin(db,"design"))==dump(design()),"generation protocol drift")
        require(db.execute("select count(*) from req where state='ok'").fetchone()[0]==9,"receipts missing")
        if name=="screen":
            screen(db,jobs,base)
            return
        versions=fixed(db)
        opener=None
        if name=="new":
            jobs=extra(jobs)
            opener=opening
            fresh.freeze(ROOT/"new_design.json",dict(conditions={k:j.spec for k,j in jobs.items()},
                         chosen={k:sha(v) for k,v in versions.items()},base=sha(base),h22=sha(H22.read_bytes()),
                         comparison="split - guarded",batch=sha(Path(__file__).read_bytes())))
            data={k:{} for k in jobs}
            source=read(H22)["files"]
            def make(pair):
                k,method=pair
                if method=="discard":
                    return ranking.play(jobs[k],base,("DISCARD",),source,data[k]["guarded"],"discard",opening=opener)
                return control(jobs[k],base if method=="guarded" else None,opener)
            with ThreadPoolExecutor(max_workers=5) as pool:
                for group in (("guarded","p80"),("discard",)):
                    work=[(k,m) for k in jobs for m in group]
                    for (k,m),r in zip(work,pool.map(make,work),strict=True):
                        data[k][m]=r
                    print("controls",len(work),flush=True)
        elif name=="original":
            records=pure()
            guard=read(MAIN/"fallback.json")["records"]
            donor=read(OLD/"ranking.json")["discard"]
            jobs={k:jobs[k] for k in sorted(set(jobs)-set(SCREEN))}
            data={k:dict(guarded=guard[k],discard=donor[k],p80=records["P80/"+k]) for k in jobs}
        else:
            jobs=fresh.replication(jobs)
            opener=fresh.opening
            data={k:{m:r[m] for m in ("guarded","p80","discard")} for k,r in read(OLD/"fresh.json").items()}
        work=[(k,m) for k in jobs for m in versions]
        def generate_run(pair):
            k,arm=pair
            return play(jobs[k],base,arm,versions[arm],data[k]["guarded"],opener)
        with ThreadPoolExecutor(max_workers=5) as pool:
            for i,((k,arm),r) in enumerate(zip(work,pool.map(generate_run,work),strict=True),1):
                data[k][arm]=r
                if i%18==0:
                    print(name,i,"of",len(work),flush=True)
        for k,variants in data.items():
            require(len({v["rows"][0]["observation"] for v in variants.values()})==1,"initial state drift")
        fresh.freeze(ROOT/(name+".json"),data)
        print(name,len(data),{m:sum(v[m]["score"] for v in data.values()) for m in next(iter(data.values()))})


if __name__=="__main__":
    require(len(sys.argv)==2,"choose a single stage")
    run(sys.argv[1])
