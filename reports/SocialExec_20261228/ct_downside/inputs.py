"""Freeze pre-decision evidence in an isolated guest. No outcomes are used here."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from socialrsi.experiments.socialexec_main import downside
from ..ct_expected_value import study as prior
from ..ct_expected_value.study import Policy, ac, native, load, save, require, sha, dump

ROOT=Path("runs/socialexec_ct_downside_20261228")
HERE=Path(__file__).resolve().parent
TAGS=("primary","scope","value_primary","value_scope","value_primary_repeat","value_scope_repeat")
ARMS=("plain","threshold")


def visible(packet):
    data=packet["data"]
    return dict(view=data["view"],history=data["history"],
                program={k:data["program"][k] for k in ("move","p")})


def initial_cases():
    return {k:visible(p) for k,p in prior.packets("primary").items()}


def source(tag,k,packet):
    if tag=="fresh":
        rec=load(ROOT/"initial"/(k+".json"))
        require(rec["input_sha"]==sha(dump(visible(packet))) and rec["key"]==k,"stale new draft")
    elif tag.startswith("value_"):
        base=tag.removeprefix("value_")
        rec=load(prior.ROOT/"choices"/base/"expected_value"/(k+".json"))
        require(rec["input_sha"]==sha(dump(packet)) and rec["key"]==k and rec["tag"]==base
                and rec["arm"]=="expected_value","stale value decision")
    else:
        draft=packet["data"]["draft"]
        return draft["move"],(draft.get("prediction") or {}).get("probability")
    return rec["move"],rec["p"]


def project(report,p):
    """Translate this frozen CT evaluator's immediate outcome into net returns."""
    first=report["outcomes"][0]
    b=report["branches"][0]
    fixed=len(report["outcomes"])==1
    # A native alias for a terminal action takes priority over proposal syntax.
    if len(report["branches"])==1 and b["terminal"] and b["cost"]!=first["cost"]:
        fixed=True
    require(b["terminal"] and b["gain"] is not None and b["cost"] is not None,"unverified net")
    if fixed:
        require(b["p"]==1,"uncertain direct action")
    else:
        require((first["gain"],first["cost"])==(b["gain"],b["cost"]),"payoff drift")
        for x in report["branches"][1:]:
            require(x["gain"]==0 and x["cost"]==b["cost"],"different failure terms")
    # Under the declared immediate-failure scenario there is no new utility
    # after failure, while both actions still incur their public costs.
    return dict(move=report["move"],event=b["condition"],p=1 if fixed else p,
                success_net=b["gain"]-b["cost"],failure_net=None if fixed else -b["cost"])


def make(policy,tag,key,packet):
    data=visible(packet)
    program=data["program"]
    alt,prob=source(tag,key,packet)
    view=data["view"]
    obs=dict(state=view,history=data["history"])
    require(native.decision.legal("ct",view,alt),"illegal prior action")
    require(policy.propose(view,obs)==packet["data"]["program"],"original suggestion changed")
    req=dict(view=view,history=data["history"],program=program,draft=dict(move=alt,p=prob))
    if alt==program["move"]:
        return dict(request=req,status="same",comparison=None)
    out=ac.compare(policy,view,obs,[program["move"],alt],mode="branches")
    a,b=out["actions"]
    require(a["forecast"]==program["p"],"reference probability mismatch")
    req.update(program=project(a,program["p"]),draft=project(b,prob))
    comparison=downside.compare(req["program"],req["draft"])
    status="unknown" if comparison is None else ("pass" if comparison["improves"] else "review")
    native.prompt.public_only(req)
    return dict(request=req,status=status,comparison=comparison)


def prepare(fresh,workers):
    source_sets={k:prior.packets(k) for k in ("primary","scope")}
    tags=("fresh",) if fresh else TAGS
    jobs=[(t,k,p) for t in tags for k,p in source_sets["scope" if "scope" in t else "primary"].items()]
    ready=load(prior.ROOT/"ready.json")
    files=native.read(prior.ROOT/f"workspace{ready['attempt']}")
    require(sha(dump(files))==ready["version"],"evaluator changed")
    def segment(part):
        with Policy("ct",files) as policy:
            policy.selftest()
            return {(t,k):make(policy,t,k,p) for t,k,p in part}
    with ThreadPoolExecutor(workers) as pool:
        result={k:v for batch in pool.map(segment,[jobs[i::workers] for i in range(workers)]) for k,v in batch.items()}
    for t in tags:
        cases={k:p for (tag,k),p in result.items() if tag==t}
        counts={s:sum(p["status"]==s for p in cases.values()) for s in ("same","pass","review","unknown")}
        print(t,len(cases),counts,flush=True)
        if not fresh:
            require(counts["review"]==(7,8,8,6,7,2)[TAGS.index(t)],"archived trigger mismatch")
        save(ROOT/"inputs"/(t+".json"),cases)
        save(ROOT/"inputs"/(t+".sha"),sha(dump(cases)))


def read(tag):
    data=load(ROOT/"inputs"/(tag+".json"))
    require(sha(dump(data))==(ROOT/"inputs"/(tag+".sha")).read_text(),"input changed")
    require(len(data)==(16 if "scope" in tag else 67),"coverage changed")
    return data


if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument("--fresh",action="store_true")
    p.add_argument("--workers",type=int,default=4,choices=range(1,7))
    args=p.parse_args()
    prepare(args.fresh,args.workers)
