"""Pair complete continuations from the first factual conflict in a saved full game."""
import argparse
from collections import Counter
from concurrent.futures import as_completed, ThreadPoolExecutor
import json

from socialrsi.experiments.socialexec_main import author, batch, budget, controller, episode, free, native
from .analyze import compare
from .audit import export, require, sha, dump

ROOT = budget.ROOT/"guard_fork"
MODES = ("check","omit")


def panel():
    cases = batch.choose("all","all")
    source = {}
    for key in cases:
        f = budget.ROOT/"episodes/full"/(key+".json")
        if f.exists():
            saved = json.loads(f.read_bytes())
            r = saved["record"]
            require(r["pair"]==cases[key]["pair_key"] and r["opening"]==cases[key]["opening_sha256"],
                    "pair mismatch")
            source[key] = (cases[key],saved,next((t["turn"] for t in r["turns"] if t["conflict"]),None))
    return source


def branch(key,mode,item,previous,ask):
    case,saved,first = item
    game = case["benchmark"]
    ref = saved["record"]
    fork = ref["turns"][first-1]
    cached = free.offline if saved["route"]=="sybil" else previous
    issued = []
    def call(t,i,msg):
        if t<first or t==first and i<len(fork["attempts"]) and fork["attempts"][i]["kind"]=="decision":
            return cached(f"full/{key}/r{i}",t,msg)
        require(t>first or (t==first and mode=="check"), "model fork too early")
        issued.append([t,i])
        return ask(f"guard/{key}/{mode}/r{i}",t,msg)
    files = batch.selected(game)
    agent = controller.SocialExec(game,files,author.docs(game),call)
    if mode=="omit":
        # The underlying action must still pass the identical environment legality checks.
        agent.guard.check = lambda view,move: None
    record = episode.run(case,files,agent)
    here = record["turns"][first-1]
    require(record["initial"]==ref["initial"] and record["turns"][:first-1]==ref["turns"][:first-1],
            "prefix drift")
    require(all(here[k]==fork[k] for k in ("draft","visible_sha","auto","plan","version","proposal","reasons")),
            "fork state drift")
    require(here["conflict"]==(fork["conflict"] if mode=="check" else None),"wrong conflict intervention")
    if mode=="omit":
        require(all(not t["conflict"] for t in record["turns"]) and here["move"]==fork["draft"],"unexpected review")
    return dict(first=first,record=record,issued=issued,source=sha(dump(ref)))


def play(data,task,route,workers):
    jobs = [(key,mode) for key,(_,_,t) in data.items() if t for mode in MODES]
    if task=="smoke":
        # The offline substitute can follow a ready proposal only when advice remains enabled.
        demo = next(key for key,(_,src,t) in data.items() if t and src["record"]["turns"][t-1]["enabled_next"])
        jobs = [(demo,mode) for mode in MODES]
    client = free.free_requests() if route=="sybil" else budget.requests(route)
    with budget.requests() as (previous,_,_), client as (ask,store,_):
        def one(job):
            key,mode = job
            dest = ROOT/mode/(key+".json")
            if task=="play" and dest.exists():
                return
            source = data[key][1]
            def check_reply(label,t,msg):
                # Smoke replays the full branch and follows the frozen policy after suppression.
                if mode=="omit":
                    data = json.loads(msg[1]["content"])
                    return dump(dict(move=data["program"]["move"],auto=False))
                i = label.rsplit("/",1)[-1]
                return (free.offline if source["route"]=="sybil" else previous)(f"full/{key}/{i}",t,msg)
            saved = json.loads(dest.read_bytes()) if task=="verify" else None
            provider = saved["provider"] if saved else route
            answer = free.offline if task=="verify" and provider=="sybil" else ask
            res = branch(key,mode,data[key],previous,check_reply if task=="smoke" else answer)
            res["provider"] = provider
            if task=="smoke":
                if mode=="check":
                    require(res["record"]==source["record"],"recreated game mismatch")
            elif task=="verify":
                require(saved==res,"guard replay changed")
            else:
                native.save(dest,res)
                store(f"guard/{key}/{mode}","guard/"+data[key][0]["benchmark"],dict(digest=sha(dump(res))))
        with ThreadPoolExecutor(workers) as pool:
            futures = [pool.submit(one,j) for j in jobs]
            try:
                for n,f in enumerate(as_completed(futures),1):
                    f.result()
                    if n%4==0 or n==len(jobs):
                        print(task,n,len(jobs),flush=True)
            except BaseException:
                for f in futures:
                    f.cancel()
                raise


def report(data):
    rows = []
    for key,(case,saved,first) in data.items():
        original = saved["record"]
        r = dict(key=key,opening_sha256=original["opening"],benchmark=case["benchmark"],
                 original_route=saved["route"],first=first,original=original["score"],
                 original_end=original["termination"])
        for mode in MODES:
            if first:
                run = json.loads((ROOT/mode/(key+".json")).read_bytes())
                require(r.setdefault("fork_route",run["provider"])==run["provider"],"unmatched provider")
                require(first==run["first"] and run["source"]==sha(dump(original)), "wrong branch")
                score = run["record"]["score"]
                post = run["record"]["turns"][first-1:]
                r[mode+"_end"] = run["record"]["termination"]
                r[mode+"_turns"] = len(post)
                r[mode+"_first_changed"] = post[0]["draft"]!=post[0]["move"]
                # Report the realized first action using only native public feedback.
                if case["benchmark"]=="hanabi":
                    event = post[0]["feedback"][0]
                    require(event["move"]==post[0]["move"] and event["player"]==case["evaluated_seat"],
                            "first action and native feedback disagree")
                    r[mode+"_first_action"] = event["move"]["action_type"]
                    r[mode+"_first_misfire"] = event["misfire"]
                r[mode+"_calls"] = len(run["issued"])
                r[mode+"_reviews"] = sum(bool(t["conflict"]) for t in post)
                r[mode+"_changes"] = sum(t["draft"]!=t["move"] for t in post)
            else:
                score = original["score"]
                r[mode+"_end"] = original["termination"]
            r[mode] = score
        r["delta"] = r["check"]-r["omit"]
        rows.append(r)
    export("guard_fork.csv",rows)
    groups = []
    for game in native.TASKS:
        panel = [r for r in rows if r["benchmark"]==game]
        exposed = [r for r in panel if r["first"]]
        for label,subset in (("all",panel),("exposed",exposed)):
            if subset:
                stats = compare(subset,"check","omit")
                groups.append(dict(benchmark=game,panel=label,**stats))
                print(game,label,len(subset),stats["delta"],stats["low95"],stats["high95"])
    export("guard_effects.csv",groups)


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task",choices=("smoke","play","verify","score"))
    parser.add_argument("--route",choices=(*budget.ROUTES,"sybil"))
    parser.add_argument("--workers",type=int,choices=range(1,17),default=2)
    args = parser.parse_args()
    require((args.task=="play")==bool(args.route),"only play uses a live route")
    source = panel()
    print("conflict games",Counter(row["benchmark"] for row,_,t in source.values() if t),flush=True)
    require(args.task=="smoke" or len(source)==208,"incomplete source panel")
    if args.task!="score":
        play(source,args.task,args.route,args.workers)
    if args.task in ("verify","score"):
        report(source)
