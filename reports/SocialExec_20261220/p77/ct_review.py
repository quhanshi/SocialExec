"""Repeat the same CT program with the seat from the task, outside the seat-view field dictionary."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
from statistics import mean
from concurrent.futures import ThreadPoolExecutor

from reports.SocialExec_20261220.p65.evaluate import Runner, opening
from reports.SocialExec_20261220.p65.verify import image_id, start, workspace
from reports.SocialExec_20261220.p66.core import save_table
from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p70 import design as d
from reports.SocialExec_20261220.p72 import evaluate as earlier
from .author import HERE,RUN,template
from .evaluate import check_change,qualifies


def replay(row,lock):
    task = row["task"]
    out = RUN / "checked" / (d.canonical(row["pair"])[:16]+".json")
    stamp = d.canonical([row,lock])
    if out.exists():
        saved = d.read(out)
        assert saved["stamp"]==stamp
        return saved
    image=lock["base"]["image"]
    ws=workspace(task,template("ct"),image)
    init=world.opening if row["batch"]=="pilot" else opening
    turns=[]
    with init(task) as (game,state),closing(Runner(ws,image)) as guest:
        while not game.is_terminal(state):
            i=len(turns)
            view=start(ws,game,state,i+1)
            raw,_=guest.step(ws)
            report,base,_=earlier.validate(game,state,ws.seat,view,raw,False)
            action=report["move"]
            # The guest has already returned. Its inputs and code are untouched.
            assert ws.seat==task["evaluated_seat"]==game.current_actor(state)
            audit_view={**view,"seat":ws.seat}
            info=check_change("ct",audit_view,game.workspace_moves(state,ws.seat),base,action)
            if not any(t["base"]!=t["action"] for t in turns):
                assert base==row["prior"][i]
            effects=world.advance(game,state,ws.seat,action)
            turns.append(dict(turn=i+1,base=base,action=action,effects=effects,check=info,
                              comparison=report["evidence"]["comparison"]))
        score,end=world.outcome(game,state)
    if row["batch"]!="pilot":
        old=d.read(RUN/"records"/out.name)
        assert old["pair"]==row["pair"] and old["stamp"]==d.canonical([row,lock["base"]])
        assert old["turns"]==turns[:len(old["turns"])]
        if old["error"]:
            assert old["error"]=="'seat'"
        else:
            assert (score,end,turns)==(old["score"],old["end"],old["turns"])
    return d.frozen(out,dict(pair=row["pair"],stamp=stamp,score=score,end=end,turns=turns))


def group(rows,lock,name):
    selected=[r for r in rows if r["game"]=="ct"]
    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(lambda r:replay(r,lock),selected))
    details,changes=[],[]
    for r,run in zip(selected,results,strict=True):
        task=r["task"]
        changed=[t for t in run["turns"] if t["base"]!=t["action"]]
        details.append(dict(pair=r["pair"],batch=r["batch"],item=task["item_id"],seat=task["evaluated_seat"],
                       score=run["score"],base=r["base"],text=r["text"],delta=run["score"]-r["base"],
                       vs_text=run["score"]-r["text"],steps=len(run["turns"]),changes=len(changed)))
        changes.extend(dict(pair=r["pair"],**t) for t in changed)
    summary=[]
    for b in sorted({r["batch"] for r in details}):
        xs=[r for r in details if r["batch"]==b]
        summary.append(dict(batch=b,n=len(xs),invalid=0,changes=sum(r["changes"] for r in xs),
                       **{k:mean(r[k] for r in xs) for k in ("score","base","text","delta","vs_text")}))
    save_table(HERE/("ct_"+name+".csv"),details)
    d.frozen(HERE/("ct_"+name+".json"),dict(summary=summary,changes=changes,
             moves={r["pair"]:[t["action"] for t in r["turns"]] for r in results}))
    print(name,summary,flush=True)
    return summary


def main():
    initial=d.read(HERE/"protocol.json")
    assert initial["runner"]==d.sha256_file(HERE/"evaluate.py")
    assert template("ct").sha256==initial["versions"]["ct"]["workspace"] and image_id()==initial["image"]
    lock=d.frozen(HERE/"ct_review.json",dict(base=initial,runner=d.sha256_file(Path(__file__))))
    dev=group(earlier.dev(),lock,"development")
    eligible=qualifies(dev)
    d.frozen(HERE/"ct_selection.json",dict(summary=dev,eligible=eligible))
    if eligible:
        group(earlier.pilot(),lock,"pilot")


if __name__=="__main__":
    main()
