"""Compare candidate teams under competing assumptions at frozen Avalon proposals."""
import argparse
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from random import Random
from threading import Timer

from socialrsi.experiments import avalon as av
from socialrsi.adapters.models.tool_chat import ToolChat
from ci_library import RUNS, library, ci
from hb_source_vote import Vote

SOURCE = av.ROOT / "runs/avalon/avalon_screen240_v2/transcripts"
GUIDE = (
    "Compare plausible teams under at least two assumptions about how players behave. "
    "Separate hard constraints from guesses about behavior. Look for conclusions that change when "
    "one assumption is relaxed. Decide using only the available public evidence."
)
RUN = (" For this comparison use private_run_python, define your own assumptions and evaluation, "
       "then print and inspect the result before choosing.")
KIT = (" Use the preinstalled helper. Define candidates and assumptions as lists of hashable labels "
       "and evaluate(team, assumption) as your own function. Run:\n"
       "from workspace import compare\nprint(compare(candidates, assumptions, evaluate))")
PROMPTS = {"exec": "", "guide": GUIDE, "python": GUIDE+RUN, "kit": GUIDE+RUN+KIT}


def plan():
    openings = {o.opening_id: o for o in av.load_avalon_openings()}
    pool = {}
    for file in sorted(SOURCE.glob("*.json")):
        t = json.loads(file.read_bytes())
        for i, d in enumerate(t["decision_events"]):
            if d["type"] == "propose_team" and d["mission"] == 2:
                pool.setdefault(t["opening_id"], []).append((file, t, i))
                break
    assert len(pool) == 30 and sum(map(len, pool.values())) == 86
    contexts, tasks = {}, []
    rng = Random(121423)
    for key, options in sorted(pool.items()):
        file, trace, index = rng.choice(options)
        adapter = av.AvalonBenchmarkAdapter()
        state = adapter.initialize(openings[key], seed=trace["env_seed"])
        for d in trace["decision_events"][:index]:
            data = {"action": d["type"]}
            if d["type"] == "vote_team":
                data.update(approve=bool(d["evaluated_vote"]))
            else:
                data.update(team=d["team"])
            adapter.execute_action(state, adapter.parse_action(state, json.dumps(data)))
        assert state.env.turn == 1 and state.env.phase == 0
        assert state.public_events == trace["public_events"][:len(state.public_events)]
        assert list(openings[key].role_names) == trace["role_names"]
        system, *messages = adapter.messages(state, state.evaluated_seat_name)
        digest = sha256(json.dumps([system,messages]).encode()).hexdigest()
        contexts[key] = (adapter, state, system["content"], messages, file.name, digest)
        tasks.extend(Vote(key, key, arm, f"{key}::{arm}") for arm in PROMPTS)
    rng.shuffle(tasks)
    return contexts, tasks


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--max-balance-drop", type=float)
    p.add_argument("--stop-at")
    args = p.parse_args()
    contexts, tasks = plan()
    print(len(contexts), "reconstructed public histories,", len(tasks), "proposals", flush=True)
    if args.max_balance_drop is None:
        return
    if not 0 < args.max_balance_drop <= 2 or not args.stop_at:
        p.error("Supply a positive threshold <= 2 USD and --stop-at")
    default, creds = av.resolve_role_credentials(av.DEFAULT_MODEL, av.ROOT)
    skill, _, skill_hash = av.load_universal_skill()
    image = ci.image_id()
    spec = dict(experiment_id="workspace/avalon_library", model=av.DEFAULT_MODEL, effort="low",
                episodes=len(tasks), task_keys=[t.record_key for t in tasks], prompts=PROMPTS,
                docker_image_id=image, skill_hash=skill_hash, primary="kit minus python, pure three-person team",
                contexts={k: v[-1] for k,v in contexts.items()}, source={k:v[-2] for k,v in contexts.items()},
                hashes={f.name: av.sha256_file(f) for f in [Path(__file__), Path(library.__file__),
                                                           library.SOURCE, library.COVERAGE]})

    def worker(t, scheduler):
        adapter, state, system, history, _, digest = contexts[t.context]
        events = []
        seat = state.evaluated_seat_name
        with ToolChat(creds) as chat:
            agent = av.WorkspaceSeatAgent(arm="exec", seat_name=seat, call_model=chat, model=t.model,
                        skill=(skill.rstrip()+"\n\n"+PROMPTS[t.arm]).rstrip(), reasoning_effort="low",
                        budget_policy=av.POLICY, image=image, semaphore=scheduler.docker_semaphore,
                        event_sink=events.append)
            if t.arm == "kit":
                library.install(agent.workspace)
            team = None
            messages = list(history)
            for attempt in range(2):
                text = agent.respond(phase="team_selection", round_no=len(state.decision_events)+1, max_rounds=25,
                        system=system, messages=messages, closing_prompt=adapter.closing_prompt(state),
                        allow_workspace=not attempt)
                try:
                    team = adapter.parse_action(state, text).payload["team"]
                    break
                except ValueError as exc:
                    messages += [{"role":"assistant","content":text},
                                 {"role":"user","content":adapter.format_repair_prompt(state, str(exc))}]
        good = [i for i,r in enumerate(state.opening.role_names) if r in ("Servant", "Merlin")]
        assert len(good) == 3
        return dict(record_key=t.record_key, question=t.scenario, context=t.context, prior="mission2",
                    history_sha256=digest, arm=t.arm, team=team, correct=int(team==good), attempts=attempt+1,
                    workspace_events=agent.workspace.events, tool_events=events,
                    fallback=sum(int(turn["step_limit_fallback"]) for turn in agent.turn_records))

    directory = RUNS/"avalon_lib_main_1214_v1"
    delay = (datetime.fromisoformat(args.stop_at) - datetime.now().astimezone()).total_seconds()
    if delay <= 0:
        p.error("Stop time has passed")
    timer = Timer(delay, (directory / ".pause.request").touch)
    timer.daemon = True
    timer.start()
    try:
        result = av.execute_batch(tasks=tasks, run_dir=directory, frozen=spec, worker=worker, prepare=lambda _: None,
                    prices=av.load_prices(av.ROOT), billing_provider=av.load_billing(av.ROOT, default, evaluated_credentials=[creds]),
                    max_balance_drop=args.max_balance_drop, initial_concurrency=12, max_concurrency=18,
                    docker_concurrency=4, show_progress=False, max_tokens=24000*len(tasks),
                    secrets=(default.api_key, creds.api_key))
        print(result["state"], "USD drawdown", result["balance"]["drawdown"])
    finally:
        timer.cancel()


if __name__ == "__main__":
    main()
