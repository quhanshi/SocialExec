"""Describe already-scored actions. No new decisions or access to hidden states."""
from collections import Counter
from statistics import median

from reports.SocialExec_20261220.p66.core import save_table
from reports.SocialExec_20261220.p67.analysis import feature
from .panels import GAMES, HERE, ROOT, NATIVE, frozen, read, sha256_file, template
from .report import check_batch, validate_stop


def rhs_effects(row):
    mechanisms=Counter()
    changes=[]
    for t,(move,run,info) in enumerate(zip(row["moves"],row["reports"],row["info"],strict=True),1):
        ev=run["evidence"]
        if "prior" not in ev:
            mechanisms["original"]+=1
            continue
        target=ev["alternative"] if ev["prefer_alternative"] else ev["prior"]
        assert move==target and (ev["prior"]!=move)==ev["prefer_alternative"]
        mechanics=ev["comparison"].get("mechanism","comparison")
        mechanisms[mechanics]+=1
        if ev["prefer_alternative"]:
            assert ev["prior"]["action"]==1-move["action"] and info["payoff"] in (-1,1)
            changes.append((t,info["payoff"]))
    return dict(changed=len(changes),first=changes[0][0] if changes else None,
                won_changes=sum(p>0 for _,p in changes),same_round=2*sum(p for _,p in changes),
                original_confident=mechanisms["original_confident"],pressure=mechanisms["response_pressure"],
                provisional=mechanisms["provisional"],probe=mechanisms["elicit"])


def describe(game, version, stage):
    folder=HERE/game/version/stage
    names=read(folder/"pairs.json")
    work=read(folder/"trajectories.json")
    base=read(HERE/game/"text"/stage/"episodes.json")
    for p,r in zip(names,work,strict=True):
        old=base[p["pair"]]
        row=dict(game=game,version=version,stage=stage,item=p["item"],seat=p["seat"],
                 other=p["other"],delta=p["delta"])
        for arm,s in (("program",r),("text",old)):
            row.update({arm+"_"+k:v for k,v in feature(game,s).items()})
        if game=="rhs":
            row.update(rhs_effects(r))
        yield row


def chosen(game, data):
    # Selection uses the two qualifying rounds only. The reference outcome never enters.
    first,=[r for r in data if r["stage"].startswith("B") and r["fresh"] and r["positive"]]
    v=first["version"]
    assert any(r["stage"]=="A" and r["version"]==v and r["positive"] for r in data)
    program=template(game,v)
    path=(HERE.parent/"p66"/"snapshots"/(NATIVE[game]+".json") if v=="v0"
          else HERE/game/"programs"/(v+".json"))
    return dict(version=v,benchmark=game,path=path.relative_to(ROOT).as_posix(),sha256=program.sha256,
                qualified_on=["A",first["stage"]],reference="C",file_sha256=sha256_file(path))


def export():
    registry={}
    by_batch=[]
    for game in GAMES:
        items=[]
        paths=sorted((HERE/game).glob("v*/*/result.json"),key=lambda p:(int(p.parents[1].name[1:]),p.parent.name))
        data=[check_batch(p) for p in paths]
        validate_stop(game,data,True)
        registry[game]=chosen(game,data)
        for batch in data:
            v,s=batch["version"],batch["stage"]
            rows=list(describe(game,v,s))
            items.extend(rows)
            omitted=list(batch["omit"].values())
            by_batch.append(dict(game=game,version=v,stage=s,chosen=v==registry[game]["version"],
                    fresh=batch["fresh"],n=len(rows),starts=len(batch["totals"]),score=batch["score"],
                    text=batch["text"],delta=batch["delta"],wtl=batch["wtl"],
                    median=median(r["delta"] for r in rows),without_min=min(omitted,default=None),
                    without_max=max(omitted,default=None),reference_only=batch["reference_only"]))
        save_table(HERE/game/"evidence.csv",items)
    save_table(HERE/"sensitivity.csv",by_batch)
    frozen(HERE/"selected.json",registry)
    print("Verified workspace files and stop decisions",[(g,s["version"]) for g,s in registry.items()])


if __name__=="__main__":
    export()
