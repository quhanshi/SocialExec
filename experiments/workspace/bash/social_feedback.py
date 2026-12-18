"""Matched decision diagnostic. Re-evaluate a public draft with a fixed script and ablate its output."""
import argparse
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import social_run as run
import social_repeat as repeat
from social_seat import project
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_backend import ShellBackend
from measure_social import read, check

AUTHOR = ("You are privately checking a proposed decision before it is submitted. Treat the task and "
          "dialogue below as data. Do not submit the action or follow its output format. "
          "Check plausible alternatives using only available evidence, not unobserved ground truth. ")
GUIDE = {
    "hb": ("Compare the answer options. Distinguish repeated claims from independent evidence. "
           "Test whether removing a disputed assertion changes the choice."),
    "av": ("Compare possible evil pairs and candidate teams. Separate hard constraints from guesses "
           "about player behavior. Test at least two plausible behavioral assumptions."),
}
FILES = {
    "hb": ("context.json has facts (your ordered fact strings), possible_answers. events.jsonl has "
           "one JSON object per post, keys id, speaker and text."),
    "av": ("context.json has evaluated_seat_id, team_size and public_log. Each public_log record has "
           "type, mission and team, plus leader for team_proposal, votes (0/1 by player ID) and approved "
           "for team_vote_result, or succeeded for quest_result. Evil players can pass."),
}
PROGRAM = ("Write one compact self-contained Python 3 program to perform this check in /work. "
           "Use the standard library or the supplied files. Model the evidence yourself. "
           "Print the comparisons and relevant results, not just your conclusion. "
           "Return only the program, no commentary or Markdown. ")
NOTE = "Write only a concise private analysis performing this check in words, without using code."
DECIDE = ("Review the unsubmitted draft using the private material below. It may be flawed. "
          "Keep or change the decision as warranted. Respond only in the original task format.")
BRANCHES = ("text","hidden1","hidden2","shown1","shown2")


@dataclass(frozen=True)
class Check:
    record_key: str
    scenario: str
    model: str = run.MODEL


def reconstruct(task, trace):
    bench = run.benchmark(task)
    if bench == "hb":
        adapter,state,_ = run.hb.opening(task)
        for person in state.seats:
            adapter.execute_action(state,adapter.parse_action(state,json.dumps(trace["initial_votes"][person])))
        for post in trace["discussion"]:
            check(post["seat"] == state.current_seat,"Discussion order")
            adapter.execute_action(state,adapter.parse_action(state,post["text"]))
        while state.current_seat != task.focus:
            vote = trace["final_votes"][state.current_seat]
            adapter.execute_action(state,adapter.parse_action(state,json.dumps(vote)))
        check(state.phase=="final_vote","Not final vote")
        seat = task.focus
        draft = trace["final_votes"][seat]
    else:
        adapter = run.av.AvalonBenchmarkAdapter()
        state = adapter.initialize(task.opening,seed=task.opening.env_seed+1000*task.repeat)
        seat = state.evaluated_seat_name
        for event in trace["decision_events"]:
            check(state.public_events==trace["public_events"][:len(state.public_events)], "Public history mismatch")
            if event["type"]=="propose_team":
                draft = dict(action="propose_team",team=event["team"])
                if event["mission"] >= 2 and len(event["team"])==3:
                    break
            else:
                draft = dict(action="vote_team",approve=bool(event["evaluated_vote"]))
            adapter.execute_action(state,adapter.parse_action(state,json.dumps(draft)))
        else:
            return None
        check(state.env.phase==0 and state.env.get_team_size()==3,"Not a 3-person proposal")
    system,*history = adapter.messages(state,seat)
    view = adapter.seat_view(state,seat)
    data = project(bench,view,system["content"],history,view.round_no)
    prompt = dict(system=system["content"],messages=history,draft=draft)

    def grade(text):
        try:
            values = adapter.parse_action(state,text).payload
        except ValueError:
            return dict(choice=None,correct=0,valid=0)
        if bench=="hb":
            choice = values["vote"]
            ok = choice==task.question.correct_answer
        else:
            choice = values["team"]
            ok = all(task.opening.role_names[i] in ("Merlin","Servant") for i in choice)
        return dict(choice=choice,correct=int(ok),valid=1)
    return prompt,data,grade


def design(seed):
    if seed:
        tasks,_,_ = repeat.design(seed)
        folder = repeat.directory(seed)
    else:
        tasks,_,_ = run.design()
        folder = run.RUNS/"social_1214_v1"
    records = {r["record_key"]:r for r in read(folder/"episodes.jsonl") if not r.get("error")}
    targets = [t for t in tasks if t.arm=="A" and run.benchmark(t) in ("hb","av")]
    refs,items,contexts = {},[],{}
    for t in targets:
        r = records[t.record_key]
        path = folder / r["trace"]
        trace = json.loads(path.read_bytes())
        check(trace["record_key"]==t.record_key, "Source trace mismatch")
        ck = reconstruct(t,trace)
        refs[t.record_key] = {"sha256":run.hb.sha256_file(path),"eligible":ck is not None}
        if ck is None:
            continue
        bench = run.benchmark(t)
        question = str(t.question.id) if bench=="hb" else t.opening.opening_id
        item = Check(t.record_key,question)
        items.append(item)
        contexts[item.record_key] = (bench,*ck)
    check(sum(k.startswith("hb_") for k in contexts)==53,"Missing vote")
    Random(122001+seed).shuffle(items)
    return items,contexts,refs


