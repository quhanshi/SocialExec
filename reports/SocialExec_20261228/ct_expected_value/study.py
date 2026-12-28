"""Initial value extension and conditional decisions, on a separate receipt journal."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from copy import deepcopy
from pathlib import Path
import argparse
import json

from socialrsi.experiments.socialexec_main import action_comparison as ac, author, native, budget
from socialrsi.experiments.socialexec_main.policy import Policy
from socialrsi.experiments.socialexec_main.runtime.versions import Workspace
from socialrsi.experiments.socialexec_loop import ledger, gateway
from ..ct_compare import study as previous, reconcile, decide
from ..ct_compare.inputs import cohort, old
from ..shadow import runner
from .offline import HERE, legacy

ROOT=Path("runs/socialexec_ct_value_20261228")
ARMS=("branches","expected_value")
TAGS=("primary","scope","primary_repeat","scope_repeat")
load,save,require,dump,sha=previous.load,native.save,native.require,native.dump,native.sha


class Meter(previous.Meter):
    site=ROOT/"paid"
    groups=("valuation",*ARMS)
    protocol="visible-expected-value-1"
    ceiling_usd=0  # Live launches must explicitly identify the authorized cap.

    @staticmethod
    def bind_account(db):
        acct=previous.Meter.bind_account(db)
        with closing(ledger.open_db(previous.Meter.site,True)) as prior:
            require(runner.pinned(prior,"closed") and runner.pinned(prior,"account")==ledger.binding(acct),
                    "prior study must be sealed on this account")
        return acct


def base_files():
    files=native.read(previous.ROOT/"workspace0")
    require(sha(dump(files))==load(previous.ROOT/"checks.json")["version"],"frozen program drift")
    return files


def generate(live,attempt):
    base=base_files()
    if attempt>=2:
        # Preserve the original return including all unknowns. Only the method
        # name changes so that the additional scenario can delegate to it.
        base=native.read(ROOT/"workspace1")
        require(base["rules.py"].count("def value_branches(")==1,"missing base branches")
        base["rules.py"]=base["rules.py"].replace("def value_branches(","def raw_branches(")
    issue=load(ROOT/f"issue{attempt-1}.json") if attempt else None
    with runner.client(live,Meter) as ask:
        files=author.value_workspace("ct",base,ask,attempt=attempt,feedback=issue)
    for k,text in files.items():
        save(ROOT/f"workspace{attempt}"/k,text)
    if not live:
        save(HERE/f"generated_method_{attempt}.txt",files["rules.py"][len(base["rules.py"]):])
    print("workspace",sha(dump(files)),"bytes",sum(len(x.encode()) for x in files.values()))


# Mechanical adapter for the archived incomplete reports, used only in the offline test.
# It adds no estimates and is never given to the decision model.
PARTIAL="""def value_branches(self,c,move):
    out = self.evaluate_action(c,move)['outcomes']
    p = self.forecast(c,move) if len(out)>1 else 1.0
    branches = [dict(out[0],p=p,terminal=True,continuation=0)]
    if len(out)>1:
        branches.append(dict(out[1],p=1-p,terminal=False,continuation=None))
    return dict(branches=branches,assumptions='Historical conditional values unavailable.')
