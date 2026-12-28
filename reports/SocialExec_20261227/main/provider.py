"""Repeat unchanged CT decisions on the same provider as their text controls."""
import argparse
import json

from socialrsi.experiments.socialexec_main import batch, budget
from .analyze import compare, observations, providers
from .audit import export, require

STOPPED = {"C015","C016","C017","C018","C022","C024","C028","C032"}


def cases():
    # Conditions and request provenance only. Never read baseline scores when scheduling.
    sources = providers(budget.ROOT)
    rows = {k:v for k,v in batch.conditions().items() if v["benchmark"] == "ct"}
    keys = {k for k in rows if sources.get(("text",k))=="second"}
    boards = {rows[k]["opening_sha256"] for k in keys}
    selected = {k:v for k,v in rows.items() if v["opening_sha256"] in boards}
    require(len(rows)==68 and len(keys)==43 and len(boards)==22 and len(selected)==44,
            "provider panel changed")
    idle = {k for k in rows if ("text",k) not in sources}
    require(len(idle)==1 and idle<=set(selected) and all(("full",k) not in sources for k in idle)
            and all(sources.get(("text",k))==("second" if k in selected else "galaxy")
                    for k in rows if k not in idle), "unexpected text routing")
    return selected


def verify_paused(workers):
    """Verify the eight finished runs and the one receipt before the budget stop."""
    available = cases()
    subset = {k:v for k,v in available.items() if k in STOPPED}
    require(set(subset)==STOPPED,"incorrect paused subset")
    print(batch.schedule("recheck",subset,None,workers,verify=True))
    class EndOfPrefix(Exception):
        pass
    seen = []
    with budget.requests() as (offline,_,_):
        def replay(key,t,msg):
            if seen:
                raise EndOfPrefix
            seen.append((key,t))
            return offline(key,t,msg)
        try:
            batch.episode("recheck","C019",available["C019"],replay)
        except EndOfPrefix:
            require(seen==[("recheck/C019/r0",1)],"different prefix")
        else:
            raise RuntimeError("expected unfinished prefix")


def results():
    def first_prompt(arm, key):
        path = budget.ROOT/"episodes"/arm/(key+".json")
        turns = json.loads(path.read_bytes())["record"]["turns"]
        return turns[0]["attempts"][0]["prompt"] if turns else None

    selected = cases()
    data,_ = observations(("full","text","program","recheck"))
    ct = [r for r in data if r["benchmark"]=="ct"]
    for r in ct:
        member = r["key"] in selected
        arm = "recheck" if member else "full"
        require((r["recheck"] is not None)==member and r[arm+"_initial"]==r["program_initial"]
                and r[arm+"_route"]==r["text_route"],"unpaired CT comparison")
        if member:
            require(r[arm+"_route"] in ("second","none"),"wrong repeat provider")
            require(first_prompt(arm,r["key"])==first_prompt("full",r["key"]),"different opening prompt")
        r["matched"] = r[arm]
        r["matched_route"] = r[arm+"_route"]
        r["matched_initial"] = r[arm+"_initial"]
    subset = [r for r in ct if r["key"] in selected]
    effects = [compare(subset,"recheck",ref) for ref in ("text","full","program")]
    effects.extend(compare(ct,"matched",ref) for ref in ("text","program"))
    export("provider.csv",[{k:r[k] for k in ("key","opening_sha256","text_route","text","program","full",
                                             "recheck","recheck_status","matched_route","matched")} for r in ct])
    export("provider_effects.csv",effects)
    for r in effects:
        print(r["arm"],r["ref"],r["paired"],r["delta"],r["low95"],r["high95"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task",choices=("play","verify","verify-paused"))
    parser.add_argument("--workers",type=int,default=3,choices=range(1,17))
    args = parser.parse_args()
    if args.task=="play":
        print(batch.schedule("recheck",cases(),"pair",args.workers))
    elif args.task == "verify-paused":
        verify_paused(args.workers)
    else:
        print(batch.schedule("recheck",cases(),None,args.workers,verify=True))
        results()