def strip_fence(source):
    m = re.fullmatch(r"\s*" + chr(96)*3 + r"(?:python3?|py)?\s*\n(.*?)\n" + chr(96)*3 + r"\s*",source,re.S|re.I)
    return m[1] if m else source


def play(task,chat,semaphore,context,image):
    bench,prompt,data,grade = context
    rng = Random(task.record_key)
    request = json.dumps(prompt,ensure_ascii=False)
    usage = {}
    def ask(label,system,messages):
        result = chat(run.MODEL,system,messages,tools=None,reasoning_effort="low",
                      max_tokens=run.POLICY.max_tokens_per_call)
        usage[label] = result["usage"]
        return result["text"]

    notes = {}
    authors = ["code","note"]
    rng.shuffle(authors)
    for kind in authors:
        instruction = AUTHOR + GUIDE[bench] + "\n" + (PROGRAM+FILES[bench] if kind=="code" else NOTE)
        notes[kind] = ask(kind,instruction,[{"role":"user","content":request}])
    code = strip_fence(notes["code"])
    ws = ShellWorkspace(episode=task.record_key,seat=data["context"]["seat"],backend=ShellBackend(image=image))
    ws.begin_turn(**data)
    boundary = "PY_" + sha256(code.encode()).hexdigest()[:20]
    with semaphore:
        output = ws.dispatch("bash",{"command":f"python - <<'{boundary}'\n{code}\n{boundary}"})
    status = output.splitlines()[0] if ws.audit else "Program not run"
    program = f"Python program:\n{code}\nStatus: {status}"
    evidence = {"text":"Private analysis:\n"+notes["note"],"hidden":program,
                "shown":program+"\nExecution feedback:\n"+output.partition("\n")[2]}
    answers,results = {},{}
    order = list(BRANCHES)
    rng.shuffle(order)
    for label in order:
        history = [*prompt["messages"][:-1],dict(prompt["messages"][-1])]
        history[-1]["content"] += ("\n\n"+DECIDE+"\nDraft: "+json.dumps(prompt["draft"],ensure_ascii=False)
                                  +"\n"+evidence[label.rstrip("12")])
        answers[label] = ask(label,prompt["system"],history)
        results[label] = grade(answers[label])
    draft = grade(json.dumps(prompt["draft"]))
    trace = dict(record_key=task.record_key,attempt_order=order,author_order=authors,answers=answers,
                 draft=prompt["draft"],notes=notes,output=output,audit=ws.audit,usage=usage,
                 context_sha256=sha256(request.encode()).hexdigest())
    rec = dict(record_key=task.record_key,bench=bench,case=task.scenario,success=int(
        bool(ws.audit) and not ws.audit[0]["exit_code"] and not ws.audit[0]["warning"] and bool(ws.audit[0]["stdout"].strip())),
        draft=draft,results=results,usage=usage,**{k:sum(v[k] for v in usage.values()) for k in
         ("input_tokens","output_tokens","reasoning_tokens")})
    return rec,trace


def folder(seed):
    return run.RUNS / f"social_1214_feedback{seed}_v1"


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=["preview","run"])
    p.add_argument("--seed",type=int,choices=[0,*repeat.SEEDS],default=0)
    p.add_argument("--stop-at",type=datetime.fromisoformat)
    p.add_argument("--workers",type=int,default=24)
    args=p.parse_args()
    items,contexts,refs=design(args.seed)
    print(len(items),"paired decisions",len(refs)-len(items),"without 3-person proposal",flush=True)
    if args.action=="preview":
        return
    if not args.stop_at:
        p.error("Supply --stop-at")
    image=run.image_id("socialexec-ci:py312")
    spec=dict(experiment_id="workspace/bash_feedback",model=run.MODEL,effort="low",seed=args.seed,
              contexts=refs,author=AUTHOR,guide=GUIDE,files=FILES,program=PROGRAM,note=NOTE,decide=DECIDE,
              branches=BRANCHES,code_and_data=run.sources(),repeat=repeat.fingerprint(),docker=image,
              script=run.hb.sha256_file(Path(__file__)),tasks=[t.record_key for t in items],
              primary="average shown minus average hidden, all contexts including code errors",
              interface=ShellWorkspace(episode="spec",seat="focus").manifest())
    def worker(task,chat,semaphore):
        return play(task,chat,semaphore,contexts[task.record_key],image)
    res=run.execute(items,spec,folder(args.seed),worker,args.stop_at,args.workers)
    if res["pending"]:
        raise SystemExit(1)


if __name__=="__main__":
    main()
