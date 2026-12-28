"""Offline diagnostic. Compare two forecasts in the same no-recovery scenario.

The observed scores only enter the analysis after the alternative has been screened.
Nothing here is a live policy or an additional model request.
"""
from statistics import fmean

from socialrsi.experiments.socialexec_study.statistics import clustered
from .offline import HERE, PRIOR, export
from .study import ARMS, ROOT, Policy, ac, dump, load, native, packets, previous, require, sha


def features(row, p):
    # In these CT opening reports a sole outcome is an immediate, certain result.
    # Otherwise the first outcome is success, with the same action costs on failure.
    first=row["outcomes"][0]
    if len(row["outcomes"])==1:
        p=1.
    require(type(p) in (float,int) and 0<=p<=1,"missing probability")
    return p,first["gain"],first["cost"]


def screen(original,alternative,p):
    pa,ga,ca=features(original,original["forecast"])
    pb,gb,cb=features(alternative,p)
    pp,_,_=features(alternative,alternative["forecast"])
    ref=pa*ga-ca
    return dict(program_p=pa,program_gain=ga,program_cost=ca,proposed_p=pb,
                proposed_gain=gb,proposed_cost=cb,program_p_for_proposed=pp,
                margin=pb*gb-cb-ref,program_only_margin=pp*gb-cb-ref)


def decisions(tag,packet,key):
    yield "draft",packet["data"]["draft"]["move"],(packet["data"]["draft"]["prediction"] or {}).get("probability")
    for method in ("hint","computed","ordinary"):
        if tag=="scope" and method=="ordinary":
            continue
        result=load(previous.ROOT/"choices"/tag/method/(key+".json"))
        require(result["key"]==key and result["arm"]==method and result["tag"]==tag,"unpaired review")
        source=load(previous.ROOT/"packets"/tag/(key+".json"))
        require(source["data"]==packet["data"] and result["input_sha"]==sha(dump(source)),
                "old judgment has different visible information")
        yield method,result["move"],result["p"]
    for suffix in ("","_repeat"):
        for arm in ARMS:
            result=load(ROOT/"choices"/(tag+suffix)/arm/(key+".json"))
            require(result["input_sha"]==sha(dump(packet)) and result["key"]==key
                    and result["arm"]==arm and result["tag"]==tag+suffix,"unpaired choice")
            yield arm+suffix,result["move"],result["p"]


def assess(tag,policy,cache):
    data=packets(tag)
    def read(path):
        return {x["key"]:x for x in native.rows(path)}
    old=read(PRIOR/(tag+"_games.csv"))
    new={s:read(HERE/(tag+s+"_games.csv")) for s in ("","_repeat")}
    for key,r in old.items():
        for table in new.values():
            require(all(r[x]==table[key][x] for x in ("key","opening","seat","program","program_move","draft_move","eligible")),
                    "condition mismatch")
        if key not in data:
            require(r["eligible"]=="False" and float(r["program"])==-1,"missing action opportunity")
            continue
        packet=data[key]
        obs=dict(state=packet["data"]["view"],history=packet["data"]["history"])
        original=packet["evidence"]["actions"][0]
        require(dump(original["move"])==r["program_move"],"program changed")
        for arm,move,p in decisions(tag,packet,key):
            name=arm.removesuffix("_repeat")
            source=new["_repeat" if arm.endswith("_repeat") else ""][key] if name in ARMS else r
            require(source[name+"_move"]==dump(move),"scored action differs")
            if move==original["move"]:
                require(source[name]==source["program"],"same action, different score")
                continue
            identity=(sha(dump(obs)),dump(move))
            if identity not in cache:
                cache[identity]=ac.compare(policy,obs["state"],obs,[move],mode="expected_value")["actions"][0]
            candidate=cache[identity]
            result=screen(original,candidate,p)
            # Join saved native results by exact action, after setting both margins.
            yield dict(sample=tag,method=arm,key=key,opening=r["opening"],seat=r["seat"],move=dump(move),**result,
                       actual_delta=float(source[name])-float(r["program"]))


def report(tag,rows):
    base=native.rows(PRIOR/(tag+"_games.csv"))
    for method in dict.fromkeys(x["method"] for x in rows):
        actions={x["key"]:x for x in rows if x["method"]==method}
        for label,ok in [("original",lambda x:True),("own_forecasts",lambda x:x["margin"]>=-1e-8),
                         ("own_strict",lambda x:x["margin"]>1e-8),
                         ("program_forecasts",lambda x:x["program_only_margin"]>=-1e-8)]:
            selected={k:r["actual_delta"] for k,r in actions.items() if ok(r)}
            points=[(x["opening"],selected.get(x["key"],0)) for x in base]
            stats=clustered(points)
            lo,hi=stats["bootstrap95"]
            yield dict(sample=tag,method=method,rule=label,conditions=len(base),changes=len(selected),
                       wins=sum(d>0 for d in selected.values()),losses=sum(d<0 for d in selected.values()),
                       gain=sum(max(d,0) for d in selected.values()),loss=sum(max(-d,0) for d in selected.values()),
                       mean=fmean(float(x["program"])+selected.get(x["key"],0) for x in base),
                       delta_vs_program=stats["mean"],low=lo,high=hi,
                       min_omit=min(stats["leave_one_out"].values()),max_omit=max(stats["leave_one_out"].values()))


def paired(tag,rows):
    base=native.rows(PRIOR/(tag+"_games.csv"))
    for method in ("draft",*ARMS):
        groups=[method,method+"_repeat"] if method in ARMS else [method]
        records={(r["key"],r["method"]):r for r in rows if r["method"] in groups}
        data=[]
        for item in base:
            trials=[records.get((item["key"],m)) for m in groups]
            before=fmean(r["actual_delta"] if r else 0 for r in trials)
            after=fmean(r["actual_delta"] if r and r["margin"]>1e-8 else 0 for r in trials)
            data.append((item["opening"],float(item["program"]),before,after))
        for ref in ("original","program"):
            stats=clustered([(o,y-(x if ref=="original" else 0)) for o,_,x,y in data])
            yield dict(sample=tag,method=method,vs=ref,draws=len(groups),conditions=len(base),
                       boards=stats["openings"],program=fmean(b for _,b,_,_ in data),
                       original=fmean(b+x for _,b,x,_ in data),screened=fmean(b+y for _,b,_,y in data),
                       board_delta=stats["mean"],low=stats["bootstrap95"][0],high=stats["bootstrap95"][1],
                       min_omit=min(stats["leave_one_out"].values()),max_omit=max(stats["leave_one_out"].values()))


if __name__=="__main__":
    rows,results,effects,cache=[],[],[],{}
    files=native.read(ROOT/f"workspace{load(ROOT/'ready.json')['attempt']}")
    with Policy("ct",files) as program:
        program.selftest()
        for tag in ("primary","scope"):
            sample=list(assess(tag,program,cache))
            rows.extend(sample)
            results.extend(report(tag,sample))
            effects.extend(paired(tag,sample))
    print("verified",len(rows),"overrides",len(cache),"distinct alternatives")
    export("stress_choices",rows)
    export("stress_summary",results)
    export("stress_paired",effects)
