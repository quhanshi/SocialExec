"""Recompute stop decisions and summaries from paired actions. No calls to models or agents."""
from argparse import ArgumentParser
from decimal import Decimal

from reports.SocialExec_20261220.p66.core import save_table, table
from reports.SocialExec_20261220.p69.analyze import ledger
from .panels import (GAMES, HERE, IMAGES, RUN, canonical, groups, original, read, sha256_file,
                     summary, template, pilot)


def check_episode(ep,task,arm):
    assert (ep["arm"],ep["opening"],ep["pair"]) == (arm,task.opening_sha256,task.pair_key)
    assert ep["moves_sha256"]==canonical(ep["moves"]) and len(ep["moves"])==len(ep["info"])
    assert ep["score"] is not None and ep["end"]
    if task.benchmark=="rhs":
        assert len(ep["moves"])==50 and all(t["payoff"] in (-1,1) for t in ep["info"])
        assert sum(t["payoff"] for t in ep["info"]) == ep["score"]


def check_batch(path):
    folder=path.resolve().parent
    game,version,stage=folder.relative_to(HERE).parts
    targets=groups(game)[stage]
    program=template(game,version).sha256
    version_lock=read(folder/"version.json")
    assert version_lock["program"]==program
    assert version_lock["protocol"]==canonical(read(HERE/"protocol.json"))
    assert version_lock["cases"]==canonical([dict(task=t.manifest_entry(),wave=stage) for t in targets])
    records=read(folder/"trajectories.json")
    text=read(HERE/game/"text"/stage/"episodes.json")
    assert set(text)=={t.pair_key for t in targets}
    ref=pilot.references(pilot.panel()) if stage=="A" else {}
    pairs=read(folder/"pairs.json")
    assert table(folder/"pairs.csv")==[{k:str(v) for k,v in r.items()} for r in pairs]
    for row,ep,t in zip(pairs,records,targets,strict=True):
        old=text[t.pair_key]
        check_episode(ep,t,"program")
        check_episode(old,t,"text")
        if stage=="A":
            assert old==ref[t.pair_key,"text"]
            if version=="v0":
                assert all(ep[k]==ref[t.pair_key,"p66"][k] for k in ("score","moves","end"))
        assert ep["program"]==program and [s["move"] for s in ep["reports"]]==ep["moves"]
        assert row==dict(pair=t.pair_key,item=t.item_id,seat=t.evaluated_seat,other=t.other_roles,
                         seed=t.env_seed,opening=t.opening_sha256,score=ep["score"],text=old["score"],
                         delta=ep["score"]-old["score"],steps=len(ep["moves"]),end=ep["end"],valid=True)
    data=summary(game,version,stage,program,pairs)
    data["fresh"]=False
    if stage!="A":
        entry=read(HERE/game/"text"/stage/"entered.json")
        assert entry["tasks"]==version_lock["cases"] and entry["protocol"]==version_lock["protocol"]
        data["fresh"]=entry["program"]==program
        if data["fresh"]:
            assert entry["version"]==version
    assert data==read(path)
    return data


def validate_stop(game,rows,complete):
    marks={}
    for s in rows:
        v=s["version"]
        marks[v,s["stage"]]=s
    chain=[s for s in groups(game) if s.startswith("B")]
    for (v,s),x in marks.items():
        if s=="A":
            continue
        assert marks[v,"A"]["positive"] and x["program"]==marks[v,"A"]["program"]
        if s in chain:
            assert all(marks[v,prev]["positive"] and not marks[v,prev]["fresh"]
                       for prev in chain[:chain.index(s)])
    winners=[x for x in rows if x["stage"] in chain and x["fresh"] and x["positive"]]
    references=[x for x in rows if x["stage"]=="C"]
    assert len(winners)<=1 and len(references)<=1
    if complete:
        assert references, "Unfinished task: "+game
    if not references:
        assert not (HERE/game/"stopped.json").exists()
        return
    winner,=winners
    last,=references
    assert last["fresh"] and last["reference_only"]
    assert (winner["version"],winner["program"])==(last["version"],last["program"])
    assert read(HERE/game/"stopped.json")==dict(
        version=winner["version"],program=winner["program"],reference=canonical(last))


def holdout(game):
    previous=read(original.HERE/"holdout.json")[game]
    excluded=set(previous["exclude_from_formal_evaluation"])
    openings={t.item_id for t in original.pool(game)}
    used={}
    for s,items in groups(game).items():
        if s=="A" or not (HERE/game/"text"/s/"entered.json").exists():
            continue
        batch={t.item_id for t in items}
        assert excluded.isdisjoint(batch)
        excluded.update(batch)
        used[s]=sorted(batch)
    remaining=sorted(openings-excluded)
    assert remaining
    return dict(entered=used,exclude_from_formal_evaluation=sorted(excluded),
                remaining_count=len(remaining),remaining_items_sha256=canonical(remaining))


def expenses(check_logs):
    items=[]
    for f in sorted(HERE.glob("*/*/*/usage.json")):
        game,source,stage=f.parent.relative_to(HERE).parts
        assert source in ("author","text")
        u=read(f)
        if check_logs:
            assert ledger(RUN/game/source/stage)[0]==u
        assert Decimal(u["usd"])<=Decimal(u["booked"])<=3 and not u["unsettled"]
        assert u["requests"]==u["successful"]+u["failures"]
        items.append(dict(game=game,source=source,stage=stage,**u))
    total={k:sum(x[k] for x in items) for k in ("requests","successful","failures","unpriced")}
    total.update({k:str(sum(Decimal(x[k]) for x in items)) for k in ("usd","booked")})
    return dict(total=total,batches=items)


def report(complete=False,check_logs=False):
    protocol=read(HERE/"protocol.json")
    assert protocol["design"]==canonical(read(HERE/"design.json"))
    assert IMAGES==read(HERE/"design.json")["images"]
    if check_logs:
        from .panels import ROOT
        assert all(sha256_file(ROOT/k)==v for k,v in protocol["code"].items())
    rows=[]
    for g in GAMES:
        batches=[check_batch(p) for p in sorted((HERE/g).glob("v*/*/result.json"))]
        validate_stop(g,batches,complete)
        rows.extend(batches)
    reservations={g:holdout(g) for g in GAMES}
    costs=expenses(check_logs)
    if complete:
        from .panels import frozen
        for game in GAMES:
            assert set(reservations[game]["entered"])=={x["stage"] for x in costs["batches"]
                                    if x["game"]==game and x["source"]=="text"}
        frozen(HERE/"holdout.json",reservations)
        frozen(HERE/"usage.json",costs)
        frozen(HERE/"audit.json",dict(summary=rows,version=sha256_file(HERE/"report.py")))
        save_table(HERE/"summary.csv",[{k:v for k,v in x.items() if k not in ("omit","totals","rows")} for x in rows])
    print("Verified",len(rows),"batches,",sum(x["n"] for x in rows),"pairs",costs["total"])
    print("Remaining native IDs",{g:x["remaining_count"] for g,x in reservations.items()})


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("--complete",action="store_true")
    p.add_argument("--check-logs",action="store_true")
    report(**vars(p.parse_args()))
