"""Native paired branches for P40. Intervene once, then keep one model-written rule per branch."""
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
from .run import HERE, ROOT, ARM, check, p, read, run_dir, sha256_file

PINS={
    "WSLS":"35c21911280d5bc525dcfa5cbb7ff5e2c195e66fb5c6db7f6b79465a0fe4bd46",
    "ToM2":"74c01ae2cad9af73aca865bbecefd13c83b763fe9f13249d4b1928e05b0b9fa5",
}
SEAT="seeker"
# These are the disagreements with an explicit trial (including the promoted one),
# plus the fixed-opponent override matching the model's stated candidate.
PIVOTS=(("ToM2",13),("ToM2",14),("ToM2",15),("WSLS",14))


def inputs(opp,turn,side):
    root=run_dir("s05")
    m=read(root/"frozen_manifest.json")
    check(read(root/"verified.json")["manifest_sha256"]==sha256_file(root/"frozen_manifest.json")
          and m["docker_image_id"]==IMAGE,"run")
    file,=[f for f in (root/"transcripts").glob("*.json") if sha256_file(f)==PINS[opp]]
    trace=read(file)
    check(trace["other_roles"]==opp,"role")
    meta=m["extra"]["cases"][trace["case"]]
    key=meta["source_key"]
    base=ROOT/"runs/rhs/rhs_acc1c2_screen_p2"
    task,=[x for x in read(base/"frozen_manifest.json")["tasks"] if x["record_key"]==key]
    original=base/"transcripts"/(sha256(key.encode()).hexdigest()[:20]+".json")
    check(sha256_file(original)==meta["trace_sha256"],"source identity")
    turns=trace["turns"]
    pivot=turns[turn-13]
    events=pivot["audit"]["bash_audit"]
    active=next(e["forecast"] for e in events if e.get("forecast"))
    other=next((e["trial_forecast"] for e in events if e.get("trial_forecast")),None)
    if opp=="ToM2":
        check(other and active["value"]!=other["value"],"competing programs")
        logged=active if side=="initial" else other
        rule=logged["primary"]
    else:
        check(not other and active["primary"]=="alt","fixed opponent")
        logged=active
        rule=active["primary"] if side=="initial" else "opposite_my_last"
        check(active["candidates"]["opposite_my_last"]["value"]!=active["value"],"candidate conflict")
    # At t15 the promotion removed the old file. Recover the matching already-seen version.
    program=next(f for t in turns[:turn-12] for f in t["files"].values() if f["sha256"]==logged["version"])
    check(not program["clipped"] and sha256(program["text"].encode()).hexdigest()==logged["version"],"program")
    return task,read(original)["events"][:12],turns,meta,m["shell_workspaces"][ARM],program,rule,logged


def simulate(item):
    opp,pivot,side=item
    task,history,turns,meta,guest,program,rule,expected=inputs(*item)
    ws=ShellWorkspace(episode="branch",seat=SEAT,backend=ShellBackend(image=IMAGE),**workspace_options(ARM))
    check(ws.manifest()==guest,"guest revision")
    ws.forecast_benchmark="rhs"
    prior,rows=[],[]
    with p.replay(task,history,prior_views=prior) as (adapter,state):
        check(len(prior)==12 and p._digest(prior)==meta["prior_views_sha256"],"prefix")
        for view in prior:
            ws.begin_turn(**view)
        for n,t in enumerate(turns,13):
            h=p._digest(asdict(adapter.seat_view(state,SEAT)))
            same=h==t["visible_sha256"]
            check(same or n>pivot,"changed before pivot")
            proj=p._trial_projection(adapter,state,SEAT,n)
            check(len(proj["public_moves"])==n-1,"only past moves")
            ws.begin_turn(**proj)
            if n<pivot:
                a,err,_=adapter.parse_action(state,SEAT,t["submitted"])
                check(a is not None,err)
                check(p.branch(adapter,state,a)==t["outcome"],"observed prefix")
                continue
            ws.files[unified.AUTO]=program["text"].encode()
            ws.dispatch("bash",{"command":unified.RUN_CHECK},scheduled=True)
            e=ws.audit[-1]
            check(unified._complete(e) and not e["stderr"],"script failure")
            e["result_delivered"]=True
            f=feedback.commit([e],ws.files)
            check(f and f["cursor"]==n-1 and f["version"]==program["sha256"],"prediction identity")
            if n==pivot:
                check(f["candidates"]==expected["candidates"] and f["primary"]==expected["primary"],
                      "initial prediction does not reproduce")
            choice=f["candidates"][rule]["value"]
            a,err,_=adapter.parse_action(state,SEAT,json.dumps(dict(action=choice)))
            check(a is not None,err)
            out=p.branch(adapter,state,a)
            old=t["outcome"]
            check(not same or old["opponent_choice"]==out["opponent_choice"],"simultaneous decision")
            check(out["payoff"]==(1 if choice==out["opponent_choice"] else -1),"payoff")
            rows.append(dict(seed="s05",opponent=opp,pivot=pivot,side=side,turn=n,rule=rule,
                             version=f["version"],view=h,same_view=int(same),choice=choice,
                             target=out["opponent_choice"],hit=int(out["payoff"]==1),
                             actual_choice=old["choice"],actual_target=old["opponent_choice"],
                             actual_hit=int(old["payoff"]==1)))
    return rows


def main():
    jobs=[(o,n,side) for o,n in PIVOTS for side in ("initial","alternative")]
    with ThreadPoolExecutor(max_workers=2) as pool:
        blocks=list(pool.map(simulate,jobs))
    rows=[r for block in blocks for r in block]
    cases=[]
    for left,right in zip(blocks[::2],blocks[1::2],strict=True):
        a,b=left[0],right[0]
        check(a["view"]==b["view"] and a["target"]==b["target"] and a["choice"]!=b["choice"],
              "not a simultaneous disagreement")
        case=dict(seed="s05",opponent=a["opponent"],pivot=a["pivot"],n=len(left),
                  actual_hits=sum(r["actual_hit"] for r in left),actual_first=a["actual_choice"])
        for block in (left,right):
            tag=block[0]["side"]
            case[tag+"_rule"]=block[0]["rule"]
            case[tag+"_hits"]=sum(x["hit"] for x in block)
            case[tag+"_first"]=block[0]["choice"]
            case[tag+"_reply_changes"]=sum(x["target"]!=x["actual_target"] for x in block)
        cases.append(case)
        print(case)
    check(len(rows)==24 and len(cases)==4,"coverage")
    csv_report(HERE/"branches.csv",rows)
    csv_report(HERE/"branch_cases.csv",cases)


if __name__=="__main__":
    main()
