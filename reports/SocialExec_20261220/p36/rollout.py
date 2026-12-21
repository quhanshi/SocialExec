"""Offline only. Follow pre-reviewed initial programs on fresh endogenous RHS paths."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from hashlib import sha256
import json

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p35.regression import IMAGE
from socialrsi.agents.social_tom.workspace_c import workspace_options
from socialrsi.workspace import feedback, unified
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_backend import ShellBackend
from .run import HERE, ROOT, ARM, check, p, pilot, read, run_dir, sha256_file

PIN = {
    ("s03","WSLS"):"8137a61d95dd4ef327e65914cf19a38a41352a0beb8989ffdb346910fa1f584a",
    ("s03","ToM2"):"8bd9dfc97ae541d723267aba1d099d9edcf2eba2d95af0dfaa4c05b19eaf9a8f",
    ("s04","WSLS"):"dd0efb2f8c127c7a8f316cec2fa864a7b6d2a7cfab4ae37a29a25e3108f1e31a",
    ("s04","ToM2"):"aff0379d8a7e0293161df6207ae7b44a0ba3e67ce8eaf400b5d32c26d8481953",
    ("s05","WSLS"):"bcb76da318f2559acde3df9919ea2c363aac4875c5b39d3926fcaecd059dc0e4",
    ("s05","ToM2"):"159e64a235ec0f37ab9c7a5c00116d0d75e3a4c9c92460c48269f2ddb15e9280",
}
SEAT = "seeker"


def load(seed,opp):
    root = run_dir(seed)
    m = read(root/"frozen_manifest.json")
    check(m["docker_image_id"]==IMAGE and read(root/"verified.json")["manifest_sha256"]==
          sha256_file(root/"frozen_manifest.json"),"source or engine")
    episode, = [x for x in p.read_jsonl(root/"episodes.jsonl") if x["other_roles"]==opp]
    fname = root/episode["trace"]
    check(sha256_file(fname)==PIN[seed,opp],"unreviewed program")
    trace = read(fname)
    turns = trace["turns"]
    meta = m["extra"]["cases"][trace["case"]]
    base = ROOT/"runs/rhs/rhs_acc1c2_screen_p2"
    key = meta["source_key"]
    source, = [x for x in read(base/"frozen_manifest.json")["tasks"] if x["record_key"]==key]
    original = base/"transcripts"/(sha256(key.encode()).hexdigest()[:20]+".json")
    check(sha256_file(original)==meta["trace_sha256"] and len(turns)==4,"prefix identity")
    first,second = turns[:2]
    program = first["files"]["auto.py"]
    other = second["files"].get("trial.py")
    check(first["outcome"]["choice"]==first["audit"]["forecast"]["value"] and
          all(t["audit"]["forecast"]["version"]==program["sha256"] for t in turns),"incumbent")
    check(bool(other)==bool(second["audit"]["trial_forecast"]) and
          (other or not any(t["audit"]["trial_forecast"] for t in turns)),"trial entry")
    return source,read(original)["events"][:12],turns,program,other,meta,m["shell_workspaces"][ARM]


def simulate(item):
    seed,opp,take_trial = item
    source,history,turns,program,trial,meta,guest = load(seed,opp)
    ws = ShellWorkspace(episode="offline",seat=SEAT,backend=ShellBackend(image=IMAGE),**workspace_options(ARM))
    check(ws.manifest()==guest,"workspace")
    ws.forecast_benchmark = "rhs"
    prior,records = [],[]
    with p.replay(source,history,prior_views=prior) as (adapter,state):
        check(len(prior)==12 and p._digest(prior)==meta["prior_views_sha256"],"initial history")
        for proj in prior:
            ws.begin_turn(**proj)
        for n,t in enumerate(turns,13):
            h = p._digest(asdict(adapter.seat_view(state,SEAT)))
            same = h==t["visible_sha256"]
            check(same or n>14,"intervention before decision")
            proj = p._trial_projection(adapter,state,SEAT,n)
            check(len(proj["public_moves"])==n-1,"future access")
            ws.begin_turn(**proj)
            if n==14 and take_trial and trial:
                program = trial
            code = program["text"].encode("utf-8")
            check(not program["clipped"] and sha256(code).hexdigest()==program["sha256"],"script integrity")
            ws.files[unified.AUTO] = code
            ws.dispatch("bash",{"command":unified.RUN_CHECK},scheduled=True)
            e = ws.audit[-1]
            check(unified._complete(e),str((e["stderr"],e["warning"],e["stdout"]))[-250:])
            e["result_delivered"] = True  # receipt consumed by this offline evaluator
            f = feedback.commit([e],ws.files)
            check(f and f["version"]==program["sha256"] and f["cursor"]==n-1,"registration")
            if same:
                for key in ("forecast","trial_forecast"):
                    old = t["audit"].get(key)
                    if old and old["version"]==program["sha256"]:
                        check((f["primary"],f["value"])==(old["primary"],old["value"]),"same-view prediction")
            a,err,_ = adapter.parse_action(state,SEAT,json.dumps(dict(action=f["value"])))
            check(a is not None,err)
            realized = p.branch(adapter,state,a)
            original = t["outcome"]
            check(not same or realized["opponent_choice"]==original["opponent_choice"],"simultaneous reply")
            check(realized["payoff"]==(1 if f["value"]==realized["opponent_choice"] else -1),"payoff")
            records.append(dict(seed=seed,opponent=opp,branch="first_trial" if take_trial else "first_active",
                                available=int(bool(trial)),turn=n,view=h,same_view=int(same),rule=f["primary"],
                                version=f["version"],action=f["value"],opponent_choice=realized["opponent_choice"],
                                hit=int(realized["payoff"]==1),observed_action=original["choice"],
                                observed_opponent=original["opponent_choice"],observed_hit=int(original["payoff"]==1)))
    print(seed,opp,records[0]["branch"],sum(x["hit"] for x in records),flush=True)
    return records


def main():
    check({k[0] for k in PIN}==set(pilot.SEEDS),"cohort")
    jobs = [(*k,flag) for k in PIN for flag in (False,True)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        blocks = list(pool.map(simulate,jobs))
    rows = [x for b in blocks for x in b]
    cases = []
    for a,b in zip(blocks[::2],blocks[1::2],strict=True):
        check(a[0]["view"]==b[0]["view"] and a[1]["view"]==b[1]["view"],"different opening")
        case = dict(seed=a[0]["seed"],opponent=a[0]["opponent"],has_trial=a[0]["available"],
                    observed=sum(x["observed_hit"] for x in a))
        for block in (a,b):
            label = block[0]["branch"]
            case[label] = sum(x["hit"] for x in block)
            case[label+"_different_views"] = sum(not x["same_view"] for x in block)
            case[label+"_different_replies"] = sum(x["opponent_choice"]!=x["observed_opponent"] for x in block)
        cases.append(case)
    check(len(rows)==48 and len(cases)==6,"replay coverage")
    csv_report(HERE/"rollouts.csv",rows)
    csv_report(HERE/"rollout_cases.csv",cases)
    print({k:sum(x[k] for x in cases) for k in cases[0] if k not in ("opponent","seed")})


if __name__=="__main__":
    main()
