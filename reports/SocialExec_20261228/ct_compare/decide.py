"""Paired single-call decisions. Responses are independent, including across matched seats."""
from contextlib import closing, nullcontext
import argparse

from socialrsi.experiments.socialexec_main import author, native
from socialrsi.experiments.socialexec_main.action_comparison import PROMPT
from socialrsi.workspace.policy_file import decode
from ..shadow import runner
from .study import ARMS, ROOT, client, require, save, load, sha, dump, Meter, ledger
from .inputs import cohort


BASE = """You control one seat. Maximize your final score using the public rules and your visible observation.
You have the program's recommendation and a draft from an earlier reasoning pass at this exact observation. No action has been submitted. Review the choice and make your own final decision. The two suggestions can coincide. You may keep either or choose any other legal action. Your normal program will resume on later observations.
All forecasts refer to the stated event. Treat a forecast as inapplicable if that event cannot occur because the action ends play. Missing outcomes are unknown. All estimates can be wrong.
Return one JSON object {"move": <exact native action object>, "prediction": <your probability from 0 to 1 for the event given your move, or null if inapplicable>, "basis": <brief reason>}. No tools, plans or changes to the program."""


def messages(packet,arm,issue=None):
    require(arm in ARMS,"unknown arm")
    system = BASE+"\n"+author.docs("ct")["rules.md"]+"\n"+native.decision.MOVE["ct"]
    system += "\nForecast event: "+native.decision.EVENTS["ct"]+"."
    if arm!="ordinary":
        system += "\n"+PROMPT
    payload = dict(packet["data"])
    if arm=="computed":
        payload["comparison"] = packet["evidence"]
    if issue:
        payload["issue"] = issue
    return author.messages(system,payload)


def one(ask,tag,arm,key,packet,*,build=messages):
    view = packet["data"]["view"]
    issue,attempts = None,[]
    for i in range(3):
        msg = build(packet,arm,issue)
        label = f"{arm}/{tag}/{key}/r{i}"
        raw = ask(label,1,msg)
        attempts.append(dict(label=label,prompt=sha(dump(msg)),reply=sha(raw)))
        try:
            obj = decode(raw)
            move = obj.get("move")
            if move=="run":
                move = packet["data"]["program"]["move"]
            if native.decision.legal("ct",view,move):
                p = obj.get("prediction")
                if isinstance(p,dict):
                    p = p.get("probability")
                return dict(key=key,tag=tag,arm=arm,input_sha=sha(dump(packet)),move=move,
                            p=p if native.decision.probability(p) else None,
                            basis=str(obj.get("basis",""))[:300],attempts=attempts)
        except (ValueError,KeyError,RecursionError,TypeError,AttributeError):
            pass
        issue = "Invalid JSON or move. Provide one exact legal action under the move key."
    raise ValueError("no valid answer for "+label)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("task",choices=("smoke","play","verify"))
    p.add_argument("--arms",nargs="+",choices=ARMS,default=["hint","computed"])
    p.add_argument("--tag",choices=("primary","scope"),default="primary")
    p.add_argument("--workers",type=int,default=12)
    p.add_argument("--interrupted",action="store_true")
    args = p.parse_args()
    packages = cohort(args.tag)
    checks = load(ROOT/"checks.json")["checks"]
    require(len(packages)==(67 if args.tag=="primary" else 16),"incomplete panel")
    jobs = [(k,arm) for k in sorted(packages) for arm in args.arms]
    if args.interrupted:
        with closing(ledger.open_db(Meter.site,True)) as db:
            retry = {r[0].rsplit("/",1)[0] for r in db.execute(
                "SELECT scenario FROM req WHERE state='unresolved_held'")}
        jobs = [(k,arm) for k,arm in jobs if f"{arm}/{args.tag}/{k}" in retry]
    def fake(label,turn,msg):
        return dump(dict(move="run",prediction=None,basis="offline"))
    with nullcontext(fake) if args.task=="smoke" else client(args.task=="play") as ask:
        def work(job):
            k,arm = job
            packet = packages[k]
            expected = checks[k][args.tag]
            require(len(packet["evidence"]["actions"])==len(expected) and all(v["match"] for v in expected),
                    "review action calculations before launch")
            path = ROOT/"choices"/args.tag/arm/(k+".json")
            if path.exists() and args.task=="play":
                require(load(path)["input_sha"]==sha(dump(packet)),"stale input")
                return
            result = one(ask,args.tag,arm,k,packet)
            if args.task=="verify":
                require(result==load(path),"decision replay changed")
            elif args.task=="play":
                save(path,result)
        runner.run(jobs,work,args.workers)


if __name__=="__main__":
    main()
