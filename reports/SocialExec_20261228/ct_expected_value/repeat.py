"""Match each second draw to its first, keeping the same number of opening clusters."""
from statistics import fmean
from socialrsi.experiments.socialexec_study.statistics import clustered
from .study import ARMS, native, require
from .offline import HERE, export


def match(tag):
    def read(suffix):
        return {r["key"]:r for r in native.rows(HERE/(tag+suffix+"_games.csv"))}
    a,b=read(""),read("_repeat")
    require(a.keys()==b.keys() and len(a)==(68 if tag=="primary" else 16),"repeat coverage")
    for k in sorted(a):
        x,y=a[k],b[k]
        fixed=("opening","seat","eligible","program","draft","computed","program_move","draft_move","origin")
        require(all(x[name]==y[name] for name in fixed),"mismatched paired records")
        r=dict(sample=tag,key=k,opening=x["opening"],seat=x["seat"],eligible=x["eligible"],
               disagreed=x["disagreed"],program=float(x["program"]))
        for arm in ARMS:
            r[arm+"_first"]=float(x[arm])
            r[arm+"_repeat"]=float(y[arm])
            r[arm+"_same_move"]=x[arm+"_move"]==y[arm+"_move"] if x["eligible"]=="True" else None
            r[arm+"_average"]=fmean((float(x[arm]),float(y[arm])))
            if r[arm+"_same_move"]:
                require(x[arm]==y[arm],"identical first action gave a different return")
        for suffix in ("first","repeat","average"):
            r["delta_"+suffix]=r["expected_value_"+suffix]-r["branches_"+suffix]
        yield r


def estimates(tag,rows):
    for draw in ("first","repeat","average"):
        for ref in ("branches","program"):
            def get(r,arm):
                return r[arm] if arm=="program" else r[arm+"_"+draw]
            a=[get(r,"expected_value") for r in rows]
            b=[get(r,ref) for r in rows]
            diffs=[x-y for x,y in zip(a,b,strict=True)]
            s=clustered([(r["opening"],d) for r,d in zip(rows,diffs,strict=True)])
            lo,hi=s["bootstrap95"]
            yield dict(sample=tag,draw=draw,ref=ref,conditions=len(rows),boards=s["openings"],
                       expected_value_mean=fmean(a),ref_mean=fmean(b),condition_delta=fmean(diffs),
                       board_delta=s["mean"],low=lo,high=hi,wins=sum(x>0 for x in diffs),
                       ties=diffs.count(0),losses=sum(x<0 for x in diffs))


def unique_unlisted():
    # Repeated selection of the same move on the same seat is a single native outcome.
    seen={}
    for suffix in ("","_repeat"):
        for row in native.rows(HERE/("unlisted"+suffix+".csv")):
            key=row["key"],row["action"]
            item={k:row[k] for k in ("key","action","estimated_delta","actual_delta","below_program","above_program")}
            if key in seen:
                require(all(seen[key][k]==v for k,v in item.items()),"inconsistent valuation or outcome")
            else:
                seen[key]=dict(**item,occurrences=0)
            seen[key]["occurrences"]+=1
    return list(seen.values())


if __name__=="__main__":
    records=[]
    stats=[]
    for sample in ("primary","scope"):
        cases=list(match(sample))
        records.extend(cases)
        stats.extend(estimates(sample,cases))
        print(sample,"eligible",sum(r["eligible"]=="True" for r in cases),"same action",
              {a:sum(r[a+"_same_move"] is True for r in cases) for a in ARMS})
        for r in stats[-6:]:
            print(sample,r["draw"],r["ref"],*[round(r[k],3) for k in ("board_delta","low","high")])
    export("repeat_pairs",records)
    export("repeat_effects",stats)
    export("unlisted_unique",unique_unlisted())
