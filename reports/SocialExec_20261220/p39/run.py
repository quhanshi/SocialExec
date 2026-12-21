"""P39. One development seed per batch. Preview and native verification never call a model."""
import argparse
import json
from pathlib import Path

from reports.SocialExec_20261220.p36 import run as prior
from reports.SocialExec_20261220.p36.analyze import verified
from reports.SocialExec_20261220.p36.check_series import verify_files
from reports.SocialExec_20261220.p35.native import verify_window

HERE = Path(__file__).resolve().parent
ARM,ALIAS = "socialexec_v43","SocialExecV4.3"
ROOT,p,pilot = prior.ROOT,prior.p,prior.pilot
read,check,sha256_file = prior.read,prior.check,prior.sha256_file
SEEDS = ("s05","s03","s04")


def run_dir(seed):
    check(seed in SEEDS,"development seeds only")
    return ROOT/"runs/prefix"/f"socialexec_v43_p39_{seed}"


def controls(seed):
    root = prior.run_dir(seed)
    frozen = read(root/"frozen_manifest.json")
    check(frozen==read(root/"preview_manifest.json") and frozen["arms"]==[prior.ARM],"V4.2")
    traces = verified(root)
    check(set(traces)==set(pilot.labels(seed)) and all(x["decisions"]==4 for x in traces.values()),"P36 pair")
    return frozen,sha256_file(root/"frozen_manifest.json")


def plan(seed):
    prefixes,episodes,m = pilot.plan(seed,seed,arm=ARM,alias=ALIAS,folder=run_dir(seed))
    old,digest = controls(seed)
    check(m["shell_workspaces"][ARM]["lean_rules"] and m["arms"]==[ARM],"workspace")
    check(all(m[k]==old[k] for k in ("model","effort","budget","docker_image_id","upstream")) and
          all(m["extra"][k]==old["extra"][k] for k in ("cases","limits","archived_controls","steps")),"pair")
    m.update(experiment_id=f"workspace/p39_{seed}",protocol_version="screen_compact_p39",run_mode="p39_empty")
    tasks = [pilot.replace(t,run_mode=m["run_mode"]) for t in episodes]
    m.update(tasks=[x.manifest_entry() for x in tasks],keys=[x.record_key for x in tasks])
    m["extra"].update(p36_sha256=digest,scope="Two empty V4.3 continuations, normal per-execution Bash accounting.")
    for f in (Path(__file__),HERE/"PLAN.md",Path(prior.__file__)):
        m["hashes"][f.relative_to(ROOT).as_posix()] = sha256_file(f)
    return prefixes,tasks,json.loads(json.dumps(m,default=str))


def verify(seed):
    root = run_dir(seed)
    m = read(root/"frozen_manifest.json")
    check(read(root/"progress.json")["state"]=="completed" and m==read(root/"preview_manifest.json"),"run")
    old,digest = controls(seed)
    check(m["extra"]["seed"]==seed and m["arms"]==[ARM] and digest==m["extra"]["p36_sha256"],"cohort")
    check(old["extra"]["cases"]==m["extra"]["cases"] and old["budget"]==m["budget"],"budget/observations")
    _,refs = pilot.controls(pilot.labels(seed))
    check(refs==m["extra"]["archived_controls"],"comparison group")
    tasks={t["record_key"]:t for t in m["tasks"]}
    rows=list(p.read_jsonl(root/"episodes.jsonl"))
    calls=list(p.read_jsonl(root/"requests.jsonl"))
    check(len(tasks)==len(rows)==2 and set(tasks)=={r["record_key"] for r in rows},"coverage")
    check(len(calls)<=pilot.MAX_REQUESTS and all(q["record_key"] in tasks for q in calls),"request cap")
    runs=[verify_window(root,tasks[r["record_key"]],r,m) for r in rows]
    count=verify_files(root,snapshot=True)
    p.save_snapshot(root/"verified.json",dict(manifest_sha256=sha256_file(root/"frozen_manifest.json"),runs=runs))
    print(seed,sum(x["n"] for x in runs),"native turns,",count,"frozen hashes checked.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed",choices=SEEDS,required=True)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--live",action="store_true")
    mode.add_argument("--verify",action="store_true")
    opts=parser.parse_args(argv)
    if opts.verify:
        return verify(opts.seed)
    root=run_dir(opts.seed)
    if (root/"frozen_manifest.json").exists():
        print("Already frozen. No new requests.")
        return
    if opts.live:
        check((root/"preview_manifest.json").exists(),"offline preview required")
        data=read(HERE/"replay.json")
        check(set(data)=={ARM,prior.ARM} and all(x["n"]==24 and x["trials"]==15 for x in data.values()),"replay")
    return (pilot.execute if opts.live else prior.preview)(root,*plan(opts.seed))


if __name__=="__main__":
    raise SystemExit(main())
