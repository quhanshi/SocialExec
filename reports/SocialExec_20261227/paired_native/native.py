"""Paired environment runner. No score table or old transcript is used to play a game."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager, ExitStack
from pathlib import Path
import csv, json, sys, threading, time

from socialrsi.agents.social_tom.local_baselines import python_session
from socialrsi.adapters.benchmarks.hanabi.adapter import NativeHanabiAdapter
from socialrsi.experiments.social_tom_prefix import ADAPTERS
from socialrsi.experiments.socialexec_loop import plan, prompt
from socialrsi.experiments.socialexec_loop.plan import dump, sha, require
from socialrsi.experiments.socialexec_study import games, decision
from ..task_initial import verify
from ..task_revision.offline import modules
from ..task_table.play import source

HERE = Path(__file__).resolve().parent
RUN = Path("runs/paired_native_20261227")
HAN = HERE.parent/"task_initial/repeat/r1/workspaces/files/brief_C"
WORKERS = 16


def load_csv(file):
    with file.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def panel():
    items = {}
    for r in load_csv(HERE/"panel.csv"):
        g=r["benchmark"]
        r.update(env_seed=int(r["env_seed"]),repeat=int(r["repeat"]),split=r["original_split"])
        require(r['model']==plan.MODEL and r['reasoning_effort']=="low" and r['max_tokens']=="32768","model")
        require("::".join([g,r['protocol_version'],r['item_id'],r['evaluated_seat'],r['other_roles'],
                          "s"+str(r['env_seed']),"r"+str(r['repeat'])])==r['pair_key'],"condition")
        k=g+str(1+sum(t['benchmark']==g for t in items.values())).zfill(2)
        items[k]=r
    require(len(items)==len(set(t["pair_key"] for t in items.values()))==36,"panel size")
    return items


@contextmanager
def opening(row):
    name,seat=row['benchmark'],row['evaluated_seat']
    game=NativeHanabiAdapter() if name=='hanabi' else ADAPTERS[name]()
    state=game.initialize(row,seed=row['env_seed'])
    try:
        spec=getattr(state,{"ct":"board_spec","rhs":"seed_spec","hanabi":"deck_spec"}[name])
        require(game.protocol_version==row['protocol_version'] and spec.split==row["split"] and
                spec.opening_sha256()==row["opening_sha256"] and game.evaluated_seat(state)==seat,"bad opening")
        seed=getattr(spec,{"ct":"board_index","rhs":"env_seed","hanabi":"deck_seed"}[name])
        require(seed==row["env_seed"] and row["repeat"]==0,"seed mismatch")
        if not game.is_terminal(state) and game.current_actor(state)!=seat:
            game.advance_non_evaluated(state,None)
        yield game,state
    finally:
        if hasattr(game,'close_state'):
            game.close_state(state)


def freeze(path, record):
    text=dump(record)
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists():
        require(path.read_text(encoding="utf8")==text,"frozen record mismatch: "+path.name)
    else:
        tmp=path.with_suffix(".new")
        tmp.write_text(text,encoding="utf8")
        tmp.replace(path)


def checked(files):
    parsed,joined,_,_=verify.parse_sources(dump(files),True)
    return source(dump({"code":joined}))


def bundle(folder):
    files={name:(folder/name).read_text(encoding="utf8") for name in ("rules.py","tests.py")}
    if folder==HAN:
        r=next(x for x in load_csv(HERE.parent/'task_initial/repeat/programs.csv')
               if x["program"]=="r1_files_brief_C")
        require(all(sha(files[f])==r[f[:-3]+"_sha"] for f in files),"Hanabi program drift")
    checked(files)
    return files


class Policy:
    def __init__(self,files):
        self.version=sha(files["rules.py"])
        code=modules(checked(files))
        files={k+".py":v.encode() for k,v in code.items()}
        files['seat.py']=(HERE/'seat.py').read_bytes()
        self.guest=python_session(plan.IMAGE,threading.BoundedSemaphore(1),files=files)
        self.first=True

    def close(self):
        self.guest.close()

    def __enter__(self):
        return self

    def __exit__(self,*args):
        self.close()

    def compute(self,obs,initial):
        init="import seat,json\norigin=json.loads("+repr(dump(initial))+")\n" if self.first else ""
        out=self.guest.run_code(init+"print(json.dumps(seat.compute(origin,json.loads("+repr(dump(obs))+")),allow_nan=False))",timeout_s=9)
        if not out.get('ok') or out.get('truncated'):
            raise RuntimeError("guest: "+str(out.get("stderr",""))[-360:])
        self.first=False
        return json.loads(out["stdout"])


def play(row,files,controller=None,progress=None):
    seat,name=row["evaluated_seat"],row["benchmark"]
    turns=[]
    with opening(row) as (game,state), Policy(files) as policy, ExitStack() as stack:
        if controller is not None:
            stack.callback(controller.close)
        while not game.is_terminal(state):
            turn=len(turns)+1
            require(turn<=100 and game.current_actor(state)==seat,"turn")
            obs=prompt.observation(game,state,seat,turn)
            if turn==1:
                initial=obs["state"]
            if controller is None:
                move=policy.compute(obs,initial)
                info={"suggestion":move,"version":policy.version}
            else:
                move,info=controller.decide(obs,initial,policy,turns)
            require(decision.legal(name,obs['state'],move),"invalid committed action")
            games.advance(game,state,seat,move)
            before=obs["history"]
            after=game.workspace_moves(state,seat)
            require(after[:len(before)]==before,"public history mismatch")
            feedback=after[len(before):]
            prompt.public_only(feedback)
            entry=dict(turn=turn,move=move,visible_sha=sha(dump(obs)),feedback=feedback,
                       actual=decision.new_feedback(name,feedback),**info)
            turns.append(entry)
            if progress:progress(entry)
        raw=game.score(state)
        require(not raw.get("parse_failed") and raw["primary_score"] is not None,"no score")
        require(name!="rhs" or len(turns)==50,"missing rounds")
        require(name!="hanabi" or not raw['auxiliary_metrics']['life_exhausted'] or raw['primary_score']==0,"score")
        return dict(pair=row["pair_key"],opening=row["opening_sha256"],turns=turns,
                    initial=policy.version,score=raw["primary_score"],termination=raw["termination_reason"])


def replay(row,record):
    require((record["pair"],record["opening"])==(row["pair_key"],row["opening_sha256"]),"pair")
    seat=row["evaluated_seat"]
    with opening(row) as (game,state):
        for t,step in enumerate(record["turns"],1):
            obs=prompt.observation(game,state,seat,t)
            require(sha(dump(obs))==step['visible_sha'] and step['turn']==t,"view changed")
            games.advance(game,state,seat,step["move"])
            require(game.workspace_moves(state,seat)==obs['history']+step['feedback'],"feedback changed")
        require(game.is_terminal(state),"incomplete")
        score=game.score(state)
        require(score['primary_score']==record['score'] and score['termination_reason']==record['termination'],"replay")


def pure(name, test=False):
    plan.check_images()
    rows=[(k,r) for k,r in panel().items() if r['benchmark']==name]
    files=bundle(HAN if name=='hanabi' else HERE/'selected'/name)
    require(verify.selftest(files,checked(files))['status']=='passed',"selftest failed")
    def run(item):
        k,row=item
        path=RUN/"pure"/(k+".json")
        if path.exists():
            data=json.loads(path.read_bytes())
            require(data['initial']==sha(files["rules.py"]),"program mismatch")
        else:
            data=play(row,files)
            freeze(path,data)
        replay(row,data)
        print(k,"pure checked",len(data['turns']),flush=True)
    if test:
        run(rows[0])
    else:
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            jobs={pool.submit(run,i):i[0] for i in rows}
            for f in as_completed(jobs):
                f.result()


if __name__=='__main__':
    pure(sys.argv[1], "test" in sys.argv)
