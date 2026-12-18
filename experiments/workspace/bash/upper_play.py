"""Fixed draft experiments with deterministic, seat-local reference computations."""
from argparse import ArgumentParser
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import avalon_follow
import reference_avalon
import social_feedback as fb
from social_feedback import run, repeat
from measure_social import check, read, TOKENS

REVIEW = ("Review your unsubmitted draft. Keep or change it based on the available evidence. "
          "Respond only in the original task format.")
BRANCHES = ("plain", "method", "result")
HERE = Path(__file__).resolve().parent


def fingerprint(obj):
    return sha256(json.dumps(obj,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def directory(bench):
    return run.RUNS/f"upper_{bench}_1218_v1"


def original(bench):
    for i in range(5 if bench=="av" else 4):
        if i==4:
            tasks, _ = avalon_follow.design()
            folder = avalon_follow.DIRECTORY
        elif i:
            tasks, _, _ = repeat.design(i)
            folder = repeat.directory(i)
        else:
            tasks, _, _ = run.design()
            folder = run.RUNS/"social_1214_v1"
        records = {r["record_key"]:r for r in read(folder/"episodes.jsonl") if not r.get("error")}
        for task in tasks:
            if task.arm == "A" and run.benchmark(task)==bench:
                yield task, folder/records[task.record_key]["trace"]


def build(bench):
    items, contexts, refs = [], {}, {}
    for task, path in original(bench):
        key = task.record_key
        trace = json.loads(path.read_bytes())
        check(trace["record_key"]==key and key not in refs, "Trace mismatch")
        sample = fb.reconstruct(task, trace)
        refs[key] = dict(source=run.hb.sha256_file(path),eligible=sample is not None)
        if sample is None:
            continue
        prompt, data, grade = sample
        if bench == "av":
            case, seed = task.opening.opening_id, task.repeat
            v = data["parameters"]
            table = reference_avalon.analyze(v["evaluated_seat_id"], v["public_log"])
            method = reference_avalon.METHOD
            result = reference_avalon.feedback(table)
        else:
            import reference_hidden
            case, seed = str(task.question.id), task.seed
            table = reference_hidden.analyze(data["parameters"]["facts"], data["events"],task.focus)
            method, result = reference_hidden.METHOD, reference_hidden.feedback(table)
        texts = {"plain":"", "method":method, "result":method+"\n"+result}
        queries = {}
        for label,extra in texts.items():
            history = [dict(m) for m in prompt["messages"]]
            history[-1]["content"] += ("\n\n"+REVIEW+"\nDraft: "+json.dumps(prompt["draft"],ensure_ascii=False)
                                      + ("\n"+extra if extra else ""))
            queries[label] = dict(system=prompt["system"],messages=history)
        refs[key].update(prompt=fingerprint(prompt),queries=fingerprint(queries),table=fingerprint(table))
        contexts[key] = dict(queries=queries,grade=grade,case=case,seed=seed,table=table,
                             draft=grade(json.dumps(prompt["draft"])))
        items.append(fb.Check(key,case))
    check(len(refs)==(960 if bench=="av" else 212),"Opening count")
    check(len(items)==(543 if bench=="av" else 212),"Eligible count")
    Random(181251).shuffle(items)
    return items, contexts, refs


def plan(bench, items, refs):
    paths = [Path(__file__), Path(fb.__file__),Path(avalon_follow.__file__),
             HERE/("reference_avalon.py" if bench=="av" else "reference_hidden.py")]
    return dict(experiment_id="upper_bound/"+bench,model=run.MODEL,effort="low",branches=BRANCHES,
                review=REVIEW,cap=run.POLICY.max_tokens_per_call,contexts=refs,
                tasks=[t.record_key for t in items],code_and_data={**run.sources(),**repeat.fingerprint(),
                    **{p.name:run.hb.sha256_file(p) for p in paths}},
                primary="result minus method; equal weight by original opening or question",
                secondary="result minus plain; invalid=0, fixed draft, one decision per branch")


def order(key):
    return Random("upper_1218_"+key).sample(BRANCHES,len(BRANCHES))


def play(task, chat, ctx):
    key = task.record_key
    scores, answers, costs = {}, {}, {}
    for label in order(key):
        q = ctx["queries"][label]
        response = chat(run.MODEL,q["system"],q["messages"],tools=None,reasoning_effort="low",
                        max_tokens=run.POLICY.max_tokens_per_call)
        answers[label] = response["text"]
        scores[label] = ctx["grade"](answers[label])
        costs[label] = response["usage"]
    r = dict(record_key=key,case=ctx["case"],seed=ctx["seed"],draft=ctx["draft"],scores=scores,
             usage=costs,model_calls=len(scores),**{k:sum(c[k] for c in costs.values()) for k in TOKENS})
    return r, dict(record_key=key,queries=fingerprint(ctx["queries"]),order=order(key),answers=answers,
                   table=ctx["table"],costs=costs)


def main():
    parser = ArgumentParser()
    parser.add_argument("bench",choices=["av","hb"])
    parser.add_argument("action",choices=["preview","run"])
    parser.add_argument("--workers",type=int,default=24)
    parser.add_argument("--minutes",type=int,default=90)
    args = parser.parse_args()
    items, contexts, refs = build(args.bench)
    print(args.bench,len(refs),"sources",len(items),"matched",len(items)*3,"requests",flush=True)
    if args.action == "preview":
        return
    def worker(task,chat,semaphore):
        return play(task,chat,contexts[task.record_key])
    res = run.execute(items,plan(args.bench,items,refs),directory(args.bench),worker,
                      datetime.now().astimezone()+timedelta(minutes=args.minutes),args.workers)
    if res["pending"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
