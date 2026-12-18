"""Replicate the voluntary C vs A comparison on fresh allocations and rule-agent seeds."""
import argparse
from dataclasses import asdict, replace
from datetime import datetime
from functools import partial
import json
from pathlib import Path
from random import Random
import sys
from types import SimpleNamespace

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import social_run as run
from social_run import hb, av

PREFIX = run.RUNS / "social_1214_prefix_v1"
SEEDS = (1, 2, 3)


def schedule(seed):
    settings = SimpleNamespace(split="holdout", full_profile=False, seeds=[0,*SEEDS],
                               limit=None, arms=["skill"], rounds=2, model=run.MODEL, effort="low")
    return [t for t in hb.plan(settings) if t.seed == seed]


def directory(seed):
    return run.RUNS / f"social_1214_repeat{seed}_v1"


def fingerprint():
    paths = [Path(__file__), run.ROOT / "src/socialrsi/agents/hiddenbench.py"]
    return {p.relative_to(run.ROOT).as_posix():hb.sha256_file(p) for p in paths}


def prefix_design():
    tasks = [t for seed in SEEDS for t in schedule(seed)]
    Random(181230).shuffle(tasks)
    skill, _, skill_hash = hb.load_universal_skill()
    spec = dict(experiment_id="workspace/bash_social_prefix", skill=skill_hash, model=run.MODEL,
                effort="low", rounds=2, budget=asdict(hb.POLICY), seeds=SEEDS,
                tasks=[t.record_key for t in tasks], code_and_data={**run.sources(),**fingerprint()})
    def capture(t, chat, semaphore):
        record, trace = hb.play(t, chat, skill=skill, capture=True)
        record["reasoning_tokens"] = sum(r["budget"]["reasoning_tokens"] for r in trace["turns"])
        return record, trace
    return tasks, spec, capture


def design(seed):
    rng = Random(181230+seed)
    prefixes, pairs, blocks = {}, {}, []
    for t in schedule(seed):
        path = PREFIX / "transcripts" / (t.record_key + ".json")
        trace = json.loads(path.read_bytes())
        _,state,digest = hb.opening(t)
        if (trace["opening"] != json.loads(json.dumps([asdict(x) for x in state.opening]))
                or trace["seed"] != state.seed or trace["final_votes"]
                or set(trace["initial_votes"]) != set(state.seats)
                or len(trace["discussion"]) != state.seats.index(t.focus)):
            raise ValueError(f"Changed prefix for {t.record_key}")
        prefixes[t.question.id] = {k:trace[k] for k in ("seed","initial_votes","discussion")}
        pairs[f"hb_{t.question.id}"] = dict(opening=digest, focus=t.focus, seed=state.seed,
                                             question=t.question.id,prefix=hb.sha256_file(path))
        blocks.append([replace(t,arm=a) for a in "AC"])
    for o in av.load_avalon_openings("holdout"):
        pairs[o.opening_id] = dict(opening=o.opening_sha256(),env_seed=o.env_seed+1000*seed)
        blocks.append([av.Episode(o,seed,a,run.MODEL,"low") for a in "AC"])
    rng.shuffle(blocks)
    for block in blocks:
        rng.shuffle(block)
    tasks = [task for block in blocks for task in block]
    if len({t.record_key for t in tasks}) != 226:
        raise ValueError("Unexpected replication assignments")
    return tasks,prefixes,pairs


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=["preview","prefix","repeat"])
    p.add_argument("--seed",type=int,choices=SEEDS)
    p.add_argument("--stop-at",type=datetime.fromisoformat)
    p.add_argument("--workers",type=int,default=28)
    args=p.parse_args()
    if args.stage=="preview":
        tasks, spec, _ = prefix_design()
        print(len(tasks),"new shared prefixes;",len(SEEDS)*(53+60)*2,"live episodes")
        return
    if not args.stop_at:
        p.error("Supply --stop-at")
    if args.stage=="prefix":
        tasks,spec,worker=prefix_design()
        folder=PREFIX
    else:
        if args.seed is None:
            p.error("Supply --seed")
        tasks,prefixes,pairs=design(args.seed)
        folder=directory(args.seed)
        image=run.image_id("socialexec-ci:py312")
        spec=run.manifest(tasks,pairs,image)
        spec.update(experiment_id="workspace/bash_social_replicate",secondary="none",seed=args.seed,
                    arms={a:run.ARMS[a] for a in "AC"},replication_hashes=fingerprint())
        worker=partial(run.play,image=image,prefixes=prefixes)
    result=run.execute(tasks,spec,folder,worker,args.stop_at,args.workers)
    if result["pending"]:
        raise SystemExit(1)


if __name__=="__main__":
    main()
