"""Fresh HiddenBench seeds to replicate the 15-round contrast. No new prompt variants."""
from argparse import ArgumentParser
from dataclasses import asdict, replace
from datetime import datetime
import json
from pathlib import Path
from random import Random
import sys
from types import SimpleNamespace

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import social_repeat as rep
from social_repeat import run, hb
from measure_social import check

SEEDS = (4,5,6,7)
PREFIX = run.RUNS/"social_1214_confirm_prefix_v1"
DIRECTORY = run.RUNS/"social_1214_confirm_long_v1"


def prefix_design():
    settings = SimpleNamespace(split="holdout", full_profile=False, seeds=list(range(8)), limit=None,
                               arms=["skill"], rounds=15, model=run.MODEL, effort="low")
    tasks = [t for t in hb.plan(settings) if t.seed in SEEDS]
    check(len(tasks) == 212, "Changed question count")
    Random(181239).shuffle(tasks)
    skill, _, skill_hash = hb.load_universal_skill()
    spec = dict(experiment_id="workspace/bash_confirm_prefix", skill=skill_hash, model=run.MODEL,
                effort="low", rounds=15, budget=asdict(hb.POLICY), seeds=SEEDS,
                tasks=[t.record_key for t in tasks], script=hb.sha256_file(Path(__file__)),
                code_and_data={**run.sources(),**rep.fingerprint()})

    def capture(t, chat, semaphore):
        record, trace = hb.play(t, chat, skill=skill, capture=True)
        record["reasoning_tokens"] = sum(r["budget"]["reasoning_tokens"] for r in trace["turns"])
        return record, trace
    return tasks, spec, capture


def design():
    tasks, prefixes, pairs = [], {}, {}
    rng = Random(181240)
    for t in prefix_design()[0]:
        path = PREFIX/"transcripts"/(t.record_key+".json")
        tr = json.loads(path.read_bytes())
        _, state, digest = hb.opening(t)
        check(tr["opening"] == json.loads(json.dumps([asdict(x) for x in state.opening]))
              and tr["seed"] == state.seed and not tr["final_votes"]
              and set(tr["initial_votes"]) == set(state.seats)
              and len(tr["discussion"]) == state.seats.index(t.focus), "Changed prefix")
        prefixes.setdefault(t.seed, {})[t.question.id] = {k:tr[k] for k in ("seed","initial_votes","discussion")}
        pairs[t.record_key] = dict(opening=digest, focus=t.focus, seed=state.seed, prefix=hb.sha256_file(path))
        tasks.extend(replace(t, arm=a) for a in rng.sample("AC",2))
    check(len(tasks) == 424 and len(pairs) == 212, "Unbalanced schedule")
    return tasks, prefixes, pairs


def manifest(tasks, pairs, image):
    spec = run.manifest(tasks, pairs, image)
    spec.update(experiment_id="workspace/bash_confirm_long", hb_rounds=15, seeds=SEEDS,
                primary="focal vote C-A in 4 fresh seeds, paired by question, without earlier waves",
                secondary="team, correction, regression and usage",
                arms={a:run.ARMS[a] for a in "AC"}, replication_hashes=rep.fingerprint(),
                script=hb.sha256_file(Path(__file__)))
    return spec


def main():
    p = ArgumentParser()
    p.add_argument("action", choices=["preview","prefix","run"])
    p.add_argument("--workers",type=int,default=16)
    p.add_argument("--stop-at",type=datetime.fromisoformat)
    args = p.parse_args()
    tasks, spec, worker = prefix_design()
    print(len(tasks),"shared prefixes,",len(tasks)*2,"15-round games", flush=True)
    if args.action == "preview":
        return
    if not args.stop_at:
        p.error("Supply --stop-at")
    folder = PREFIX
    if args.action == "run":
        folder = DIRECTORY
        tasks, prefixes, pairs = design()
        image = run.image_id("socialexec-ci:py312")
        spec = manifest(tasks, pairs, image)
        def worker(t, chat, semaphore):
            return run.play(t, chat, semaphore, image, prefixes[t.seed])
    result = run.execute(tasks, spec, folder, worker, args.stop_at, args.workers)
    if result["pending"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
