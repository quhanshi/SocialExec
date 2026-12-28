"""Keep the template's choice of PLAY, DISCARD or HINT. Change only which discard/hint."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
from statistics import mean
import sys

from socialrsi.experiments.socialexec_loop import ledger,plan
from socialrsi.experiments.socialexec_loop.plan import require,dump,sha
from socialrsi.experiments.socialexec_skill.history import runtime
from socialrsi.experiments.socialexec_study.statistics import clustered
from .panel import panel,SCREEN,TEST
from .run import protocol
from .fallback import guarded_source
from .screen import files_for
from .risk import MAIN,ROOT
from .analyse import save

MASKS={"discard":("DISCARD",),"hint":("HINT",),"both":("DISCARD","HINT")}
SIMPLE=("oldest","protect","protect_oldest")
GUEST="""
import h22, frozen
trace=[]
def kind(a):
    t=a['action_type']
    return 'HINT' if t.startswith('REVEAL_') else t

def advise(state,events,memory):
    original,evidence=frozen.advise(state,events,memory)
    actual=original
    if kind(original) in allowed:
        choices=[a for a in state['legal_moves'] if kind(a)==kind(original)]
        restricted=dict(state,legal_moves=choices)
        actual,evidence=h22.advise(restricted,events,{})
        if actual not in choices:
            raise ValueError('ineligible action')
    trace.append(original)
    return actual,evidence
"""

DISCARD_ONLY="""
import frozen
trace=[]

def advise(state,events,memory):
    action,evidence=frozen.advise(state,events,memory)
    trace.append(action)
    if action['action_type']!='DISCARD':
        return action,evidence
    choices=[a for a in state['legal_moves'] if a['action_type']=='DISCARD']
    if protect:
        def marked(a):
            k=state['own_card_knowledge'][a['card_index']]
            return k.get('color') is not None or k.get('rank') is not None
        choices=[a for a in choices if not marked(a)] or choices
    if oldest:
        action=min(choices,key=lambda a:a['card_index'])
    elif action not in choices:
        action,evidence=frozen.advise(dict(state,legal_moves=choices),events,memory)
    if action not in choices:
        raise ValueError('not a permitted discard')
    return action,evidence
"""


def play(job,base,allowed,source,reference,key,*,opening=None):
    proposals=[]
    class Guest(runtime.Workspace):
        def __exit__(self,typ,exc,tb):
            try:
                if typ is None:
                    proposals.extend(self.run("import strategy;print(json.dumps(strategy.trace,allow_nan=False))"))
            finally:
                super().__exit__(typ,exc,tb)

    def workspace(task):
        files=files_for(task,base)
        original=files_for(task)
        for f in ("strategy.py","signals.py"):
            require(original[f]==source[f].encode(),"H22 source mismatch")
        files["frozen.py"]=files.pop("strategy.py")
        if key in SIMPLE:
            flags=f"protect={'protect' in key!r}\noldest={'oldest' in key!r}\n"
            files["strategy.py"]=(flags+DISCARD_ONLY).encode()
        else:
            files["h22.py"]=original["strategy.py"]
            files["strategy.py"]=(f"allowed={allowed!r}\n"+GUEST).encode()
        return Guest(task,files=files)
    game=runtime.episode(job,lambda *args:dump(dict(move="run",auto=True)),workspace_factory=workspace,opening=opening)

    def kind(a):
        return "HINT" if a["action_type"].startswith("REVEAL_") else a["action_type"]
    rows=[]
    changes=0
    for i,(t,alt) in enumerate(zip(game["turns"],proposals,strict=True)):
        a=t["move"]
        fb=t["public_feedback"][0]
        require(t["program"] and a==fb["move"] and fb["player"]==game["seat"],"invalid decision")
        if not changes:
            old=reference["rows"][i]
            require(old["observation"]==t["observation_sha256"] and old["move"]==alt,"different prefix")
        if a!=alt:
            require(kind(a)==kind(alt) and kind(a) in allowed,"different action type")
            changes+=1
        rows.append(dict(move=a,original=alt,observation=t["observation_sha256"],misfire=fb["misfire"]))
    if not changes:
        require(game["score"]==reference["score"] and len(rows)==len(reference["rows"]),"unexplained result")
    return dict(rows=rows,score=game["score"],changes=changes,aux=game["auxiliary"])


def run(simple=False):
    plan.check_images(benchmarks=("hanabi",))
    jobs=panel()
    ref=json.loads((MAIN/"fallback.json").read_text(encoding="utf8"))
    old=ref["records"]
    ids=sorted(old)
    require(set(ids)==set(jobs)-set(SCREEN),"wrong validation conditions")
    with closing(ledger.open_db(MAIN,True)) as db:
        base=guarded_source(protocol(db,jobs)[0])
    require(sha(base)==ref["modified"],"different base")
    source=json.loads(Path("reports/SocialExec_20261220/p66/snapshots/hanabi-h22.json").read_text(encoding="utf8"))["files"]
    masks={k:("DISCARD",) for k in SIMPLE} if simple else MASKS
    label="simple" if simple else "ranking"
    def one(task):
        k,key=task
        return play(jobs[k],base,masks[key],source,old[k],key)
    work=[(k,key) for k in ids for key in masks]
    results={}
    with ThreadPoolExecutor(max_workers=5) as pool:
        for task,r in zip(work,pool.map(one,work),strict=True):
            results[task]=r
            if len(results)%18==0: print("verified",len(results),flush=True)
    raw=dump({key:{k:results[k,key] for k in ids} for key in masks})
    path=ROOT/(label+".json")
    if path.exists(): require(path.read_text(encoding="utf8")==raw,"inconsistent rerun")
    else: path.write_text(raw,encoding="utf8")
    rows=[]
    for k in ids:
        spec=jobs[k].spec
        row=dict(id=k,deck=spec["base_unit"],partner=spec["partner"],seat=spec["seat"],
                 sample="main" if k in TEST else "supplement",guarded=old[k]["score"])
        for key in masks:
            r=results[k,key]
            row.update({key:r["score"],key+"_changes":r["changes"],key+"_exhausted":int(r["aux"]["life_exhausted"])})
        rows.append(row)
    save(label+".csv",rows)
    for key in masks:
        d=[r[key]-r["guarded"] for r in rows]
        est=clustered([(r["deck"],v) for r,v in zip(rows,d,strict=True)])
        print(key,mean(r[key] for r in rows),sum(d),est["mean"],est["bootstrap95"],
              [sum(x>0 for x in d),d.count(0),sum(x<0 for x in d)])
        for name in ("main","supplement"):
            print(name,mean(r[key]-r["guarded"] for r in rows if r["sample"]==name))
        print("changed,exhausted",*(sum(r[key+"_"+x] for r in rows) for x in ("changes","exhausted")))


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--simple"]),"optional --simple only")
    run(bool(sys.argv[1:]))
