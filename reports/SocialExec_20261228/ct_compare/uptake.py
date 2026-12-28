"""Optional selected-case check of voluntary tool use in the real controller."""
import argparse
import json
from contextlib import nullcontext
from socialrsi.experiments.socialexec_main import author, controller, native
from socialrsi.experiments.socialexec_main.policy import Policy
from .inputs import panel, cohort, old
from .study import ROOT, client, runner, require, sha, dump, load, save


def selected():
    packets = {k:p for k,p in cohort("primary").items() if p["data"]["program"]["move"]!=p["data"]["draft"]["move"]}
    require(len(packets)==13,"historical disagreement set changed")
    return packets


def play(key,case,packet,files,ask):
    """No previous draft in paid messages. Only the smoke test supplies scripted actions."""
    operations = []
    def call(turn,i,msg):
        payload = json.loads(msg[1]["content"])
        require(turn==1,"opening only")
        if i==0:
            require('"tool":"CompareActions"' in msg[0]["content"] and payload["available_tools"]==3,
                    "candidate evaluation unavailable at first choice")
            require("draft" not in payload and "comparison" not in payload and payload["operations"]==[]
                    and payload["program"]["move"]==packet["data"]["program"]["move"],"unexpected exposure")
        operations.extend(r for r in payload.get("operations",[]) if r.get("tool")=="CompareActions" and r not in operations)
        if ask is not None:
            return ask(f"tool/live/{key}/r{i}",turn,msg)
        if i==0:
            return dump(dict(tool="CompareActions",actions=[a["move"] for a in packet["evidence"]["actions"]]))
        require(i==1 and operations==[packet["evidence"]],"tool receipt changed")
        return dump(dict(move=packet["data"]["draft"]["move"],auto=True))

    with native.opening(case) as (env,state):
        obs = native.prompt.observation(env,state,case["evaluated_seat"],1)
    require(sha(dump(obs))==old("program",key)["turns"][0]["visible_sha"],"observation drift")
    agent = controller.SocialExec("ct", files, author.docs("ct"), call,
                                  options=controller.Options(comparison="compare_actions"))
    try:
        with Policy("ct", files, harness=agent.harness) as policy:
            pending = agent.decide(obs, obs["state"], policy, [])
            move, info = pending.move, pending.info
    finally:
        agent.close()
    require(info["reasons"]==["start"],"extra trigger")
    if ask is None:
        require(info["requests"]==2 and info["auto"] and info["version"]==info["version_before"] and
                move==packet["data"]["draft"]["move"] and info["program_p"]==packet["evidence"]["actions"][1]["forecast"],
                "submission did not preserve tool calculations")
    return dict(key=key,tag="live",arm="tool",input_sha=sha(dump(packet)),move=move,
                p=(info["prediction"] or {}).get("probability"),attempts=info["attempts"],
                receipts=operations,auto=info["auto"],changed_file=info["version"]!=info["version_before"])


def main():
    p=argparse.ArgumentParser()
    p.add_argument("task",choices=("smoke","play","verify"))
    p.add_argument("--workers",type=int,default=3)
    args=p.parse_args()
    cases,packets=panel(),selected()
    files = native.read(ROOT/"workspace0")
    require(sha(dump(files))==load(ROOT/"checks.json")["version"],"wrong program")
    with nullcontext(None) if args.task=="smoke" else client(args.task=="play") as ask:
        def work(key):
            packet=packets[key]
            path=ROOT/"choices/live/tool"/(key+".json")
            if args.task=="play" and path.exists():
                require(load(path)["input_sha"]==sha(dump(packet)),"different packet")
                return
            r=play(key,cases[key][0],packet,files,ask)
            if args.task=="play":
                save(path,r)
            elif args.task=="verify":
                require(r==load(path),"controller replay differs")
        runner.run(sorted(packets),work,args.workers)
    if args.task!="smoke":
        rows=[load(ROOT/"choices/live/tool"/(k+".json")) for k in packets]
        print("valid receipts",sum(bool(r["receipts"]) for r in rows),
              "consultations",sum(len(r["attempts"]) for r in rows),
              "file changes",sum(r["changed_file"] for r in rows),
              "delegated",sum(r["auto"] for r in rows))


if __name__=="__main__":
    main()
