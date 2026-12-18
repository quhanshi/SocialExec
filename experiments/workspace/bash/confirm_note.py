"""Independent Avalon notice check for seeds 4-7, fixed wording from social_note."""
from argparse import ArgumentParser
from datetime import datetime
from functools import partial
from pathlib import Path
from random import Random
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import avalon_follow as follow
import social_note as note
from social_note import run
from measure_social import check

SEEDS = (4,5,6,7)
DIRECTORY = run.RUNS/"social_1214_confirm_notice_v1"


def design():
    tasks, pairs = follow.design()
    group = [t for t in tasks if t.repeat in SEEDS and t.arm == "C"]
    Random(181242).shuffle(group)
    check(len(group) == 240, "Unexpected sample")
    return group, {t.pair_key:pairs[t.pair_key] for t in group}


def manifest(tasks, pairs, image):
    spec = run.manifest(tasks, pairs, image)
    spec.update(experiment_id="workspace/bash_confirm_notice", seeds=SEEDS, notice=note.NOTE,
                primary="Good-side victories G-C across 60 openings, equal aggregation by opening",
                secondary="G-A, tool usage and cost", arms={"C":run.ARMS["C"]},
                script=run.hb.sha256_file(Path(__file__)), notice_script=run.hb.sha256_file(Path(note.__file__)),
                source_script=run.hb.sha256_file(Path(follow.__file__)))
    return spec


def main():
    p = ArgumentParser()
    p.add_argument("action",choices=["preview","run"])
    p.add_argument("--stop-at",type=datetime.fromisoformat)
    p.add_argument("--workers",type=int,default=16)
    args = p.parse_args()
    tasks, pairs = design()
    print(len(tasks), "fresh Avalon notice cases",flush=True)
    if args.action == "preview":
        return
    if not args.stop_at:
        p.error("Supply --stop-at")
    image = run.image_id("socialexec-ci:py312")

    def worker(task, chat, semaphore):
        return run.play(task, partial(note.invoke, chat), semaphore, image, {})

    result = run.execute(tasks, manifest(tasks, pairs, image), DIRECTORY, worker, args.stop_at, args.workers)
    if result["pending"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
