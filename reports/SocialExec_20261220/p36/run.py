"""P36: two matched RHS continuations. Default preview is offline."""
import argparse
import json
from pathlib import Path

from reports.SocialExec_20261220.p35 import run as pilot
from reports.SocialExec_20261220.p35.native import verify_window
from socialrsi.experiments.resources import ROOT, sha256_file
from socialrsi.workspace import parallel

HERE = Path(__file__).resolve().parent
ARM, ALIAS = "socialexec_v42", "SocialExecV4.2"
read, check, p = pilot.read, pilot.check, pilot.p
CONTROL = pilot.run_dir("r2")


def run_dir(seed):
    check(seed in pilot.SEEDS, "outside the P34 development set")
    return ROOT / "runs/prefix" / f"socialexec_v42_p36_{seed}"


def plan(seed):
    root = run_dir(seed)
    prefixes,tasks,m = pilot.plan(seed,seed,arm=ARM,alias=ALIAS,folder=root)
    check(m["shell_workspaces"][ARM]["parallel_rules"] and m["arms"] == [ARM], "not V4.2")
    m.update(experiment_id=f"workspace/p36_{seed}",protocol_version="screen_parallel_p36",run_mode="p36_empty")
    tasks = [pilot.replace(t,run_mode=m["run_mode"]) for t in tasks]
    m["tasks"] = [t.manifest_entry() for t in tasks]
    m["keys"] = [t.record_key for t in tasks]
    m["extra"]["scope"] = "Two empty V4.2 windows. Primary and trial executions each use one Bash slot."
    if seed == "s05":
        old = read(CONTROL/"frozen_manifest.json")
        digest = sha256_file(CONTROL/"frozen_manifest.json")
        check(read(CONTROL/"verified.json")["manifest_sha256"] == digest, "control hash")
        check(m["extra"]["cases"] == old["extra"]["cases"] and m["budget"] == old["budget"], "P35 pair")
        m["extra"]["p35_manifest"] = digest
    for src in (Path(__file__), HERE/"PLAN.md"):
        m["hashes"][src.relative_to(ROOT).as_posix()] = sha256_file(src)
    return prefixes, tasks, json.loads(json.dumps(m,default=str))


def preview(root, prefixes, tasks, manifest):
    check(not (root/"frozen_manifest.json").exists(), "already frozen")
    archived = read(pilot.p34.HERE/"openings.json")
    openings = {}
    for index,t in enumerate(tasks):
        # Exercises the complete lifecycle. No fixture code or files go to the live run.
        actions = iter([pilot.PROBE, None, "python -m w use b", None, None, parallel.PROMOTE, None]
                       if index==0 else [None]*4)
        def fake(*args,**kwargs):
            command = next(actions)
            calls = [dict(name="bash",id="preflight",input=dict(command=command))] if command else []
            return dict(text="" if calls else '{"action":0}',tool_calls=calls,
                        finish_reason="tool_calls" if calls else "stop",usage=dict(input_tokens=1,output_tokens=1))
        case = t.item_payload["case"]
        row,turns = pilot.play(t,prefixes[case],manifest,fake)
        opening = openings[t.record_key] = turns[0]["first"]
        check(len(turns)==4 and not row["parse_failed"], "incomplete preflight")
        for ref in manifest["extra"]["archived_controls"][case].values():
            check(opening["user"] == archived[ref["record_key"]]["user"], "prompt mismatch")
        if index==0:
            active = [s["audit"]["forecast"]["primary"] for s in turns]
            trial = [(s["audit"]["trial_forecast"] or {}).get("primary") for s in turns]
            check(active == ["a","a","a","b"] and trial == [None,"b","b",None], "role transition")
            check([s["audit"]["paired_feedback"].get("n",0) for s in turns] == [0,0,1,2], "feedback")
            check([s["budget"]["tool_calls"] for s in turns] == [1,2,2,3], "tool budget")
        else:
            check(all(not s["audit"]["bash_audit"] and not s["files"] for s in turns),"isolation")
    manifest["extra"]["opening_hashes"] = {k:p._digest(v) for k,v in openings.items()}
    p.save_snapshot(root/"openings.json",openings)
    p.save_snapshot(root/"preview_manifest.json",manifest)
    print("Offline: two clean openings, eight simulated decisions, two paired forecasts, one promotion.")


def verify(seed):
    root = run_dir(seed)
    m = read(root/"frozen_manifest.json")
    check(m == read(root/"preview_manifest.json") and read(root/"progress.json")["state"]=="completed","incomplete")
    check(m["extra"]["seed"] == seed and m["arms"]==[ARM], "incorrect run")
    _, refs = pilot.controls(pilot.labels(seed))
    check(refs == m["extra"]["archived_controls"],"archived control changed")
    tasks = {t["record_key"]: t for t in m["tasks"]}
    rows = list(p.read_jsonl(root/"episodes.jsonl"))
    requests = list(p.read_jsonl(root/"requests.jsonl"))
    check(len(rows)==len(tasks)==2 and {r["record_key"] for r in rows}==set(tasks),"windows")
    check(len(requests)<=pilot.MAX_REQUESTS and all(q["record_key"] in tasks for q in requests),"requests")
    verified = [verify_window(root,tasks[r["record_key"]],r,m) for r in rows]
    p.save_snapshot(root/"verified.json",dict(manifest_sha256=sha256_file(root/"frozen_manifest.json"),runs=verified))
    print(seed,sum(r["n"] for r in verified),"native decisions verified.")


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--seed",choices=pilot.SEEDS,default="s05")
    g = args.add_mutually_exclusive_group()
    g.add_argument("--live",action="store_true")
    g.add_argument("--verify",action="store_true")
    opts = args.parse_args()
    if opts.verify:
        return verify(opts.seed)
    root = run_dir(opts.seed)
    if (root/"progress.json").exists() and read(root/"progress.json")["state"]=="completed":
        print("Already complete.")
        return
    data = plan(opts.seed)
    return (pilot.execute if opts.live else preview)(root,*data)


if __name__=="__main__":
    raise SystemExit(main())
