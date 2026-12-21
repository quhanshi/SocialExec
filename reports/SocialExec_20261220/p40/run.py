"""P40, V4.4 versus archived V4.3. Offline preview by default. Two selected dev seeds."""
import argparse
import json
from pathlib import Path

from reports.SocialExec_20261220.p39 import run as prior
from reports.SocialExec_20261220.p35.native import verify_window
from reports.SocialExec_20261220.p36.check_series import verify_files

HERE=Path(__file__).resolve().parent
SEEDS=("s05","s04")
ARM,ALIAS="socialexec_v44","SocialExecV4.4"
ROOT,p,pilot=prior.ROOT,prior.p,prior.pilot
read,check,sha256_file=prior.read,prior.check,prior.sha256_file


def run_dir(seed):
    check(seed in SEEDS,"P40 development seeds only")
    return ROOT/"runs/prefix"/f"socialexec_v44_p40_{seed}"


def check_pair(seed,m):
    root=prior.run_dir(seed)
    verify_files(root)
    old=read(root/"frozen_manifest.json")
    traces=prior.verified(root)
    check(set(traces)==set(pilot.labels(seed)) and all(t["decisions"]==4 for t in traces.values()),"V4.3 pair")
    check(m["arms"]==[ARM] and m["shell_workspaces"][ARM]["reuse_first"] and old["arms"]==[prior.ARM],"arms")
    check(all(m[k]==old[k] for k in ("model","effort","budget","docker_image_id","upstream"))
          and all(m["extra"][k]==old["extra"][k] for k in ("seed","cases","limits","archived_controls","steps")),
          "history or budget mismatch")
    check(m["extra"]["p39_sha256"]==sha256_file(root/"frozen_manifest.json"),"P39 anchor")


def plan(seed):
    prefixes,episodes,m=pilot.plan(seed,seed,arm=ARM,alias=ALIAS,folder=run_dir(seed))
    m.update(experiment_id=f"workspace/p40_{seed}",protocol_version="screen_reuse_p40",run_mode="p40_empty")
    tasks=[pilot.replace(t,run_mode=m["run_mode"]) for t in episodes]
    m.update(tasks=[x.manifest_entry() for x in tasks],keys=[x.record_key for x in tasks])
    m["extra"].update(p39_sha256=sha256_file(prior.run_dir(seed)/"frozen_manifest.json"),
                      scope="Two empty V4.4 continuations. All scheduled and manual checks count.")
    for src in (Path(__file__),Path(prior.__file__),Path(prior.prior.__file__),HERE/"PLAN.md",
                HERE/"regression.py",HERE/"regression.json"):
        m["hashes"][src.relative_to(ROOT).as_posix()]=sha256_file(src)
    check_pair(seed,m)
    return prefixes,tasks,json.loads(json.dumps(m,default=str))


def verify(seed):
    root=run_dir(seed)
    m=read(root/"frozen_manifest.json")
    check(read(root/"progress.json")["state"]=="completed" and m==read(root/"preview_manifest.json"),"run")
    check_pair(seed,m)
    tasks={t["record_key"]:t for t in m["tasks"]}
    rows=list(p.read_jsonl(root/"episodes.jsonl"))
    calls=list(p.read_jsonl(root/"requests.jsonl"))
    check(len(tasks)==len(rows)==2 and set(tasks)=={r["record_key"] for r in rows},"coverage")
    check(len(calls)<=pilot.MAX_REQUESTS and all(q["record_key"] in tasks for q in calls),"requests")
    runs=[verify_window(root,tasks[r["record_key"]],r,m) for r in rows]
    count=verify_files(root,snapshot=True)
    p.save_snapshot(root/"verified.json",dict(manifest_sha256=sha256_file(root/"frozen_manifest.json"),runs=runs))
    print(seed,sum(x["n"] for x in runs),"native turns,",count,"source hashes checked.")


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed",choices=SEEDS,required=True)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--live",action="store_true")
    mode.add_argument("--verify",action="store_true")
    args=parser.parse_args(argv)
    if args.verify:
        return verify(args.seed)
    root=run_dir(args.seed)
    if (root/"frozen_manifest.json").exists():
        print("Already frozen. No new requests.")
        return
    data=read(HERE/"regression.json")
    check((data["commands"],data["direct"],data["explicit_retry"])==(7,5,2),"offline checks")
    if args.live:
        check((root/"preview_manifest.json").exists(),"preview required")
    return (pilot.execute if args.live else prior.prior.preview)(root,*plan(args.seed))


if __name__=="__main__":
    raise SystemExit(main())
