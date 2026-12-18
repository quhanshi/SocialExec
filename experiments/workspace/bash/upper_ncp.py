"""Auxiliary bounded public planner. Plans are fixed before playing any branch."""
from argparse import ArgumentParser
from datetime import datetime, timedelta
import json
from pathlib import Path
from random import Random
import sys

if __name__=="__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import upper_play as base
from upper_play import run, fb, fingerprint, check, TOKENS
import reference_ncp as ref

DIRECTORY = base.directory("nc")
FINISH = dict(action="finish",args={})


def design():
    items, contexts, refs = [],{},{}
    for t in run.design()[0]:
        if run.benchmark(t)!="nc" or t.arm!="A":
            continue
        adapter = run.nc.NCPExploreToMAdapter()
        state = adapter.initialize(t.task,seed=t.repeat)
        initial = adapter.messages(state,"controller")[1]["content"]
        plan = ref.plan(initial)
        check(plan is not None,"Plan search exhausted")
        refs[t.record_key] = dict(prompt=fingerprint(initial),plan=plan)
        items.append(fb.Check(t.record_key,t.task.goal_id))
        contexts[t.record_key] = (t,plan)
    check(len(items)==34,"Sampling frame")
    Random(181253).shuffle(items)
    paths = [Path(__file__),Path(base.__file__),Path(ref.__file__)]
    spec = dict(experiment_id="upper_bound/ncp",model=run.MODEL,effort="low",
                branches=["method","result"],tasks=[i.record_key for i in items],contexts=refs,
                cap=run.POLICY.max_tokens_per_call,primary="result minus method, all goals at end",
                code_and_data={**run.sources(),**{p.name:run.hb.sha256_file(p) for p in paths}})
    return items,contexts,spec


def episode(t, plan, arm, chat=None):
    adapter = run.nc.NCPExploreToMAdapter()
    state = adapter.initialize(t.task,seed=t.repeat)
    calls = []
    while not adapter.is_terminal(state):
        system,*history = adapter.messages(state,"controller")
        step = len(calls)
        if arm=="direct":
            text = json.dumps(plan[step] if step<len(plan) else FINISH)
        else:
            extra = ref.METHOD
            if arm=="result":
                extra += ("\nCandidate plan from the INITIAL state, ending with finish. "
                          "Check receipts and adapt if needed; do not restart: "
                          +json.dumps(plan+[FINISH],ensure_ascii=False,separators=(",",":")))
            system["content"] += "\n\n"+extra
            res = chat(run.MODEL,system["content"],history,tools=None,reasoning_effort="low",
                       max_tokens=run.POLICY.max_tokens_per_call)
            text = res["text"]
        calls.append(dict(arm=arm,step=step,prompt=fingerprint([system,history]),answer=text,
                          usage=res["usage"] if arm!="direct" else {}))
        try:
            action = adapter.parse_action(state,text)
        except ValueError as exc:
            adapter.record_parse_error(state,text,str(exc))
        else:
            adapter.execute_action(state,action)
    score = adapter.score(state)
    return dict(correct=int(score["pass"]),native=score["native_calls_used"],
                parse=score["parse_error_turns"],failed=score["native_failed_calls"]), calls


def play(t,plan,chat):
    scores,calls = {},[]
    for arm in Random(t.record_key).sample(["method","result"],2):
        scores[arm],turns = episode(t,plan,arm,chat)
        calls.extend(turns)
    scores["direct"] = episode(t,plan,"direct")[0]
    r = dict(record_key=t.record_key,case=t.task.goal_id,seed=0,scores=scores,model_calls=len(calls),
             **{k:sum(c["usage"][k] for c in calls) for k in TOKENS})
    return r,dict(record_key=t.record_key,calls=calls,plan=plan)


def main():
    p = ArgumentParser()
    p.add_argument("action",choices=["preview","run"])
    p.add_argument("--workers",type=int,default=8)
    args = p.parse_args()
    items,contexts,spec = design()
    print(len(items),"goals",sum(len(plan) for t,plan in contexts.values()),"planned actions",flush=True)
    if args.action=="preview":
        print("Precomputed plan succeeds on",sum(episode(t,p,"direct")[0]["correct"] for t,p in contexts.values()))
        return
    def worker(item,chat,semaphore):
        return play(*contexts[item.record_key],chat)
    res = run.execute(items,spec,DIRECTORY,worker,datetime.now().astimezone()+timedelta(minutes=70),args.workers)
    if res["pending"]:
        raise SystemExit(1)


if __name__=="__main__":
    main()
