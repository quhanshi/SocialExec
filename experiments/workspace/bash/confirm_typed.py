"""Fresh, paired Avalon proposal feedback follow-up. Use all eligible A drafts of seeds 4-7."""
from argparse import ArgumentParser
from datetime import datetime
import json
from pathlib import Path
from random import Random
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import avalon_follow as follow
import social_typed as typed
from social_typed import fb, run, direct
from measure_social import read, check

DIRECTORY = run.RUNS/"social_1214_confirm_typed_v1"
SEEDS = (4,5,6,7)


def design():
    folder = follow.DIRECTORY
    originals = [t for t in follow.design()[0] if t.arm == "A" and t.repeat in SEEDS]
    records = {r["record_key"]:r for r in read(folder/"episodes.jsonl") if not r.get("error")}
    check(len(originals) == 240 and all(t.record_key in records for t in originals), "Missing sources")
    items, contexts, refs = [], {}, {}
    for t in originals:
        key = t.record_key
        path = folder/records[key]["trace"]
        trace = json.loads(path.read_bytes())
        check(trace["record_key"] == key, "Source mismatch")
        context = fb.reconstruct(t, trace)
        refs[key] = dict(sha256=run.hb.sha256_file(path), eligible=context is not None)
        if context is not None:
            items.append(fb.Check(key, t.opening.opening_id))
            contexts[key] = ("av", *context)
    Random(181241).shuffle(items)
    return items, contexts, refs


def manifest(items, refs, image):
    spec = typed.manifest(items, refs, image)
    spec.update(experiment_id="workspace/bash_confirm_typed", seeds=SEEDS,
                confirm=run.hb.sha256_file(Path(__file__)), source_script=run.hb.sha256_file(Path(follow.__file__)),
                primary="Shown minus hidden, all eligible fresh drafts, equal weighting by opening",
                secondary="Completion and errors")
    return spec


def main():
    p = ArgumentParser()
    p.add_argument("action",choices=["preview","run"])
    p.add_argument("--stop-at",type=datetime.fromisoformat)
    p.add_argument("--workers",type=int,default=10)
    args = p.parse_args()
    items, contexts, refs = design()
    print(len(items), "eligible proposals in", len(refs), "new A games",flush=True)
    if args.action == "preview":
        return
    if not args.stop_at:
        p.error("Supply --stop-at")
    image = run.image_id("socialexec-ci:py312")
    def worker(task, chat, semaphore):
        def invoke(model, system, messages, **kw):
            if system.startswith(fb.AUTHOR) and fb.PROGRAM in system:
                system += typed.HINT
            return direct.author(chat, model, system, messages, **kw)
        return fb.play(task, invoke, semaphore, contexts[task.record_key], image)
    result = run.execute(items, manifest(items, refs, image), DIRECTORY, worker, args.stop_at, args.workers)
    if result["pending"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
