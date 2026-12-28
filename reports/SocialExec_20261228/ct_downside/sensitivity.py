"""Post hoc sensitivity to who supplies the alternative's forecast. Offline only."""
import json
from .inputs import HERE, Policy, ac, native, prior, read, dump, sha, load, require, project, downside
from .score import export, previous_branch


def estimates():
    ready=load(prior.ROOT/"ready.json")
    files=native.read(prior.ROOT/f"workspace{ready['attempt']}")
    require(sha(dump(files))==ready["version"],"evaluator changed")
    items={}
    with Policy("ct",files) as policy:
        policy.selftest()
        for key,packet in read("fresh").items():
            if packet["status"] not in ("pass","review"):
                continue
            req=packet["request"]
            obs=dict(state=req["view"],history=req["history"])
            a,b=req["program"],req["draft"]
            output=ac.compare(policy,req["view"],obs,[a["move"],b["move"]],mode="branches")
            base,alt=output["actions"]
            require(project(base,base["forecast"])==a and project(alt,b["p"])==b,"candidate drift")
            alt_by_program=project(alt,alt["forecast"])
            other=downside.compare(a,alt_by_program)
            require(other is not None,"no common forecast")
            items[key]=dict(key=key,program_p=a["p"],draft_p=b["p"],program_p_for_draft=alt_by_program["p"],
                            margin=packet["comparison"]["delta"],program_only_margin=other["delta"],
                            keep=packet["status"]=="pass",program_only_keep=other["improves"])
    return items


def audit():
    data=estimates()
    # Join scores only after decisions have been frozen outside the guest.
    games=native.rows(HERE/"fresh_offline_games.csv")
    archive={(r["key"],r["draft_move"]) for r in native.rows(HERE/"archive_games.csv")}
    require(set(data)=={r["key"] for r in games if r["status"] in ("pass","review")},"missing draft")
    for r in games:
        if r["key"] not in data:
            continue
        record=data[r["key"]]
        require(record["keep"]==(r["status"]=="pass") and record["margin"]==float(r["margin"]),"wrong choice")
        branch=previous_branch(r["key"],json.loads(r["draft_move"]))
        no_trace=not (branch.is_file() or (prior.ROOT/"branches"/r["key"]/branch.name).is_file())
        record.update(new_action=(r["key"],r["draft_move"]) not in archive,
                      no_earlier_trace=no_trace,
                      delta_if_kept=float(r["draft"])-float(r["program"]))
    export("fresh_sensitivity",list(data.values()))
    for arm in ("keep","program_only_keep"):
        diffs=[r["delta_if_kept"] for r in data.values() if r[arm]]
        print(arm,len(diffs),"gain",sum(max(0,z) for z in diffs),"loss",-sum(min(0,z) for z in diffs),
              "mean",(sum(float(r["program"]) for r in games)+sum(diffs))/len(games))


if __name__=="__main__":
    audit()
