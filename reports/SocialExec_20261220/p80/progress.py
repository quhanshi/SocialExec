"""Development-only changes vs R4. Payoffs use full games; first divergence is descriptive."""
from statistics import mean

from reports.SocialExec_20261220.p66.core import table
from .author import HERE, read, work
from .develop import development


def ancestor():
    root=HERE.parent/"p66"
    rows={r["pair"]:r for r in table(root/"pairs.csv") if r["name"]=="rhs-r4"}
    assert set(rows)=={t["pair_key"] for t in development()}
    result={}
    for pair,row in rows.items():
        report=read(root/row["proof"])
        assert report["sha256"]==row["sha256"]==work("rhs-r4").sha256
        assert report["pair"]==pair and len(report["turns"])==50
        moves="".join(str(t["report"]["move"]["action"]) for t in report["turns"])
        score=sum(t["outcome"]["payoff"] for t in report["turns"])
        assert set(moves)<={"0","1"} and score==float(row["score"])
        result[pair]=dict(score=score,actions=moves)
    return result


def changes():
    base=ancestor()
    for f in sorted((HERE/"waves").glob("*/development.json")):
        for name,rows in sorted(read(f).items()):
            if any(item["error"] for item in rows):
                continue
            assert len(rows)==len(base)
            for item in rows:
                old=base[item["pair"]]
                diffs=[i+1 for i,(a,b) in enumerate(zip(old["actions"],item["actions"],strict=True)) if a!=b]
                delta=item["score"]-old["score"]
                assert diffs or delta==0
                yield dict(wave=f.parent.name,name=name,pair=item["pair"],seat=item["seat"],
                           other=item["other"],r4=old["score"],score=item["score"],delta=delta,
                           first=diffs[0] if diffs else "",changed=len(diffs))


def totals(details):
    for name in sorted({r["name"] for r in details}):
        group=[r for r in details if r["name"]==name]
        wins=sum(r["delta"]>0 for r in group)
        losses=sum(r["delta"]<0 for r in group)
        average=mean(r["delta"] for r in group)
        yield dict(name=name,n=len(group),win=wins,tie=len(group)-wins-losses,loss=losses,
                   mean_delta=average,games_changed=sum(r["changed"]>0 for r in group),
                   actions_changed=sum(r["changed"] for r in group))


def local_comparison():
    """Post hoc I06 diagnostic only. A binary switch flips the immediate payoff at fixed history."""
    for stage in ("A","B"):
        for ep in read(HERE/"runs/i06"/stage/"trajectories.json"):
            rows=[]
            for report,info in zip(ep["reports"],ep["info"],strict=True):
                q=report["evidence"]["q"]
                bit=report["move"]["action"]
                assert 0<=q<=1 and bit in (0,1) and info["payoff"] in (-1,1)
                disagree=q!=0.5 and bit!=int(q<0.5)
                rows.append(("near" if 0.4<q<0.6 else "other",disagree,info["payoff"]))
            for label in ("near","other","all"):
                group=[(d,y) for k,d,y in rows if label=="all" or k==label]
                yield dict(stage=stage,seat=ep["pair"].split("::")[3],region=label,
                           n=len(group),payoff=sum(y for d,y in group),
                           changed=sum(d for d,y in group),immediate_delta=-2*sum(y for d,y in group if d))