"""


def messages(packet,arm,issue=None):
    require(arm in ARMS,"wrong arm")
    message=decide.messages(packet,"computed",issue)
    message[0]["content"]+=("\n"+ac.VALUE_GUIDE+
        " Branch indices start at zero. hypothetical_only fills unknown continuation in one speculative "
        "scenario. Any if_assumed figures apply only to that scenario. Neither is an observation.")
    if arm=="branches":
        data=json.loads(message[1]["content"])
        del data["comparison"]["valuation"]
        message=author.messages(message[0]["content"],data)
    return message


def check_isolation(packet):
    a,b=[messages(packet,arm) for arm in ARMS]
    require(a[0]==b[0],"different instructions")
    plain,extra=[json.loads(m[1]["content"]) for m in (a,b)]
    extra["comparison"].pop("valuation")
    require(plain==extra and set(plain)=={"view","history","program","draft","comparison"},
            "the only difference must be the calculation")
    for m in a,b:
        gateway.wire(m,budget.TRIAL,byte_limit=budget.INPUT_BYTES)


def add_scenario(tag,k,scenario):
    """Preserve missing returns and put hypothetical values beside them in both arms."""
    folder=ROOT/"preflight1"
    base=load(folder/"packets"/tag/(k+".json"))
    require(sha(dump(base))==load(folder/"ready.json")["packets"][tag+"/"+k],"raw report drift")
    require(scenario["data"]==base["data"],"visible input drift")
    visible,hyp=base["evidence"],scenario["evidence"]
    filled=False
    for old_row,new_row in zip(visible["actions"],hyp["actions"],strict=True):
        require(old_row["move"]==new_row["move"],"reordered actions")
        estimates=[]
        for i,(b,c) in enumerate(zip(old_row["branches"],new_row["branches"],strict=True)):
            check=dict(b)
            if b["continuation"] is None:
                require(type(c["continuation"]) in (int,float),"expected a numeric scenario")
                check["continuation"]=c["continuation"]
                estimates.append(dict(branch=i,continuation=c["continuation"]))
            require(check==c,"scenario changed a known branch field")
        if estimates:
            filled=True
            old_row["hypothetical_only"]=dict(assumptions=new_row["branch_assumptions"],
                                              estimates=estimates)
    if filled:
        visible["valuation"]["if_assumed"]={key:v for key,v in hyp["valuation"].items() if key!="legend"}
    visible["version"]=hyp["version"]
    check_isolation(base)
    return base


def prepare_one(k,packet,policy,files,partial):
    visible=packet["data"]
    obs=dict(state=visible["view"],history=visible["history"])
    require(sha(dump(obs))==old("program",k)["turns"][0]["visible_sha"],"unmatched state")
    expected=packet["evidence"]
    actions=[a["move"] for a in expected["actions"]]
    require(policy.propose(obs["state"],obs)==visible["program"],"changed suggestion")
    ws=Workspace("ct",files,{},comparison="expected_value")
    try:
        panel=ws.tool(dict(tool="CompareActions",actions=actions),policy,obs["state"],obs,[])
    finally:
        ws.close()
    core=deepcopy(panel)
    core.pop("valuation")
    core["version"]=expected["version"]
    for row in core["actions"]:
        branches=row.pop("branches")
        row.pop("branch_assumptions")
        if partial:
            require(branches==legacy(row),"historical projection drift")
        else:
            ref=row["outcomes"][0]
            b=branches[0]
            # Check public calculable facts only, never branch frequencies or realized payoffs.
            require(b["terminal"] and b["gain"]==ref["gain"] and b["cost"]==ref["cost"],
                    "first branch must match immediate public gain and cost")
            if len(row["outcomes"])==1:
                require(len(branches)==1 and b["p"]==1,"certain outcome drift")
            else:
                require(isinstance(b["p"],(int,float)) and abs(b["p"]-row["forecast"])<1e-9,
                        "forecast drift")
    require(core==expected,"earlier facts changed")
    result=dict(data=visible,evidence=panel)
    check_isolation(result)
    return result


def prepare(workers,attempt,partial=False):
    if partial:
        files=ac.extend(base_files(),dump({"method":PARTIAL}),method_name="value_branches")
    else:
        files=native.read(ROOT/f"workspace{attempt}")
    def chunk(items):
        with Policy("ct",files) as policy:
            policy.selftest()
            return {(tag,k):prepare_one(k,packet,policy,files,partial) for tag,k,packet in items}
    jobs=[(t,k,p) for t in ("primary","scope") for k,p in cohort(t).items()]
    with ThreadPoolExecutor(workers) as pool:
        out={k:v for block in pool.map(chunk,[jobs[i::workers] for i in range(workers)]) for k,v in block.items()}
    for t,size in (("primary",67),("scope",16)):
        vals=[r["evidence"]["valuation"] for (tag,k),r in out.items() if tag==t]
        require(len(vals)==size,"coverage drift")
        print(t,"packets",len(vals),"actions",sum(len(p["values"]) for p in vals),
              "points",sum(x["expected"] is not None for p in vals for x in p["values"]),
              "thresholds",sum(bool(p["thresholds"]) for p in vals),flush=True)
    if not partial:
        target=ROOT/f"preflight{attempt}" if attempt<2 else ROOT
        if attempt>=2:
            out={(t,k):add_scenario(t,k,v) for (t,k),v in out.items()}
        for (tag,k),packet in out.items():
            save(target/"packets"/tag/(k+".json"),packet)
        save(target/"ready.json",dict(version=sha(dump(files)),attempt=attempt,
            packets={t+"/"+k:sha(dump(v)) for (t,k),v in out.items()}))


def packets(tag):
    require(tag in TAGS,"unexpected sample")
    tag=tag.removesuffix("_repeat")
    ready=load(ROOT/"ready.json")
    pins=ready["packets"]
    require(ready["attempt"]>=2 and ready["version"]==sha(dump(native.read(ROOT/f"workspace{ready['attempt']}"))),
            "active workspace drift")
    cases={k:load(ROOT/"packets"/tag/(k+".json")) for k in cohort(tag)}
    require(len(cases)==(67 if tag=="primary" else 16),"wrong coverage")
    for k,packet in cases.items():
        require(pins[tag+"/"+k]==sha(dump(packet)),"packet changed")
        check_isolation(packet)
    return cases


def decisions(args):
    panels=packets(args.tag)
    # Counterbalance launch order across adjacent conditions.
    repeat=args.tag.endswith("_repeat")
    order=args.arms[::-1] if repeat else args.arms
    jobs=[(k,a) for i,k in enumerate(sorted(panels)) for a in (order if i%2==0 else order[::-1])]
    if repeat:
        # Compare hashes locally, without adding a repeat identifier to any model prompt.
        for k,arm in jobs:
            prev=load(ROOT/"choices"/args.tag.removesuffix("_repeat")/arm/(k+".json"))
            require(prev["input_sha"]==sha(dump(panels[k])) and
                    prev["attempts"][0]["prompt"]==sha(dump(messages(panels[k],arm))),"repeat input drift")
    def mock(label,turn,msg):
        return dump(dict(move="run",prediction=None,basis="smoke test"))
    with nullcontext(mock) if args.task=="smoke" else runner.client(args.task=="play",Meter) as ask:
        def work(job):
            k,arm=job
            path=ROOT/"choices"/args.tag/arm/(k+".json")
            packet=panels[k]
            if args.task=="play" and path.exists():
                require(load(path)["input_sha"]==sha(dump(packet)),"earlier input changed")
                return
            result=decide.one(ask,args.tag,arm,k,packet,build=messages)
            if args.task=="verify":
                require(result==load(path),"replay mismatch")
            elif args.task=="play":
                save(path,result)
        runner.run(jobs,work,args.workers)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("task",choices=("author","verify-author","prepare","partial","smoke","play","verify",
                                  "reconcile","close","recover"))
    p.add_argument("--tag",choices=TAGS,default="primary")
    p.add_argument("--arms",nargs="+",choices=ARMS,default=list(ARMS))
    p.add_argument("--attempt",type=int,default=0)
    p.add_argument("--workers",type=int,choices=range(1,17),default=4)
    p.add_argument("--cap",type=float,default=0)
    args=p.parse_args()
    if args.task in ("author","play","reconcile","recover","close"):
        require(0<args.cap<=3,"specify the authorized study ceiling")
        Meter.ceiling_usd=args.cap
    if args.task in ("author","verify-author"):
        generate(args.task=="author",args.attempt)
    elif args.task in ("prepare","partial"):
        prepare(args.workers,args.attempt,args.task=="partial")
    elif args.task in ("smoke","play","verify"):
        decisions(args)
    elif args.task=="reconcile":
        reconcile.main(Meter)
    else:
        runner.account(args.task,Meter)
