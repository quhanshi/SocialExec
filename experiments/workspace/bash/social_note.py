"""Post-hoc prompt ablation. The C arm receives one additional duplication notice."""
import argparse
from datetime import datetime
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[3]/"src"))
import social_run as run
import social_repeat as repeat
from social_seat import PRIVATE

NOTE = ("The files mirror your visible information and contain no simulator or extra clues, "
        "so use Bash for computation or reusable state and avoid printing back what you already see.")


def directory(seed):
    return run.RUNS/f"social_1214_notice{seed}_v1"


def design(seed):
    tasks,prefixes,pairs = repeat.design(seed) if seed else run.design()
    return [t for t in tasks if t.arm=="C"],prefixes,pairs


def manifest(tasks,pairs,image,seed):
    spec=run.manifest(tasks,pairs,image)
    spec.update(experiment_id="workspace/bash_social_notice",seed=seed,
                primary="C with notice minus original C",secondary="notice vs A",
                arms={"C":run.ARMS["C"]},notice=NOTE,replication_hashes=repeat.fingerprint(),
                script=run.hb.sha256_file(Path(__file__)))
    return spec


def invoke(chat,model,system,messages,**kwargs):
    if kwargs.get("_role")=="evaluated" and PRIVATE in system:
        system += "\n" + NOTE
    return chat(model,system,messages,**kwargs)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=["preview","run"])
    parser.add_argument("--seed",type=int,choices=[0,*repeat.SEEDS],default=0)
    parser.add_argument("--workers",type=int,default=24)
    parser.add_argument("--stop-at",type=datetime.fromisoformat)
    args=parser.parse_args()
    tasks,prefixes,pairs=design(args.seed)
    print(len(tasks),"episodes",flush=True)
    if args.action=="preview":
        return
    if not args.stop_at:
        parser.error("Supply --stop-at")
    if not args.seed:
        run.nc.verify_upstream_checkout()
    image=run.image_id("socialexec-ci:py312")
    def worker(task,chat,semaphore):
        def wrapped(*a,**kw):
            return invoke(chat,*a,**kw)
        return run.play(task,wrapped,semaphore,image,prefixes)
    result=run.execute(tasks,manifest(tasks,pairs,image,args.seed),directory(args.seed),
                       worker,args.stop_at,args.workers)
    if result["pending"]:
        raise SystemExit(1)


if __name__=="__main__":
    main()
