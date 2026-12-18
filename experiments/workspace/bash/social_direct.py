"""Post-hoc diagnostic. Change only the reasoning mode of the private program author."""
from argparse import ArgumentParser
from datetime import datetime
from pathlib import Path
import sys

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[3]/"src"))
import social_feedback as fb
from social_feedback import run


def folder(seed):
    return run.RUNS / f"social_1214_direct{seed}_v1"


def author(chat,model,system,messages,**kw):
    if system.startswith(fb.AUTHOR) and fb.PROGRAM in system:
        kw["reasoning_effort"]="none"
    return chat(model,system,messages,**kw)


def main():
    p=ArgumentParser()
    p.add_argument("action",choices=["preview","run"])
    p.add_argument("--seed",type=int,choices=[0,1,2,3],default=0)
    p.add_argument("--stop-at",type=datetime.fromisoformat)
    p.add_argument("--workers",type=int,default=12)
    args=p.parse_args()
    items,contexts,refs=fb.design(args.seed)
    print(len(items),"matched decisions; private code generation only with thinking disabled",flush=True)
    if args.action=="preview":
        return
    if not args.stop_at:
        p.error("Supply --stop-at")
    image=run.image_id("socialexec-ci:py312")
    spec=dict(experiment_id="workspace/bash_direct",model=run.MODEL,effort="low",code_effort="none",
              seed=args.seed,contexts=refs,code_and_data=run.sources(),repeat=fb.repeat.fingerprint(),
              docker=image,script=run.hb.sha256_file(Path(fb.__file__)),direct=run.hb.sha256_file(Path(__file__)),
              tasks=[t.record_key for t in items],branches=fb.BRANCHES,
              primary="code completion and shown minus hidden in all cases; secondary analysis only",
              interface=fb.ShellWorkspace(episode="spec",seat="focus").manifest())
    def worker(task,chat,semaphore):
        def invoke(*a,**kw):
            return author(chat,*a,**kw)
        return fb.play(task,invoke,semaphore,contexts[task.record_key],image)
    result=run.execute(items,spec,folder(args.seed),worker,args.stop_at,args.workers)
    if result["pending"]:
        raise SystemExit(1)


if __name__=="__main__":
    main()
