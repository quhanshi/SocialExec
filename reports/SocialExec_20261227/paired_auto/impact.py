"""Post-game diagnostics. A common frozen continuation for both actions at each observed fork."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from .results import write, verified
from .run import RUN, ROOT, plan, selected, panel, dump, sha, ledger, freeze, require
from ..paired_native.native import opening, games, prompt, decision, Policy
from socialrsi.workspace.policy_file import PolicyFile


def evaluate(key, row, episode):
    before = json.loads((RUN/"pure"/(key+".json")).read_bytes())
    name, seat = row["benchmark"], row["evaluated_seat"]
    files = selected(name)
    require(before["pair"] == episode["pair"] == row["pair_key"] and
            before["initial"] == episode["initial"] == sha(files["rules.py"]), "different inputs")
    steps = episode["turns"]
    tag = sha(dump([before, episode, files]))
    path = ROOT/"impact"/(key+".json")
    if path.exists():
        cached = json.loads(path.read_bytes())
        require(cached["inputs"]==tag,"stale evaluation")
        return cached["rows"]

    # V(t) is earned by replaying t actual actions then running the frozen program.
    # Adjacent V's only differ if the model or an installed policy deviated on that view.
    same = ([t["move"] for t in steps]==[t["move"] for t in before["turns"]])
    shadow, changes = {}, {}
    if same:
        require(episode["score"]==before["score"],"nondeterministic score")
        for step, orig in zip(steps,before["turns"],strict=True):
            require(step["visible_sha"]==orig["visible_sha"],"different state")
            shadow[step["turn"]]=orig["move"]
    else:
        cut = 0
        with Policy(files) as policy:
            while True:
                fork = None
                with opening(row) as (game, state):
                    t = 0
                    while not game.is_terminal(state):
                        t += 1
                        require(t<=100 and game.current_actor(state)==seat,"wrong turn")
                        obs = prompt.observation(game,state,seat,t)
                        if t==1: initial = obs["state"]
                        if fork is None:
                            step = steps[t-1]
                            require(sha(dump(obs))==step["visible_sha"],"prefix mismatch")
                        if t<=cut:
                            move=step["move"]
                        else:
                            move=policy.compute(obs,initial)
                            if fork is None:
                                shadow[t]=move
                                if step["move"]!=move: fork=t
                        if cut==0:
                            require(move==before["turns"][t-1]["move"],"pure policy drift")
                        require(decision.legal(name,obs["state"],move),"illegal alternative")
                        games.advance(game,state,seat,move)
                    result=game.score(state)
                    score=result["primary_score"]
                    require(score is not None and not result.get("parse_failed"),"not scored")
                    if cut==0:
                        require(score==before["score"] and t==len(before["turns"]),"pure endpoint")
                    else:
                        changes[cut].append(score)
                    if fork is None:
                        require(t==len(steps) and score==episode["score"] and
                                result["termination_reason"]==episode["termination"],"delegated endpoint")
                        break
                    changes[fork]=[score]
                    cut=fork
    rows=[]
    for step in steps:
        t=step["turn"]
        orig=shadow[t]
        modified=step["version"]!=episode["initial"][:16]
        advice=step["suggestion"]
        require(modified or advice in (None,orig),"drift in unmodified advice")
        if t not in changes and not modified:continue
        start, end = changes.get(t,(None,None))
        rows.append(dict(key=key,game=name,turn=t,trigger="+".join(step["reasons"]) or "automatic",
                         edited=int(modified),applied_via_program=int(step["program"]),
                         advice_changed=int(advice is not None and orig!=advice),move_changed=int(orig!=step["move"]),
                         initial_move=dump(orig),current_advice=dump(advice),action=dump(step["move"]),
                         frozen_then_frozen=start,actual_then_frozen=end,delta=end-start if start is not None else 0))
    require(sum(x["delta"] for x in rows)==episode["score"]-before["score"],"unexplained gap")
    freeze(path,dict(inputs=tag,rows=rows))
    print(key,"differences",len(changes),"edited turns",sum(x["edited"] for x in rows),flush=True)
    return rows


def continue_with(row, steps, cut, files, expected):
    """Freeze either side of the edit and play from the exact pre-action view."""
    with opening(row) as (game,state), Policy(files) as policy:
        t=0
        seat=row["evaluated_seat"]
        while not game.is_terminal(state):
            t+=1
            require(t<=100 and game.current_actor(state)==seat,"wrong turn")
            view=prompt.observation(game,state,seat,t)
            if t==1:initial=view["state"]
            if t<=cut:require(sha(dump(view))==steps[t-1]["visible_sha"],"wrong edit prefix")
            move=steps[t-1]["move"] if t<cut else policy.compute(view,initial)
            if t==cut:require(move==expected,"different edit recommendation")
            require(decision.legal(row["benchmark"],view["state"],move),"invalid alternative")
            games.advance(game,state,seat,move)
        result=game.score(state)
        require(t>=cut and not result.get("parse_failed") and result["primary_score"] is not None,"unscored edit")
        return result["primary_score"]


def edits(db,k,row,episode):
    steps=episode["turns"]
    files=selected(row["benchmark"])
    source=PolicyFile(files["rules.py"])
    for t in steps:
        if t["version_before"]==t["version"]:continue
        require(t["version_before"]==source.version,"version before edit")
        before=dict(files,**{"rules.py":source.source})
        for i,a in enumerate(t["attempts"],1):
            if a.get("tool") not in ("Edit","Write","Revert"):continue
            cmd=db.execute("select answer from req where scenario=? and turn=? and state='ok'",
                           (f"online/{k}/{i}",t["turn"])).fetchone()[0]
            require(sha(cmd)==a["response"],"different edit request")
            # The next request contains the receipt for the attempted file operation.
            msg=db.execute("select body from req where scenario=? and turn=? and state='ok'",
                           (f"online/{k}/{i+1}",t["turn"])).fetchone()[0]
            receipt=json.loads(json.loads(msg)["messages"][1]["content"])["operations"][-1]
            require(sha(dump(receipt))==a["result"],"wrong edit receipt")
            if receipt.get("selftest")=="passed":source.apply(cmd)
        require(t["version"]==source.version,"version after edit")
        after=dict(files,**{"rules.py":source.source})
        pre=continue_with(row,steps,t["turn"],before,t["initial_suggestion"])
        post=continue_with(row,steps,t["turn"],after,t["suggestion"])
        yield dict(key=k,turn=t["turn"],old_version=t["version_before"],new_version=t["version"],
                   old_policy_only=pre,new_policy_only=post,delta=post-pre,actual=episode["score"])


def main():
    plan.check_images()
    rows = panel()
    with closing(ledger.open_db(ROOT,True)) as db:
        tasks=[(k,row,verified(db,k)) for k,row in rows.items() if (ROOT/"verified"/(k+".json")).exists()]
    with ThreadPoolExecutor(4) as pool:
        groups=list(pool.map(lambda args:evaluate(*args),tasks))
    data=[item for group in groups for item in group]
    if len(tasks)==len(rows):
        write("impact.csv",data)
        with closing(ledger.open_db(ROOT,True)) as db:
            changes=[r for args in tasks for r in edits(db,*args)]
        if changes:write("edits.csv",changes)
    print("evaluated",len(tasks),"of",len(rows),"different decisions",sum(x["move_changed"] for x in data))


if __name__=="__main__":main()
