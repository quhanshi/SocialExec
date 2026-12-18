"""Exploratory follow-up restricted to the same 130 Avalon proposal drafts."""
from argparse import ArgumentParser
from datetime import datetime
from pathlib import Path
from random import Random
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import social_direct as direct
from social_direct import fb, run

HINT = " votes is a list of five integers indexed by player ID (votes[0] through votes[4])."
DIRECTORY = run.RUNS / "social_1214_typed_v1"


def design():
    tasks, contexts, references = [], {}, {}
    for i in range(4):
        items, data, refs = fb.design(i)
        for t in items:
            if data[t.record_key][0] != "av":
                continue
            tasks.append(t)
            contexts[t.record_key] = data[t.record_key]
            references[t.record_key] = refs[t.record_key]
    fb.check(len(tasks) == len(contexts) == 130, "Changed sample")
    Random(181237).shuffle(tasks)
    return tasks, contexts, references


def manifest(items, refs, image):
    return dict(experiment_id="workspace/bash_avalon_votes", model=run.MODEL, effort="low", code_effort="none",
                contexts=refs, code_and_data=run.sources(), repeat=fb.repeat.fingerprint(), docker=image,
                script=run.hb.sha256_file(Path(fb.__file__)), direct=run.hb.sha256_file(Path(direct.__file__)),
                typed=run.hb.sha256_file(Path(__file__)), hint=HINT,
                tasks=[t.record_key for t in items], branches=fb.BRANCHES,
                primary="exit zero with nonempty output, paired against direct mode on the same Avalon drafts",
                secondary="list attribute errors and shown minus hidden proposal quality, by opening",
                interface=fb.ShellWorkspace(episode="spec", seat="focus").manifest())


def main():
    p = ArgumentParser()
    p.add_argument("action", choices=["preview", "run"])
    p.add_argument("--stop-at", type=datetime.fromisoformat)
    p.add_argument("--workers", type=int, default=10)
    args = p.parse_args()
    items, contexts, refs = design()
    print(len(items), "matched Avalon proposals", flush=True)
    if args.action == "preview":
        return
    if not args.stop_at:
        p.error("Supply --stop-at")
    image = run.image_id("socialexec-ci:py312")

    def worker(task, chat, semaphore):
        def invoke(model, system, messages, **kw):
            if system.startswith(fb.AUTHOR) and fb.PROGRAM in system:
                system += HINT
            return direct.author(chat, model, system, messages, **kw)
        return fb.play(task, invoke, semaphore, contexts[task.record_key], image)

    result = run.execute(items, manifest(items, refs, image), DIRECTORY, worker, args.stop_at, args.workers)
    if result["pending"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
