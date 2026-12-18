"""Native-length HiddenBench discussions. Preserve the shared opening, regenerate all later posts."""
from argparse import ArgumentParser
from dataclasses import replace
from datetime import datetime
from functools import partial
from pathlib import Path
from random import Random
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import social_run as run
import social_repeat as repeat


def directory(seed):
    return run.RUNS/f"social_1214_long{seed}_v1"


def design(seed):
    tasks,prefixes,openings = repeat.design(seed) if seed else run.design()
    items=[replace(t,rounds=15) for t in tasks if run.benchmark(t)=="hb" and t.arm in ("A","C")]
    pairs={key:v for key,v in openings.items() if key.startswith("hb_")}
    blocks = [[t for t in items if t.question.id==q] for q in sorted(prefixes)]
    rng = Random(121830+seed)
    rng.shuffle(blocks)
    for group in blocks:
        rng.shuffle(group)
    if len(items)!=106 or len(pairs)!=53 or any({t.arm for t in g}!={"A","C"} for g in blocks):
        raise ValueError("Expected 53 complete HiddenBench blocks")
    return [t for g in blocks for t in g],prefixes,pairs


def manifest(tasks,pairs,image,seed):
    spec=run.manifest(tasks,pairs,image)
    spec.update(experiment_id="workspace/bash_social_long",hb_rounds=15,seed=seed,
                primary="C minus A on focal final vote",secondary="team majority and usage over time",
                arms={a:run.ARMS[a] for a in "AC"},replication_hashes=repeat.fingerprint(),
                script=run.hb.sha256_file(Path(__file__)))
    return spec


def main():
    parser=ArgumentParser()
    parser.add_argument("action",choices=["preview","run"])
    parser.add_argument("--seed",type=int,choices=[0,*repeat.SEEDS],default=0)
    parser.add_argument("--workers",type=int,default=28)
    parser.add_argument("--stop-at",type=datetime.fromisoformat)
    args=parser.parse_args()
    tasks,prefixes,pairs=design(args.seed)
    print(len(tasks),"episodes",sum((t.rounds+1)*len(t.question.hidden_information)
          - len(prefixes[t.question.id]["discussion"]) for t in tasks),"native responses",flush=True)
    if args.action=="preview":
        return
    if not args.stop_at:
        parser.error("Supply --stop-at")
    image=run.image_id("socialexec-ci:py312")
    worker=partial(run.play,image=image,prefixes=prefixes)
    result=run.execute(tasks,manifest(tasks,pairs,image,args.seed),directory(args.seed),
                       worker,args.stop_at,args.workers)
    if result["pending"]:
        raise SystemExit(1)


if __name__=="__main__":
    main()
