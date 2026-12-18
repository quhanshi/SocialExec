"""Cross a fixed 15-round discussion with fresh A/C final votes, no earlier private files."""
from argparse import ArgumentParser
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import social_long as long
from social_long import run
from measure_social import check

DIRECTORY = run.RUNS / "social_1214_revote_v1"


def context(task):
    path = long.directory(task.seed)/"transcripts"/(task.record_key+".json")
    tr = json.loads(path.read_bytes())
    adapter, state, digest = run.hb.opening(task)
    check(task.focus == tr["focus"] and tr["record_key"] == task.record_key, "Source mismatch")
    check(tr["opening"] == json.loads(json.dumps([asdict(x) for x in state.opening])), "Opening mismatch")
    for seat in state.seats:
        adapter.execute_action(state, adapter.parse_action(state, json.dumps(tr["initial_votes"][seat])))
    for msg in tr["discussion"]:
        check(msg["seat"] == state.current_seat and state.phase == "discussion", "History order")
        adapter.execute_action(state, adapter.parse_action(state, msg["text"]))
    check(state.phase == "final_vote" and len(tr["discussion"]) == 15*len(state.seats), "Wrong stage")
    while state.current_seat != task.focus:
        seat = state.current_seat
        # Advance past peer seats with a placeholder. Assert peer votes never enter the focal input.
        before = list(state.histories[task.focus])
        adapter.execute_action(state, adapter.parse_action(state, json.dumps(tr["initial_votes"][seat])))
        check(state.histories[task.focus] == before, "Peer vote leaked")
    system, *history = adapter.messages(state, task.focus)
    view = adapter.seat_view(state, task.focus)
    info = dict(source=run.hb.sha256_file(path), opening=digest,
                prompt=sha256(json.dumps([system, history, asdict(view)], sort_keys=True).encode()).hexdigest())
    return info, (system["content"], history, view, adapter, state)


def design():
    tasks, refs, contexts = [], {}, {}
    for i in range(4):
        for t in long.design(i)[0]:
            refs[t.record_key], contexts[t.record_key] = context(t)
            tasks.append(t)
    Random(181238).shuffle(tasks)
    check(len(refs) == len(tasks) == 424, "Changed dialogue count")
    return tasks, refs, contexts


def manifest(tasks, refs, image):
    return dict(experiment_id="workspace/bash_revote", model=run.MODEL, effort="low",
                contexts=refs, code_and_data=run.sources(), repeat=long.repeat.fingerprint(), docker=image,
                script=run.hb.sha256_file(Path(__file__)), source_script=run.hb.sha256_file(Path(long.__file__)),
                tasks=[t.record_key for t in tasks], primary="Paired C-A final access, C-A source, by question",
                protocol="Reconstruct focal history only. No final ballots, original workspace or draft.",
                arms=["A","C"], budget=asdict(run.POLICY),
                interface=run.ShellWorkspace(episode="spec",seat="focus").manifest())


def vote(task, context_data, arm, image, semaphore, chat):
    system, messages, view, adapter, state = context_data
    agent = run.SocialSeat(bench="hb", key=task.record_key+"_"+arm, view=lambda:view, arm=arm,
                           model=task.model, reasoning_effort=task.effort, call_model=chat, image=image,
                           semaphore=semaphore, event_sink=lambda event:None, focus_seat=task.focus)
    agent.step = 15
    history = [dict(m) for m in messages]
    for attempt in range(3):
        text = agent.respond(seat=task.focus, phase=state.phase, round_no=state.round_no,
                             max_rounds=state.max_rounds, system=system, messages=history, retry=attempt>0)
        try:
            answer = adapter.parse_action(state, text).payload["vote"]
            break
        except ValueError:
            answer = None
            history.extend([{"role":"assistant","content":text},
                            {"role":"user","content":"Return valid JSON with a non-empty rationale "
                             f"and a vote exactly matching one of {list(task.question.possible_answers)}."}])
    turns = agent.turn_records
    return dict(answer=answer, correct=int(answer == task.question.correct_answer), turns=turns)


def main():
    p = ArgumentParser()
    p.add_argument("action", choices=["preview","run"])
    p.add_argument("--stop-at", type=datetime.fromisoformat)
    p.add_argument("--workers", type=int, default=10)
    args = p.parse_args()
    tasks, refs, contexts = design()
    print(len(tasks), "discussions x 2 new votes", flush=True)
    if args.action == "preview":
        return
    if not args.stop_at:
        p.error("Supply --stop-at")
    image = run.image_id("socialexec-ci:py312")

    def worker(task, chat, semaphore):
        key = task.record_key
        votes = {arm:vote(task, contexts[key], arm, image, semaphore, chat)
                 for arm in Random(key).sample("AC",2)}
        totals = {k:sum(t["budget"][k] for v in votes.values() for t in v["turns"]) for k in run.FIELDS}
        record = dict(record_key=key, question=task.question.id, seed=task.seed, source=task.arm,
                      a=votes["A"]["correct"], c=votes["C"]["correct"], **totals)
        return record, dict(key=key, context=refs[key], votes=votes)

    result = run.execute(tasks, manifest(tasks, refs, image), DIRECTORY, worker, args.stop_at, args.workers)
    if result["pending"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
