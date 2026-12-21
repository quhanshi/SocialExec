"""One separately budgeted start per affected benchmark. No continuation or backfilling P41."""
import argparse
from dataclasses import replace
from pathlib import Path

from reports.SocialExec_20261220.p41 import run as original
from reports.SocialExec_20261220.p41 import analyze,verify

HERE=Path(__file__).resolve().parent
ROOT,read,check,p,sha=original.ROOT,original.read,original.check,original.p,original.sha
CAP=16384


def eligible(name):
    """Keep at most the first start where a workspace exhausted the first decision."""
    ordered=("b32",) if name=="b32" else ("d06","d07")
    for case in ordered:
        primary=original.folder(case)
        record=read(primary/"verified.json")
        check(record["manifest_sha256"]==sha(primary/"frozen_manifest.json"),"P41 reference changed")
        hashes={x["key"]:x["trace_sha256"] for x in record["runs"]}
        invalid=False
        for episode in p.read_jsonl(primary/"episodes.jsonl"):
            f=primary/episode["trace"]
            check(sha(f)==hashes[episode["record_key"]],"unverified P41 trace")
            turn=read(f)["turns"][0]
            if episode["arm_alias"]!=original.TEXT and turn["outcome"] is None and turn["repair_attempted"]:
                invalid |= any(c["finish_reason"]=="length" for c in turn["call_records"])
        if invalid:
            return name==case
    return False


def root(name):
    check(name in ("b32","d06","d07"),"unplanned sample")
    return ROOT/"runs/prefix"/f"socialexec_cap_p42_{name}"


def plan(name):
    check(eligible(name),"no predeclared trigger")
    prefix,items,m=original.plan(name)
    old=read(original.folder(name)/"frozen_manifest.json")
    check(all(m[k]==old[k] for k in ("arms","shell_workspaces","budget","model","effort","docker_image_id",
                                     "upstream")) and m["extra"]["cases"]==old["extra"]["cases"],"P41 drift")
    tasks=[replace(t,run_mode="p42_cap",budget_policy=replace(t.budget_policy,max_tokens_per_call=CAP)) for t in items]
    m["budget"]["max_tokens_per_call"]=CAP
    m.update(experiment_id=f"workspace/p42_{name}",protocol_version="screen_cap_p42",run_mode="p42_cap",
             tasks=[t.manifest_entry() for t in tasks],keys=[t.record_key for t in tasks])
    m["extra"].update(steps=1,p41_sha256=sha(original.folder(name)/"frozen_manifest.json"),
                      scope="Single outcome at higher output cap. Do not pool with the P41 comparison.")
    for f in (HERE/"PLAN.md",Path(__file__)):
        m["hashes"][f.relative_to(ROOT).as_posix()]=sha(f)
    return prefix,tasks,m


def same_openings(name):
    before=original.folder(name)
    after=root(name)
    def by_arm(folder):
        m=read(folder/"preview_manifest.json")
        openings=read(folder/"openings.json")
        return {t["arm_alias"]:openings[t["record_key"]] for t in m["tasks"]}
    check(by_arm(before)==by_arm(after),"expected exactly the same opening prompts")


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case",choices=("b32","d06","d07"),required=True)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--live",action="store_true")
    mode.add_argument("--verify",action="store_true")
    args=parser.parse_args(argv)
    name=args.case
    folder=root(name)
    if args.verify:
        same_openings(name)
        verify.verify(name,root=folder)
        info,rows,_,_=analyze.inspect(name,root=folder,dest=HERE)
        check(info["decisions"]==3,"exactly three decisions")
        return
    if (folder/"frozen_manifest.json").exists():
        print("Already frozen. No further sampling.")
        return
    if args.live:
        same_openings(name)
        return original.live(folder,*plan(name))
    original.preview(folder,*plan(name))
    same_openings(name)


if __name__=="__main__":
    raise SystemExit(main())
