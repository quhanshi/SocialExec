"""Fresh two-round request ablation, seeds 4-7. All peer responses are generated."""
from argparse import ArgumentParser
from dataclasses import replace
from datetime import datetime,timedelta
import json
from pathlib import Path
from random import Random
import sys

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[3]/"src"))
import confirm_long
import upper_exchange as ex
from upper_exchange import ref, base, fb, run, check, fingerprint, TOKENS

DIRECTORY = base.directory("list")
BRIEF = ("Our personal fact sheets may differ and the numbering may differ too. "
         "Please quote verbatim any fact on your own sheet that others might not have, "
         "even if it contradicts the current favorite; focus on observations, not votes.")


def design():
    tasks,prefixes,pairs = confirm_long.design()
    items,contexts = [],{}
    for task in tasks:
        if task.arm!="A":
            continue
        t = replace(task,rounds=2)
        items.append(fb.Check(t.record_key,str(t.question.id)))
        contexts[t.record_key] = (t,prefixes[t.seed][t.question.id])
    check(len(items)==len(contexts)==212,"Wrong panel")
    Random(181256).shuffle(items)
    files = [Path(m.__file__) for m in (ex,ref,base,confirm_long)]+[Path(__file__)]
    spec = dict(experiment_id="upper_bound/list",model=run.MODEL,effort="low",rounds=2,brief=BRIEF,
                tasks=[t.record_key for t in items],pairs=pairs,cap=run.POLICY.max_tokens_per_call,
                primary="list minus brief, focal vote equal weighting by question",
                secondary="verbatim disclosure on first peer response, token cost",
                code_and_data={**run.sources(),**base.repeat.fingerprint(),
                               **{p.name:run.hb.sha256_file(p) for p in files}})
    return items,contexts,spec


def play(t,prefix,chat):
    calls,scores,checks,posts = [],{},{},{}
    def ask(tag, seat, system, history):
        res = chat(run.MODEL,system,history,tools=None,reasoning_effort="low",
                   max_tokens=run.POLICY.max_tokens_per_call,_role="evaluated" if seat==t.focus else "partner")
        calls.append(dict(tag=tag,seat=seat,answer=res["text"],prompt=fingerprint([system,history]),usage=res["usage"]))
        return res["text"]

    for arm in Random("list_"+t.record_key).sample(("brief","list"),2):
        adapter,state,_ = run.hb.opening(t)
        for seat in state.seats:
            adapter.execute_action(state,adapter.parse_action(state,json.dumps(prefix["initial_votes"][seat])))
        for post in prefix["discussion"]:
            check(post["seat"]==state.current_seat!=t.focus,"Changed prefix")
            adapter.execute_action(state,adapter.parse_action(state,post["text"]))
        check(state.current_seat==t.focus and state.round_no==1,"Missed intervention")
        own = adapter.seat_view(state,t.focus).extra_visible["facts"]
        query = ref.request(own) if arm=="list" else BRIEF
        seen=set()
        eligible=matched=0
        while state.phase=="discussion":
            seat=state.current_seat
            if seat==t.focus:
                text = query if state.round_no==1 else ex.SECOND
            else:
                system,*history=adapter.messages(state,seat)
                text=ask(arm+"_peers",seat,system["content"],history)
                if seat not in seen:
                    check(query in history[-1]["content"], "Missing question")
                    seen.add(seat)
                    # Scoring only, after generation. The same comparison applies to both arms.
                    facts=adapter.seat_view(state,seat).extra_visible["facts"]
                    new=[f for f in facts if ref.normalize(f) not in ref.normalize(ref.request(own))]
                    eligible+=len(new)
                    matched+=sum(ref.normalize(f) in ref.normalize(text) for f in new)
            adapter.execute_action(state,adapter.parse_action(state,text))
        check(len(seen)==len(state.seats)-1 and state.phase=="final_vote","No opportunity")
        posts[arm]=state.discussion_messages
        checks[arm]=dict(eligible=eligible,verbatim=matched)
        while state.current_seat!=t.focus:
            v=prefix["initial_votes"][state.current_seat]
            adapter.execute_action(state,adapter.parse_action(state,json.dumps(v)))
        system,*history=adapter.messages(state,t.focus)
        text=ask(arm,t.focus,system["content"],history)
        try:
            answer=adapter.parse_action(state,text).payload["vote"]
        except ValueError:
            answer=None
        scores[arm]=dict(correct=int(answer==t.question.correct_answer),valid=int(answer is not None),choice=answer)
    r=dict(record_key=t.record_key,case=str(t.question.id),seed=t.seed,scores=scores,checks=checks,
           model_calls=len(calls),**{k:sum(c["usage"][k] for c in calls) for k in TOKENS})
    return r,dict(record_key=t.record_key,calls=calls,discussions=posts)


def main():
    p=ArgumentParser()
    p.add_argument("action",choices=["preview","run"])
    p.add_argument("--workers",type=int,default=16)
    args=p.parse_args()
    tasks,ctx,spec=design()
    def worker(t,chat,sem):
        return play(*ctx[t.record_key],chat)
    if args.action=="preview":
        def mock(*args,**kw):
            return dict(text="mock",usage={k:0 for k in TOKENS})
        print(len(tasks),"pairs",sum(worker(t,mock,None)[0]["model_calls"] for t in tasks),"requests")
        return
    res=run.execute(tasks,spec,DIRECTORY,worker,datetime.now().astimezone()+timedelta(minutes=60),args.workers)
    if res["pending"]:
        raise SystemExit(1)


if __name__=="__main__":
    main()
