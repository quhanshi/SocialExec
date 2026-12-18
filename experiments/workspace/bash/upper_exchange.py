"""Matched HiddenBench replays. Use only seat observations and actual public speech."""
from argparse import ArgumentParser
from datetime import datetime, timedelta
import json
from pathlib import Path
from random import Random
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import upper_play as base
from upper_play import run, fb, fingerprint, check, TOKENS
import reference_hidden as ref

DIRECTORY = base.directory("exchange")
VOTES = ("natural","ask","quote","ledger")
SECOND = ("Thank you. Please verify any overlooked observation from your own list that could "
          "change our choice; the same fact number may mean different things on different sheets.")


def design():
    items, data, sources = [], {}, {}
    for t, path in base.original("hb"):
        tr = json.loads(path.read_bytes())
        check(t.record_key==tr["record_key"] and t.focus==tr["focus"] and t.rounds==2, "Source")
        # Discard previous final answers and any seat-private data before reconstructing.
        data[t.record_key] = (t,{k:tr[k] for k in ("initial_votes","discussion")})
        sources[t.record_key] = run.hb.sha256_file(path)
        items.append(fb.Check(t.record_key,str(t.question.id)))
    check(len(data)==len(items)==212,"Schedule")
    Random(181252).shuffle(items)
    paths = [Path(__file__),Path(base.__file__),Path(fb.__file__),Path(ref.__file__)]
    spec = dict(experiment_id="upper_bound/exchange",model=run.MODEL,effort="low",votes=VOTES,
                tasks=[t.record_key for t in items],contexts=sources,cap=run.POLICY.max_tokens_per_call,
                primary="quote minus ask on focal vote, equal question weights",
                secondary="ask minus natural, ledger minus quote, quote minus natural",
                code_and_data={**run.sources(),**base.repeat.fingerprint(),
                               **{p.name:run.hb.sha256_file(p) for p in paths}})
    return items,data,spec


def ledger(facts, public_posts):
    seen = {ref.normalize(f) for f in facts}
    rows = []
    for post in public_posts:
        text = post["text"]
        if text.startswith("Additional information from my own sheet:\n"):
            line = text.split("\n",1)[1]
            if ref.normalize(line) not in seen:
                rows.append(post["seat"]+": "+line)
                seen.add(ref.normalize(line))
    return ("Private check. The following were explicitly quoted by peers. Your sheet may differ. "
            "Combine them with your own facts; absence from your list alone does not refute them.\n"
            +"\n".join(rows))


def play(t, tr, chat):
    rng = Random("exchange"+t.record_key)
    calls, discussions, checks = [],{},{}
    def ask(tag, seat, system, history):
        response = chat(run.MODEL,system,history,tools=None,reasoning_effort="low",
                        max_tokens=run.POLICY.max_tokens_per_call,
                        _role="evaluated" if seat==t.focus else "partner")
        calls.append(dict(tag=tag,seat=seat,prompt=fingerprint([system,history]),
                          answer=response["text"],usage=response["usage"]))
        return response["text"]

    def dialogue(branch):
        adapter, state, _ = run.hb.opening(t)
        for seat in state.seats:
            adapter.execute_action(state,adapter.parse_action(state,json.dumps(tr["initial_votes"][seat])))
        first = state.seats.index(t.focus)
        supplied = set()
        eligible = complete = 0
        question = ""
        while state.phase=="discussion":
            seat = state.current_seat
            i = len(state.discussion_messages)
            if branch=="natural" or i<first:
                post = tr["discussion"][i]
                check((post["seat"],post["round"])==(seat,state.round_no),"Post order")
                text = post["text"]
            elif seat==t.focus:
                if state.round_no==1:
                    view = adapter.seat_view(state,seat)
                    question = ref.request(view.extra_visible["facts"])
                    text = question
                else:
                    text = SECOND
            else:
                system,*history = adapter.messages(state,seat)
                available = adapter.seat_view(state,seat).extra_visible["facts"]
                first_reply = seat not in supplied
                if first_reply:
                    check(question and question in history[-1]["content"],"Question not received")
                if branch=="quote" and first_reply:
                    text = ref.disclose(available,question)
                else:
                    text = ask(f"{branch}.{i}",seat,system["content"],history)
                if first_reply:
                    # Count literal disclosure after the reply. Never use this metric in generation.
                    novel = [f for f in available if ref.normalize(f) not in ref.normalize(question)]
                    eligible += len(novel)
                    complete += sum(ref.normalize(f) in ref.normalize(text) for f in novel)
                    supplied.add(seat)
            adapter.execute_action(state,adapter.parse_action(state,text))
        if branch!="natural":
            check(len(supplied)==len(state.seats)-1, "Missed peer")
        checks[branch] = dict(eligible=eligible,verbatim=complete)
        discussions[branch] = state.discussion_messages
        check(state.phase=="final_vote","Wrong stage")
        before = list(state.histories[t.focus])
        while state.current_seat!=t.focus:
            v = tr["initial_votes"][state.current_seat]
            adapter.execute_action(state,adapter.parse_action(state,json.dumps(v)))
        check(state.histories[t.focus]==before,"Peer ballot entered prompt")
        system,*messages = adapter.messages(state,t.focus)
        return adapter,state,system["content"],messages

    ctx = {branch:dialogue(branch) for branch in rng.sample(["ask","quote","natural"],3)}
    scores = {}
    for branch in rng.sample(VOTES,len(VOTES)):
        adapter,state,system,history = ctx["quote" if branch=="ledger" else branch]
        messages = [dict(m) for m in history]
        if branch=="ledger":
            view = adapter.seat_view(state,t.focus)
            messages[-1]["content"] += "\n\n"+ledger(view.extra_visible["facts"],view.visible_messages)
        text = ask(branch,t.focus,system,messages)
        try:
            answer = adapter.parse_action(state,text).payload["vote"]
        except ValueError:
            answer = None
        scores[branch] = dict(choice=answer,valid=int(answer is not None),
                              correct=int(answer==t.question.correct_answer))
    record = dict(record_key=t.record_key,case=str(t.question.id),seed=t.seed,scores=scores,checks=checks,
                  model_calls=len(calls),**{k:sum(c["usage"][k] for c in calls) for k in TOKENS})
    return record,dict(record_key=t.record_key,calls=calls,discussions=discussions)


def main():
    p = ArgumentParser()
    p.add_argument("action",choices=["preview","run"])
    p.add_argument("--workers",type=int,default=12)
    args = p.parse_args()
    items, data, spec = design()
    def worker(item,chat,semaphore):
        return play(*data[item.record_key],chat)
    if args.action=="preview":
        total = 0
        for item in items:
            def mock(*args,**kwargs):
                return dict(text="Test.",usage={f:0 for f in TOKENS})
            r,trace = worker(item,mock,None)
            total += r["model_calls"]
            q = r["checks"]["quote"]
            check(q["eligible"]==q["verbatim"],"Mock disclosure")
        print(len(items),"discussions",total,"requests")
        return
    result = run.execute(items,spec,DIRECTORY,worker,datetime.now().astimezone()+timedelta(minutes=90),args.workers)
    if result["pending"]:
        raise SystemExit(1)


if __name__=="__main__":
    main()
