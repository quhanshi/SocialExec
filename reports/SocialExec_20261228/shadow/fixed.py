"""Paired, prefix-only RHS check. The passive candidate never supplies an action."""
import argparse
import json
from contextlib import nullcontext

from socialrsi.experiments.socialexec_main import author, batch, native
from socialrsi.experiments.socialexec_main.runtime.sessions import CAUSE
from socialrsi.experiments.socialexec_main.runtime.versions import paired
from socialrsi.experiments.socialexec_study import rhs
from socialrsi.workspace.policy_file import decode
from reports.SocialExec_20261227.main import judgment, fresh
from . import runner
from .inputs import ROOT, dump, sha, require, load

OPTION = (' If uncertain you may run a second, independently written program in shadow mode. '
          'It forecasts only, with no control over actions. Optionally include "shadow":true '
          'to start it from now on or "shadow":false to stop it. Omission keeps its current state. '
          'At the next review you will see its forecast and how both programs predicted the same '
          'new events. Decide for yourself which evidence to trust. Report your own p1 as usual.')


def memos():
    a = load(judgment.ROOT/"predictions.json")
    b = load(ROOT/"alternative.json")
    require(a["initial"]==sha(dump(batch.selected("rhs"))) and
            b["initial"]==sha(dump(fresh.fresh("rhs")[1])) and a["initial"]!=b["initial"] and
            b["memo"].keys()==a["memo"].keys(),"program inputs changed")
    return a["memo"], b["memo"]


def visible(prompt,arm,start,memo):
    msg = judgment.messages(prompt,memo[0])
    facts = json.loads(msg[1]["content"])
    rule = msg[0]["content"]+CAUSE
    if arm=="shadow":
        rule += OPTION
        facts["shadow_active"] = start is not None
        if start is not None:
            require(0<=start<facts["k"],"need new observations")
            other = judgment.signals(prompt.facts,memo[1])
            live = facts["program_p1"]
            rows = [(live[j],other[j],facts["public"][j][1]) for j in range(start,facts["k"])]
            facts["shadow_comparison"] = dict(**paired(rows),first_forecast_round=start+1,
                                                other_next_p1=other[-1])
    return author.messages(rule,facts)


def one(pair,arm,key,cache,ask):
    calls,states = [],{}
    def issue(step,prompt,valid,*,turn):
        phase = step.split("/")[0]
        # The two continuations inherit the same state. Never inherit the other branch.
        start = states.get(phase,states.get("common"))
        msg = visible(prompt,arm,start,cache)
        for i in range(2):
            label = f"{arm}/{key}/{step}/r{i}"
            raw = ask(label,turn,msg)
            calls.append(dict(label=label,turn=turn,prompt=sha(dump(msg)),reply=sha(raw)))
            try:
                obj = decode(raw)
                if valid(obj):
                    result = {k:obj[k] for k in ("p1","basis","changed")}
                    if arm=="shadow":
                        request = obj.get("shadow")
                        if request is False:
                            next_start = None
                        elif request is True and start is None:
                            next_start = turn
                        else:
                            next_start = start
                        states[phase] = next_start
                        result.update(start=start,enabled=next_start is not None,
                                      requested=request if type(request) is bool else None)
                    return result
            except (ValueError,TypeError,RecursionError):
                pass
            msg = author.messages(msg[0]["content"],dict(json.loads(msg[1]["content"]),
                issue="Provide a probability p1, boolean changed and brief text basis in one JSON object."))
    rows = rhs.run(pair,"PredictionCheck",issue)
    require(len({r["step"] for r in rows})==rhs.request_count(pair[0]) and
            len({c["label"] for c in calls})==len(calls),"question duplication")
    for r in rows:
        r["arm"] = arm
    return dict(data=rows,calls=calls)


def smoke(label,turn,msg):
    facts = json.loads(msg[1]["content"])
    require(all(k not in facts for k in ("branch","switch","pair","noise","other","q","matching_round"))
            and turn==len(facts["public"]) and len(facts["program_p1"])==turn+1,"future input")
    if facts.get("shadow_active"):
        d = facts["shadow_comparison"]
        require(d["eligible"]==turn-d["first_forecast_round"]+1,"shadow window")
    return dump(dict(rhs.scripted(facts),shadow=turn<20 or turn>=26))


def order(pairs):
    # Each four-history batch contains both roles at both noise levels.
    buckets = {}
    for key,pair in pairs.items():
        buckets.setdefault((pair[0]["noise"],pair[0]["role"]),[]).append(key)
    require(len(buckets)==4 and all(len(v)==8 for v in buckets.values()),"unbalanced inputs")
    return [v[i] for i in range(8) for v in buckets.values()]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("task",choices=("smoke","play","verify"))
    p.add_argument("--arm",choices=("shadow","contrast"),default="shadow")
    p.add_argument("--workers",type=int,default=16)
    p.add_argument("--limit",type=int,choices=range(4,33,4),default=32)
    args = p.parse_args()
    require(args.limit==32 or args.arm=="contrast","main arm requires 32 histories")
    pairs,_ = judgment.dataset()
    cache = memos()
    jobs = order(pairs)[:args.limit]
    with (nullcontext(smoke) if args.task=="smoke" else runner.client(args.task=="play")) as ask:
        def work(key):
            path = ROOT/args.arm/(key+".json")
            if args.task=="play" and path.exists():
                return
            data = one(pairs[key],args.arm,key,cache,ask)
            if args.task=="verify":
                require(data==load(path),"fixed replay mismatch "+key)
            elif args.task=="play":
                native.save(path,data)
        runner.run(jobs,work,args.workers)


if __name__=="__main__":
    main()
