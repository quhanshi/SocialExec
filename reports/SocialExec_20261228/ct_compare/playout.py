"""Replay the submitted move in the native environment, then use the same frozen policy to termination."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from socialrsi.experiments.socialexec_main import batch, episode, native
from socialrsi.experiments.socialexec_main.policy import Policy
from reports.SocialExec_20261227.main.branches import Prefix
from .study import ROOT, BASE, require, sha, load, save, dump
from .inputs import panel, old, cohort


def route(key,move):
    return ROOT/"branches"/key/(sha(dump(move))+".json")


def choices(tag,arms):
    if tag=="live":
        from .uptake import selected
        pool = selected()
    else:
        pool = cohort(tag)
    records = {}
    for key,p in pool.items():
        row = dict(program=p["data"]["program"]["move"],draft=p["data"]["draft"]["move"])
        for arm in arms:
            result = load(ROOT/"choices"/tag/arm/(key+".json"))
            require(result["input_sha"]==sha(dump(p)) and result["key"]==key and
                    result["arm"]==arm and result["tag"]==tag,"record mismatch")
            row[arm] = result["move"]
        records[key] = row
    return records


def native_branch(key,case,record,move,policy,verify,*,path=None):
    if path is None:
        path = route(key,move)
    if not path.exists():
        require(not verify,"missing branch "+key)
        trace = episode.run(case,agent=Prefix(record,policy,1,move))
        save(path,dict(initial=record["initial"],trace=trace))
    data = load(path)
    trace = data["trace"]
    first = trace["turns"][0]
    require(first["visible_sha"]==record["turns"][0]["visible_sha"] and first["move"]==move
            and trace["pair"]==record["pair"] and data["initial"]==record["initial"],"unmatched action")
    episode.run(case,trace=trace)
    return trace


def evaluate(key,case,moves,policy,verify):
    record = old("program",key)
    packet = load(ROOT/"packets/primary"/(key+".json"))
    view = packet["data"]["view"]
    require(record["initial"]==sha(dump(batch.selected("ct"))),"wrong continuation")
    traces = {}
    for move in moves:
        if not verify:
            require(policy.check(view,move) is None,"unresolved pre-submission conflict")
        trace = native_branch(key,case,record,move,policy,verify)
        if move==record["turns"][0]["move"]:
            require(trace["score"]==record["score"] and
                    [(s["move"],s["feedback"]) for s in trace["turns"]]==
                    [(s["move"],s["feedback"]) for s in record["turns"]],"frozen policy changed")
        traces[dump(move)] = trace["score"]
    return traces


def main():
    p = argparse.ArgumentParser()
    p.add_argument("task",choices=("run","verify"))
    p.add_argument("--tag",default="primary",choices=("primary","scope","live"))
    p.add_argument("--arms",nargs="*",default=[])
    p.add_argument("--workers",type=int,default=4)
    args = p.parse_args()
    cases = panel()
    choices_by_key = choices(args.tag,args.arms)
    check = args.task=="verify"
    def worker(keys):
        results = {}
        with Policy("ct",batch.selected("ct")) as policy:
            for k in keys:
                group = choices_by_key[k]
                unique = {dump(move):move for move in group.values()}
                traces = evaluate(k,cases[k][0],list(unique.values()),policy,check)
                results[k] = {name:traces[dump(move)] for name,move in group.items()}
        return results
    keys = sorted(choices_by_key)
    with ThreadPoolExecutor(args.workers) as pool:
        parts = pool.map(worker,[keys[i::args.workers] for i in range(args.workers)])
        results = {k:v for part in parts for k,v in part.items()}
    historical = {(r["arm"],r["key"]):r for r in native.rows(BASE/"changes.csv")
                  if r["benchmark"]=="ct" and r["turn"]=="1"}
    for k,row in results.items():
        key = ("scope" if args.tag=="scope" else cases[k][1],k)
        delta = float(historical[key]["delta"]) if key in historical else 0.
        require(row["draft"]-row["program"]==delta,"historical branch changed")
    print("conditions",len(results),"unique actions",sum(len({dump(m) for m in choices_by_key[k].values()})
          for k in keys),"raw sums",{a:sum(r[a] for r in results.values()) for a in next(iter(results.values()))})


if __name__=="__main__":
    main()
