"""Frozen-decision sensitivity analysis. Re-draw the future, never the prefix or the LLM response."""
from copy import deepcopy
from pathlib import Path
from time import monotonic
from unittest.mock import patch
import argparse

from socialrsi.adapters.benchmarks.rhs import tomsup_bridge
from socialrsi.experiments.socialexec_main import batch,episode,native
from socialrsi.experiments.socialexec_main.policy import Policy
from ..shadow import runner
from ..shadow.inputs import candidate, cases, dump, load, require, sha
from ..shadow.suffix import Continue
from .experiment import ROOT, panel

CHUNK = 16


def inputs(job):
    group,key,t = job
    path = ROOT/"branches"/group/f"{key}-{t}"
    return [load(path/(name+".json")) for name in ("keep","once")]


def seed_for(key,t,i):
    return int(sha(dump(["rhs-continuation-1",key,t,i]))[:8],16)


def install_reference(job,entry,refs,files):
    """Hold today's model action fixed. Change which file begins acting tomorrow."""
    group,key,t = job
    case,old,index = entry
    decision = load(ROOT/group/f"{key}-{t}.json")
    source,_,_ = candidate(key,old,index)
    require(sha(source)==decision["candidate"] and sha(files["rules.py"])==decision["active"],"wrong program")
    selected = int(decision["step"]["move"]!=refs[0]["turns"][t-1]["move"])
    prefix = refs[selected]["turns"][:t]
    require(prefix[-1]["move"]==decision["step"]["move"],"different current action")
    other = {**files,"rules.py":source}
    name = "switch" if selected else "install_next"
    path = ROOT/"branches"/group/f"{key}-{t}"/(name+".json")
    if not path.exists():
        native.save(path,episode.run(case,other,Continue(prefix)))
    result = load(path)
    require(result["initial"]==sha(dump(other)) and result["pair"]==refs[0]["pair"] and
            all(a["move"]==b["move"] and a["visible_sha"]==b["visible_sha"] and a["actual"]==b["actual"]
                for a,b in zip(prefix,result["turns"][:t],strict=True)),"install prefix drift")
    return other,result,selected


def simulate(job,entry,n,check,install=False):
    begin = monotonic()
    group,key,t = job
    case = entry[0]
    seat = case["evaluated_seat"]
    refs = inputs(job)
    folder = ROOT/("installs" if install else "draws")/group/f"{key}-{t}"
    files = batch.selected("rhs")
    require(all(row["initial"]==sha(dump(files)) and row["pair"]==case["pair_key"] for row in refs),"policy drift")
    actions = [row["turns"][t-1]["move"] for row in refs]
    require(actions[0]!=actions[1],"not a disagreement")
    if install:
        files,installed,chosen = install_reference(job,entry,refs,files)
    with native.opening(case) as (env,state), Policy("rhs",files,after_move=False) as policy:
        initial = native.prompt.observation(env,state,seat,1)["state"]
        for row in refs[0]["turns"][:t-1]:
            native.games.advance(env,state,seat,row["move"])
            require(state.history[-1]["opp_choice"]==row["actual"],"unmatched opponent")
        session = state.session
        point = sha(dump(native.prompt.observation(env,state,seat,t)))
        require(session.call("snapshot")=={"turn":t} and
                all(r["turns"][t-1]["visible_sha"]==point for r in refs),"snapshot drift")
        memo = {}
        def play(side,seed):
            require(session.call("restore",seed=seed)=={"turn":t},"snapshot failed")
            now = deepcopy(state,{id(session):session})
            ref = installed if install else refs[side]
            mine,theirs = [],[]
            while not env.is_terminal(now):
                k = now.round_no
                if k==t:
                    move = actions[side]
                else:
                    # Key contains every public action in this fixed opening.
                    h = (tuple(mine),tuple(theirs))
                    if h not in memo:
                        obs = native.prompt.observation(env,now,seat,k)
                        memo[h] = policy.propose(initial,obs)["move"]
                    move = memo[h]
                native.games.advance(env,now,seat,move)
                row = now.history[-1]
                mine.append(row["eval_choice"])
                theirs.append(row["opp_choice"])
                if seed is None:
                    expected = ref["turns"][k-1]
                    require(move==expected["move"] and row["opp_choice"]==expected["actual"] and
                            row["eval_payoff"]==expected["feedback"][0]["my_payoff"],"original action drift")
            score = env.score(now)["primary_score"]
            require(len(mine)==51-t and (seed is not None or score==ref["score"]),"score drift")
            # Truth is read only by this scorer after both policies have acted.
            return dict(score=score,my=mine,other=theirs,first=now.history[t-1]["eval_payoff"],
                        q=now.history[t-1]["q_truth"])
        def pair(seed):
            if install:
                return dict(seed=seed,selected=chosen,installed=play(chosen,seed))
            a,b = [play(side,seed) for side in (0,1)]
            require(a["other"][0]==b["other"][0] and a["q"]==b["q"] and a["first"]==-b["first"],
                    "different simultaneous opponent")
            return dict(seed=seed,active=a,once=b)
        original = pair(None)
        require(pair(seed_for(key,t,0))==pair(seed_for(key,t,0)),"non-repeatable matched draw")
        if check:
            print("matched original",key,t,"seconds",round(monotonic()-begin,1),flush=True)
            return
        for start in range(0,n,CHUNK):
            out = folder/f"{start:04}.json"
            if out.exists():
                continue
            rows = [pair(seed_for(key,t,i)) for i in range(start,start+CHUNK)]
            native.save(out,dict(key=key,group=group,turn=t,point=point,initial=sha(dump(files)),
                                 original=original,rows=rows))
            print("draws",key,t,start+CHUNK,"seconds",round(monotonic()-begin,1),flush=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--draws",type=int,default=128)
    p.add_argument("--workers",type=int,default=3)
    p.add_argument("--check",action="store_true")
    p.add_argument("--limit",type=int)
    p.add_argument("--changes-only",action="store_true")
    p.add_argument("--install",action="store_true")
    args = p.parse_args()
    require(0<args.draws<=1024 and args.draws%CHUNK==0,"choose a multiple of 16")
    items = cases()
    jobs = panel(items)
    def changed(job):
        group,key,t = job
        s = load(ROOT/group/f"{key}-{t}.json")["step"]
        return s["move"]!=s["initial_suggestion"]
    if args.changes_only:
        jobs = [job for job in jobs if changed(job)]
    jobs.sort(key=lambda job:(not changed(job),job[2]))
    if args.install:
        jobs.sort(key=lambda job:job[2])
    # This is local to this standalone scorer. The reference benchmark is unchanged.
    with patch.object(tomsup_bridge,"TOMSUP_WORKER",Path(__file__).with_name("fork_worker.py").resolve()):
        runner.run(jobs[:args.limit],lambda j:simulate(j,items[j[1]],args.draws,args.check,args.install),args.workers)


if __name__=="__main__":
    main()
