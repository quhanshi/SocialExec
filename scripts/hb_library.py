"""HiddenBench focal vote replay with matched prompts and workspace interventions."""
import argparse
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from random import Random
from threading import Timer

import hb_source_vote as vote
from hb_source_vote import hb, ToolChat
from ci_library import RUNS, library, ci

CHECK = (
    "Before voting, use private_run_python to test whether a plausible change to one "
    "piece of evidence or one assumption changes your choice. Model the evidence yourself. "
    "Print and inspect the result, then cast your own vote in the original format."
)
PROMPTS = {
    "guide": library.GUIDE,
    "optional": library.GUIDE + "\n" + library.API,
    "python": library.GUIDE + "\n" + CHECK,
    "kit": library.GUIDE + "\n" + CHECK + "\n" + library.API +
           "\nUse at least one of these functions for the check.",
}
MAIN = {**PROMPTS, "short": library.GUIDE + "\n" + CHECK + (
    "\nFor this check use the preinstalled function. In Python, define items as a list of evidence "
    "and decide(items) as your own function that recomputes the choice from its argument. Run:\n"
    "from workspace import sensitivity\nprint(sensitivity(items, decide))\n"
    "The result shows the baseline and each single deletion in list order."
)}


def plan(stage):
    contexts, _ = vote.plan()
    prompts = PROMPTS if stage == "pilot" else MAIN
    questions = sorted({v[0].question.id for v in contexts.values()})
    Random(121418).shuffle(questions)
    pilot = questions[:6]
    tasks = []
    for key, (task, *_) in contexts.items():
        q = task.question.id
        if (q in pilot) == (stage == "pilot"):
            tasks.extend(vote.Vote(str(q), key, arm, f"{key}::{arm}") for arm in prompts)
    Random(121419).shuffle(tasks)
    assert len({t.record_key for t in tasks}) == (6 if stage == "pilot" else 47) * 2 * len(prompts)
    return contexts, tasks


def run(stage, cap, stop_at):
    contexts, tasks = plan(stage)
    prompts = PROMPTS if stage == "pilot" else MAIN
    print(len(tasks), "focal votes", len({t.scenario for t in tasks}), "questions", flush=True)
    if cap is None:
        return
    if not 0 < cap <= 5 or not stop_at:
        raise ValueError("Provide a positive balance threshold up to 5 USD and a stop time")
    directory = RUNS / f"hb_lib_{stage}_1214_v1"
    skill, _, skill_hash = hb.load_universal_skill()
    image = ci.image_id()
    spec = dict(experiment_id="workspace/hb_library", episodes=len(tasks), model=hb.DEFAULT_MODEL,
                effort="low", task_keys=[t.record_key for t in tasks], prompts=prompts,
                primary="kit minus python, average over both contexts per question",
                docker_image_id=image, skill_hash=skill_hash,
                sources={p.name: hb.sha256_file(p) for p in [Path(__file__), Path(vote.__file__),
                          Path(library.__file__), library.SOURCE, library.COVERAGE]},
                contexts={k: sha256(json.dumps([v[3], v[4]]).encode()).hexdigest() for k, v in contexts.items()})
    default, creds = hb.resolve_role_credentials(hb.DEFAULT_MODEL, hb.ROOT)

    def worker(t, scheduler):
        task, adapter, state, system, messages, clash = contexts[t.context]
        events = []
        history = list(messages)
        with ToolChat(creds) as chat:
            agent = hb.HiddenBenchAgent(arm="exec", focus_seat=task.focus, call_model=chat, model=t.model,
                      image=image, semaphore=scheduler.docker_semaphore, event_sink=events.append,
                      reasoning_effort="low", skill=skill.rstrip()+"\n\n"+prompts[t.arm], budget_policy=hb.POLICY)
            if t.arm in ("optional", "kit", "short"):
                library.install(agent.workspace)
            answer = None
            for attempt in range(3):
                text = agent.respond(seat=task.focus, phase="final_vote", round_no=2, max_rounds=2,
                                     system=system, messages=history, retry=attempt > 0)
                try:
                    answer = adapter.parse_action(state, text).payload
                    break
                except ValueError:
                    history.extend([{"role": "assistant", "content": text},
                                    {"role": "user", "content": "Return valid JSON with a non-empty rationale "
                                     f"and a vote exactly matching one of {list(task.question.possible_answers)}."}])
        return dict(record_key=t.record_key, question=t.scenario, context=t.context, prior=task.arm,
                    arm=t.arm, correct=int(answer is not None and answer["vote"] == task.question.correct_answer),
                    vote=answer, attempts=attempt+1, history_sha256=spec["contexts"][t.context],
                    tool_events=events, workspace_events=agent.workspace.events,
                    fallback=sum(int(r["step_limit_fallback"]) for r in agent.turn_records))

    delay = (datetime.fromisoformat(stop_at) - datetime.now().astimezone()).total_seconds()
    if delay <= 0:
        raise ValueError("Stop time has passed")
    timer = Timer(delay, (directory / ".pause.request").touch)
    timer.daemon = True
    timer.start()
    try:
        result = hb.execute_batch(tasks=tasks, run_dir=directory, frozen=spec, worker=worker, prepare=lambda _: None,
            prices=hb.load_prices(hb.ROOT), billing_provider=hb.load_billing(hb.ROOT, default, evaluated_credentials=[creds]),
            max_balance_drop=cap, initial_concurrency=10, max_concurrency=16, docker_concurrency=4,
            show_progress=False, max_tokens=len(tasks)*24000, secrets=(default.api_key, creds.api_key))
        print(result["state"], "USD drawdown", result["balance"]["drawdown"])
    finally:
        timer.cancel()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=["pilot", "main"], default="pilot")
    parser.add_argument("--max-balance-drop", type=float)
    parser.add_argument("--stop-at")
    a = parser.parse_args()
    run(a.stage, a.max_balance_drop, a.stop_at)
