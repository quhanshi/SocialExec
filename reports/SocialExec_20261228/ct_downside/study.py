"""Blinded, paired one-step reviews. A single journal covers all new requests."""
import argparse
from contextlib import closing, nullcontext
from decimal import Decimal
import json
from socialrsi.workspace.policy_file import decode
from socialrsi.experiments.socialexec_loop import ledger, gateway
from socialrsi.experiments.socialexec_main import author, budget
from ..shadow import runner
from ..ct_compare import reconcile
from .inputs import ROOT, TAGS, ARMS, native, prior, initial_cases, read, load, save, sha, dump, require


class Meter(prior.Meter):
    site=ROOT/"paid"
    groups=("initial",*ARMS)
    protocol="ct-failure-review-1"
    ceiling_usd=1.38

    @staticmethod
    def bind_account(db):
        account=prior.Meter.bind_account(db)
        with closing(ledger.open_db(prior.Meter.site,True)) as previous:
            require(runner.pinned(previous,"closed") and runner.pinned(previous,"account")==ledger.binding(account),
                    "last journal not closed on this account")
            prior_cost=Decimal(runner.pinned(previous,"provider_delta")["usd"])
            require(prior_cost+Decimal(str(Meter.ceiling_usd))<=3,"combined ceiling")
            ledger.pin(db,"carried_from",str(prior_cost))
        return account


TASK=author.docs("ct")["rules.md"]+"\n"+native.decision.MOVE["ct"]+"\nForecast event: "+native.decision.EVENTS["ct"]+"."
REVIEW="""Maximize your final score. You have an unsubmitted draft and the program's original suggestion. Pick one of the two as the final action. Both remain available. Review the visible evidence, possible replies and what can actually be recovered afterward. The normal program resumes at the next decision.
Each candidate's p is its own author's estimate. A certain outcome has p=1 and failure_net=null. For uncertain outcomes, success_net and failure_net are net returns under a scenario where a failed attempt leaves no recovery. These figures exclude sunk costs. You may disagree with either forecast or this scenario. Use the same objective for both choices.
Return a JSON object {"choice":"program" or "draft","prediction":your updated probability given the chosen move, or null if the forecast event does not apply,"basis":"brief visible evidence for this decision"}. Do not invent a third action."""
INITIAL="""Maximize your final score using the public rules, your own observations and the program's fallible advice. No move has been submitted. Use the suggested move or any other legal move. Your normal program resumes on later decisions.
Return one JSON object {"move":<exact native action>,"prediction":<your probability of the stated event given your move, or null if inapplicable>,"basis":"brief visible evidence"}. No tools."""


def messages(packet,arm,issue=None):
    if arm=="initial":
        require(set(packet)=={"view","history","program"},"unexpected initial data")
        body=dict(packet)
        system=INITIAL
    else:
        require(arm in ARMS and packet["status"]=="review","not a review")
        body=dict(packet["request"])
        require(set(body)=={"view","history","program","draft"},"unexpected review data")
        for name in ("program","draft"):
            require(set(body[name])=={"move","p","event","success_net","failure_net"},"invalid evidence")
        if arm=="threshold":
            body["no_recovery_calculation"]=dict(reference="program",alternative="draft",**packet["comparison"])
        system=REVIEW
    if issue:
        body["issue"]=issue
    msg=author.messages(system+"\n"+TASK,body)
    gateway.wire(msg,budget.TRIAL,byte_limit=budget.INPUT_BYTES)
    return msg


def one(ask,tag,key,arm,packet):
    req=packet if arm=="initial" else packet["request"]
    attempts=[]
    issue=None
    for i in range(3):
        label=f"{arm}/{tag}/{key}/r{i}"
        msg=messages(packet,arm,issue)
        raw=ask(label,1,msg)
        attempts.append(dict(label=label,prompt=sha(dump(msg)),reply=sha(raw)))
        try:
            answer=decode(raw)
            if arm=="initial":
                move=answer["move"]
                if move=="run":
                    move=req["program"]["move"]
                choice="program" if move==req["program"]["move"] else "draft"
            else:
                choice=answer["choice"]
                if choice not in ("program","draft"):
                    raise ValueError("invalid candidate")
                move=req[choice]["move"]
            if not native.decision.legal("ct",req["view"],move):
                raise ValueError("invalid move")
            p=answer.get("prediction")
            if isinstance(p,dict):
                p=p.get("probability")
            if not native.decision.probability(p):
                p=None
            if move.get("action")=="propose" and p is None:
                raise ValueError("forecast required for proposal")
            if move.get("action")!="propose":
                p=None
            return dict(key=key,arm=arm,tag=tag,input_sha=sha(dump(packet)),move=move,choice=choice,p=p,
                        basis=str(answer.get("basis",""))[:300],attempts=attempts)
        except (ValueError,TypeError,KeyError,AttributeError,RecursionError):
            issue=("Return a valid JSON object in the required format. Use a number in [0,1] for a proposal's prediction.")
    raise ValueError("no valid response "+label)


def jobs(stage):
    if stage=="initial":
        return [("fresh",k,"initial",v) for k,v in sorted(initial_cases().items())]
    tags=("fresh",) if stage=="fresh" else TAGS
    out=[]
    for t in tags:
        for k,p in sorted(read(t).items()):
            if p["status"]!="review":
                continue
            a,b=[messages(p,arm) for arm in ARMS]
            left,right=[json.loads(m[1]["content"]) for m in (a,b)]
            right.pop("no_recovery_calculation")
            require(a[0]==b[0] and left==right,"review arms differ beyond calculation")
            order=ARMS if (len(out)//2)%2==0 else ARMS[::-1]
            out.extend((t,k,arm,p) for arm in order)
    if stage=="archive":
        require(len(out)==76,"missing historical decisions")
    return out


def route(t,k,arm):
    folder=ROOT/"initial" if arm=="initial" else ROOT/"reviews"/t/arm
    return folder/(k+".json")


def run(args):
    tasks=jobs(args.stage)
    print(args.stage,"tasks",len(tasks),flush=True)
    def fake(label,turn,msg):
        return dump(dict(choice="program",move="run",prediction=.5,basis="offline"))
    if not tasks:
        return
    with nullcontext(fake) if args.task=="smoke" else runner.client(args.task=="play",Meter) as ask:
        def work(job):
            t,k,arm,p=job
            path=route(t,k,arm)
            if args.task=="play" and path.exists():
                require(load(path)["input_sha"]==sha(dump(p)),"stale input")
                return
            answer=one(ask,t,k,arm,p)
            if args.task=="verify":
                require(load(path)==answer,"changed decision")
            elif args.task=="play":
                save(path,answer)
        runner.run(tasks,work,args.workers)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("task",choices=("play","smoke","verify","reconcile","recover","close"))
    parser.add_argument("--stage",choices=("archive","initial","fresh"),default="archive")
    parser.add_argument("--workers",type=int,default=6,choices=range(1,7))
    parser.add_argument("--cap",type=float,default=0)
    args=parser.parse_args()
    if args.task not in ("smoke","verify"):
        require(args.cap==Meter.ceiling_usd,"must specify the approved ceiling")
    if args.task in ("play","verify","smoke"):
        run(args)
    elif args.task=="reconcile":
        reconcile.main(Meter)
    else:
        runner.account(args.task,Meter)
