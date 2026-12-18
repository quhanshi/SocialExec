"""Fixed-size Avalon replication, separated from the initial 4 seeds."""
from argparse import ArgumentParser
from datetime import datetime
from functools import partial
from pathlib import Path
from random import Random
import sys

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[3]/"src"))
import social_run as run

DIRECTORY=run.RUNS/"social_1214_avalon_follow_v1"
SEEDS=tuple(range(4,16))


def design():
    openings=run.av.load_avalon_openings("holdout")
    pairs={}
    tasks=[]
    rng=Random(181236)
    for seed in SEEDS:
        for opening in rng.sample(openings,len(openings)):
            for arm in rng.sample("AC",2):
                t=run.av.Episode(opening,seed,arm,run.MODEL,"low")
                pairs[t.pair_key]=dict(opening=opening.opening_sha256(),env_seed=opening.env_seed+1000*seed)
                tasks.append(t)
    if (len({t.record_key for t in tasks})!=1440 or len(pairs)!=720 or
            len({p["env_seed"] for p in pairs.values()})!=720):
        raise ValueError("Unexpected replication schedule")
    return tasks,pairs


def manifest(tasks,pairs,image):
    spec=run.manifest(tasks,pairs,image)
    spec.update(experiment_id="workspace/bash_avalon_follow", seeds=list(SEEDS),
                primary="C minus A on good-side wins; average paired differences within opening, then across openings",
                secondary="3 successful quests, proposals, voting, use and cost",
                arms={a:run.ARMS[a] for a in "AC"},script=run.hb.sha256_file(Path(__file__)))
    return spec


def main():
    parser=ArgumentParser()
    parser.add_argument("action",choices=["preview","run"])
    parser.add_argument("--workers",type=int,default=26)
    parser.add_argument("--stop-at",type=datetime.fromisoformat)
    args=parser.parse_args()
    tasks,pairs=design()
    print(len(tasks),"episodes",len(pairs),"pairs",len(SEEDS),"new seeds",flush=True)
    if args.action=="preview":
        return
    if not args.stop_at:
        parser.error("Supply --stop-at")
    image=run.image_id("socialexec-ci:py312")
    result=run.execute(tasks,manifest(tasks,pairs,image),DIRECTORY,
                       partial(run.play,image=image,prefixes={}),args.stop_at,args.workers)
    if result["pending"]:
        raise SystemExit(1)


if __name__=="__main__":
    main()
