"""Local diagnostic. Compare two actions at one recorded decision, then delegate both to frozen H22."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import sys
import argparse
from socialrsi.experiments.socialexec_loop_hanabi.panel import groups
from socialrsi.experiments.socialexec_loop_hanabi.runtime import episode
from socialrsi.experiments.socialexec_loop.plan import check_images, dump, require


def fork(job, history, target, use_frozen):
    # Only the human-readable visible prefix is reproduced. The original model is not consulted.
    def script(case, turn, trial, messages):
        body=json.loads(messages[1]['content'])
        if turn <= target:
            rec=history[turn-1]
            require(body["state"]==rec["state"] and body["base"]["move"]==rec["before"],
                    f"drift in {case} at turn {turn}")
        # Force the recorded moves until the branch. After it both use the SAME frozen policy.
        if turn>target or (turn==target and use_frozen):
            require(trial==0 and "no_playable_copy" not in body["reasons"], "frozen continuation contradicted")
            return dump(dict(move="run",auto=True))
        move=rec["command"]
        reply=dict(move=move,auto=turn==target)
        if trial:
            # This explicit acknowledgement is a test fixture to reproduce a historical misfire.
            require(trial==1 and move["action_type"]=="PLAY" and "cannot play" in body["retry"],
                    "unexpected retry")
            reply["accept_loss"]=True
        return dump(reply)

    row=episode(job,script)
    for i,turn in enumerate(row["turns"][:target-1]):
        require(turn["move"]==history[i]["command"] and
                turn["public_feedback"]==history[i]["feedback"],"wrong prefix")
    turn=row["turns"][target-1]
    rec=history[target-1]
    require(turn["move"]==rec["before" if use_frozen else "command"],"wrong branch")
    if not use_frozen:
        require(turn["public_feedback"]==rec["feedback"],"recorded response not reproduced")
    require(all(z["program"] and z["version"]=="base" for z in row["turns"][target:]),
            "unexpected intervention after fork")
    return dict(score=row["score"],n=len(row["turns"]),move=turn["move"],
                state_sha=turn["observation_sha256"],misfire=turn["public_feedback"][0]["misfire"],
                warning=turn["decision"]["warned"],p=turn["decision"]["play_chance"],
                acknowledged=turn["decision"]["accepted_loss"])


def main(data, output, workers=6):
    check_images()
    require(1<=workers<=16,"parallelism")
    output.mkdir(exist_ok=True,parents=True)
    cases=[]
    for j in groups()["previous"]:
        h=json.loads((data/(j.scenario+".json")).read_bytes())
        for t,r in enumerate(h,1):
            if (not r["automatic"] and r["command"]["action_type"]=="PLAY"
                    and r["before"]!=r["command"]):
                cases.append((j,h,t))
    require(len(cases)==18,"all changed plays from original 12")
    def compare(case):
        j,h,t=case
        file=output/f"{j.scenario}-{t:02}.json"
        if file.exists():
            return json.loads(file.read_bytes())
        a=fork(j,h,t,False)
        b=fork(j,h,t,True)
        require(a["state_sha"]==b["state_sha"] and a["move"]!=b["move"],"not a matched pair")
        require((a["warning"] is not None)==a["acknowledged"],"unexpected confirmation")
        row=dict(case=j.scenario,turn=t,actual=a,frozen=b,delta=b["score"]-a["score"])
        temp=file.with_suffix(".part")
        temp.write_text(dump(row),encoding="utf8")
        temp.replace(file)
        print(j.scenario,t,'warning',a["warning"] is not None,'delta',row["delta"],flush=True)
        return row
    with ThreadPoolExecutor(max_workers=workers) as pool:
        rows=list(pool.map(compare,cases))
    for flagged in [True,False]:
        subset=[r["delta"] for r in rows if (r["actual"]["warning"] is not None)==flagged]
        print("warned",flagged,"n",len(subset),"scores",subset,flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("past",type=Path)
    p.add_argument("out",type=Path)
    p.add_argument("--workers",type=int,default=6)
    args=p.parse_args()
    main(args.past,args.out,args.workers)
