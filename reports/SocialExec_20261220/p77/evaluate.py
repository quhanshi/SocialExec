"""Audit narrow model-written policy changes in native development games, then conditionally screen."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from itertools import product
from pathlib import Path
from statistics import mean

from reports.SocialExec_20261220.p65.evaluate import Runner, opening
from reports.SocialExec_20261220.p65.verify import image_id, start, workspace
from reports.SocialExec_20261220.p66.core import save_table
from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p70 import design as d
from reports.SocialExec_20261220.p72 import evaluate as earlier
from socialrsi.agents.socialexec_checks.constraints import fits
from socialrsi.workspace.errors import DockerSandboxUnavailableError
from .author import HERE, RUN, PROMPT, source, template


def could_lose_last_copy(c, slot):
    """Worst case over all assignments of identities to slots satisfying clues and remaining counts."""
    fw = c["fireworks"]
    counts = Counter({(color,r):v-int(r<top) for color,top in fw.items() for r,v in enumerate(c["rank_copies"])})
    counts.subtract((x["color"],x["rank"]) for x in c["discard_pile"])
    hidden = counts.copy()
    hidden.subtract((x["color"],x["rank"]) for x in c["partner_hand"])
    cards = c["own_card_knowledge"]
    if len(cards)>5 or min(hidden.values())<0 or sum(hidden.values()) != len(cards)+c["deck_size"]:
        raise ValueError("Inconsistent public counts")
    allowed = [{p for p in product(k["plausible_colors"],k["plausible_ranks"]) if hidden[p]>0} for k in cards]
    if not fits(allowed,hidden):
        raise ValueError("No feasible hand")
    allowed[slot] = {(col,r) for col,r in allowed[slot] if r>=fw[col] and counts[col,r]==1
                     and all(counts[col,j]>0 for j in range(fw[col],r))}
    return fits(allowed,hidden)


def check_change(game, view, moves, base, action):
    if action==base:
        return {}
    if game=="ct":
        if (base["action"]!="propose" or action["action"]!="propose" or not any(
                m["player"]!=view["seat"] and m["action"]=="propose" for m in moves)):
            raise ValueError("Changed the wrong type of decision")
        delta = [y-x for x,y in zip(base["offer"],action["offer"],strict=True)]
        if sorted(delta) != [0,0,0,0,1]:
            raise ValueError("Counterproposal must retain exactly one more chip")
        return dict(chip=delta.index(1))
    if base["action_type"]!="DISCARD" or action["action_type"]!="DISCARD":
        raise ValueError("Non-discard override")
    if could_lose_last_copy(view,action["card_index"]):
        raise ValueError("Cannot rule out a live last copy")
    return dict(prior_exposed=could_lose_last_copy(view,base["card_index"]),new_exposed=False)


def rollout(r, lock):
    game,task = r["game"],r["task"]
    file = RUN/"records"/(d.canonical(r["pair"])[:16]+".json")
    stamp = d.canonical([r,lock])
    if file.exists():
        saved = d.read(file)
        assert saved["stamp"] == stamp
        return saved
    init = world.opening if r["batch"]=="pilot" else opening
    image = lock["image"]
    ws = workspace(task,template(game),image)
    turns,err = [],""
    changed = False
    with init(task) as (engine,state),closing(Runner(ws,image)) as guest:
        while not engine.is_terminal(state):
            i = len(turns)
            view = start(ws,engine,state,i+1)
            try:
                raw,_ = guest.step(ws)
                report,base,_ = earlier.validate(engine,state,ws.seat,view,raw,False)
                action = report["move"]
                info = check_change(game,view,engine.workspace_moves(state,ws.seat),base,action)
            except (KeyError,IndexError,ValueError,TypeError) as exc:
                err = str(exc)[-450:]
                break
            if not changed:
                assert base==r["prior"][i]
            changed = changed or action!=base
            effects = world.advance(engine,state,ws.seat,action)
            turns.append(dict(turn=i+1,base=base,action=action,effects=effects,check=info,
                              comparison=report["evidence"]["comparison"]))
        score,end = (None,"invalid") if err else world.outcome(engine,state)
        if not err and not changed:
            assert score==r["base"] and len(turns)==len(r["prior"])
    return d.frozen(file,dict(stamp=stamp,pair=r["pair"],game=game,batch=r["batch"],item=task["item_id"],
                               seat=ws.seat,turns=turns,error=err,base=r["base"],text=r["text"],score=score,end=end))


def evaluate(rows,lock,name):
    def job(r):
        try:
            return rollout(r,lock)
        except DockerSandboxUnavailableError as exc:
            if "docker info timed out" not in str(exc):
                raise
            return rollout(r,lock)

    results = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = {pool.submit(job,r):r["pair"] for r in rows}
        for f in as_completed(tasks):
            results[tasks[f]]=f.result()
            if len(results)%5==0:
                print(name,len(results),"/",len(rows),flush=True)
    paired,changes,summary = [],[],[]
    for r in rows:
        x=results[r["pair"]]
        rec={k:v for k,v in x.items() if k not in ("stamp","turns","error")}
        changed=[t for t in x["turns"] if t["base"]!=t["action"]]
        rec.update(steps=len(x["turns"]),changes=len(changed),invalid=int(bool(x["error"])))
        if x["error"]:
            print(x["game"],x["error"][-160:],flush=True)
        else:
            rec.update(delta=x["score"]-x["base"],vs_text=x["score"]-x["text"])
        paired.append(rec)
        changes.extend(dict(pair=x["pair"],**t) for t in changed)
    for game,b in sorted({(r["game"],r["batch"]) for r in paired}):
        group=[r for r in paired if r["game"]==game and r["batch"]==b]
        s=dict(game=game,batch=b,n=len(group),invalid=sum(r["invalid"] for r in group),
               steps=sum(r["steps"] for r in group),changes=sum(r["changes"] for r in group))
        if not s["invalid"]:
            for k in ("text","base","score","delta","vs_text"):
                s[k]=mean(r[k] for r in group)
        summary.append(s)
        print(s,flush=True)
    d.frozen(HERE/(name+"_changes.json"),dict(rows=changes))
    d.frozen(HERE/(name+"_traces.json"),{k:[t["action"] for t in r["turns"]] for k,r in results.items()})
    save_table(HERE/(name+".csv"),paired)
    save_table(HERE/(name+"_summary.csv"),summary)
    return summary


def qualifies(group):
    return (len(group)==2 and {r["batch"] for r in group}=={"original","added"}
            and all(not r["invalid"] and r["delta"]>=0 for r in group)
            and any(r["delta"]>0 for r in group))


def main():
    auth=d.read(HERE/"author.json")
    versions=d.read(HERE/"versions.json")["versions"]
    assert auth["plan"]==d.sha256_file(HERE/"PLAN.md") and auth["source"]==d.sha256_file(HERE/"author.py")
    assert all(versions[g]["source"]==d.sha256_file(source(g)) for g in PROMPT)
    active={g for g in PROMPT if versions[g]["workspace"]}
    assert all(template(g).sha256==versions[g]["workspace"] for g in active)
    dev=[r for r in earlier.dev() if r["game"] in active]
    image=image_id()
    assert image==d.panel()[0].image
    lock=d.frozen(HERE/"protocol.json",dict(auth=d.canonical(auth),versions=versions,image=image,
                                           runner=d.sha256_file(Path(__file__)),dev=d.canonical(dev)))
    summary=evaluate(dev,lock,"development")
    chosen={g:qualifies([r for r in summary if r["game"]==g]) for g in PROMPT}
    d.frozen(HERE/"selection.json",dict(chosen=chosen,summary=summary))
    print(chosen,flush=True)
    if any(chosen.values()):
        evaluate([r for r in earlier.pilot() if chosen.get(r["game"])],lock,"pilot")


if __name__=="__main__":
    main()
