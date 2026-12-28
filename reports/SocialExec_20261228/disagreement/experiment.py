"""Test a single extra handoff on matched native histories. The rest of the episode is frozen."""
import argparse
from contextlib import nullcontext
from pathlib import Path

from socialrsi.experiments.socialexec_main import batch, budget, controller, episode, native
from socialrsi.experiments.socialexec_main.revision import paired
from ..shadow import handoff, inputs, runner
from ..shadow.inputs import candidate, cases, dump, load, require, sha

ROOT = Path("runs/socialexec_disagreement_20261228")
HERE = Path(__file__).resolve().parent


def observed(key, old, index):
    start = load(inputs.ROOT/"prompted"/(key+".json"))
    require(start["first"]==index+1 and start["opening"]==old["opening"],"unmatched handoff")
    if not start["steps"][0]["observing_preview"]:
        return None
    path = old["turns"][:index]+start["steps"]
    cut = len(path)
    if path[-1]["observing_preview"]:
        extra = load(inputs.ROOT/"extended"/(key+".json"))
        require(extra["prefix"]==sha(dump(start)),"wrong follow-up")
        path += extra["steps"]
    return path, cut


def panel(items):
    """Eight observed disagreements. Add the first automatic disagreement per other opening."""
    jobs = [("observed",r["key"],int(r["turn"])) for r in native.rows(inputs.HERE/"observed_moves.csv")
            if r["different"]=="True" and r["review"]=="False"]
    seen = {items[k][1]["opening"] for _,k,_ in jobs}
    require(len(jobs)==8 and len(seen)==4,"unexpected natural cohort")
    for key,(_,old,index) in items.items():
        if old["opening"] in seen:
            continue
        trace = load(inputs.ROOT/"follow"/(key+".json"))["trace"]
        for r in trace:
            t = r["turn"]
            s = old["turns"][t-1]
            if (r["changed"] and t>index+1 and not s["reasons"] and not s["requests"] and
                    s["program"] and s["move"]==s["initial_suggestion"] and
                    all(x["version"]==old["turns"][0]["version"] for x in old["turns"][:t])):
                jobs.append(("replay",key,t))
                seen.add(old["opening"])
                break
    return jobs


class Fork(handoff.Trial):
    """Earlier decisions always follow their recorded path, including earlier disagreements."""
    def __init__(self,*args,target,extension):
        super().__init__(*args,explicit=True)
        self.target, self.extension = target, extension
        self.plain_review = False
        self.checked = []
        self.review_disagreement = True

    def _ask(self,system,payload):
        if self.plain_review and self.turn==self.target and system==self.rule:
            # Hold the extra call and available tools fixed. Hide the signal and the two-action panel.
            payload = dict(payload,reasons=["additional_review"])
            payload.pop("action_comparison",None)
        return super()._ask(system,payload)

    def decide(self,obs,initial,policy,turns):
        if not self.extension:
            return super().decide(obs,initial,policy,turns)
        if len(turns)+1==self.target:
            # In this sensitivity cohort there was no voluntary shadow observation.
            # Stage the exact pre-existing edit and replay only the events already visible.
            self.mode = "shadow"
            self.rule = self.original.replace(controller.GUIDE,controller.SHADOW_GUIDE,1)
            source,edit,_ = self.offer
            receipt = self.ws.tool(dict(edit,preview=True),policy,initial,obs,turns)
            require(receipt.get("preview") and self.ws.pending.source==source,"wrong replayed preview")
            self.ws.choose_shadow(policy,True)
            for past,step in list(zip(self.ws.observations,turns,strict=True))[self.fork["turn"]:]:
                a,b = (p.forecast(initial,past,step["move"]) for p in (policy,self.ws.preview))
                require(step["actual"] in (0,1) and step["visible_sha"]==sha(dump(past)),"bad history")
                self.window.append(dict(program_p=a,previous_p=b,actual=step["actual"]))
        return controller.SocialExec.decide(self,obs,initial,policy,turns)

    def compare_actions(self,policy,initial,obs,proposal):
        comp = super().compare_actions(policy,initial,obs,proposal)
        if self.ws.tracking_preview:
            self.checked.append((self.turn,comp))
        # A new handoff at an earlier step would destroy matching at the later intervention.
        return comp if self.turn==self.target else None


def run(job,entry,prior,cached,ask=None):
    arm,key,target = job
    case,old,index = entry
    extension = arm=="replay"
    saved = (old["turns"],0) if extension else observed(key,old,index)
    if not saved:
        return []
    path,cut = saved
    limit = target or len(path)
    offer = candidate(key,old,index)
    files = batch.selected(case["benchmark"])
    def call(t,i,msg):
        if t==target:
            require(ask is not None and not path[t-1]["requests"],"not an automatic decision")
            return ask(f"{arm}/{key}/r{i}",t,msg)
        if t<=index or extension:
            return prior(f"full/{key}/r{i}",t,msg)
        stage = "prompted" if t<=cut else "extended"
        return cached(f"{stage}/{key}/r{i}",t,msg)
    seat = Fork(case["benchmark"],files,call,old,index,offer,target=target,extension=extension)
    seat.plain_review = arm=="review"
    result = []
    def progress(step):
        t = step["turn"]
        original = path[t-1]
        if t!=target:
            require(step==original,f"prefix drift {key} at {t}")
        else:
            comp = step["action_comparison"]
            require(step["reasons"]==["disagreement"] and not original["reasons"] and
                    step["visible_sha"]==original["visible_sha"] and step["actual"]==original["actual"] and
                    step["version_before"]==original["version_before"]==sha(files["rules.py"])[:16] and
                    step["initial_suggestion"]==original["move"]==comp["active"]!=comp["preview"],
                    "wrong intervention")
            if extension:
                rows = load(inputs.ROOT/"follow"/(key+".json"))["trace"]
                pairs = [(x["active"],x["candidate"],x["y"]) for x in rows if x["turn"]<t]
            else:
                pairs = [(s["program_p"],s["previous_p"],s["actual"]) for s in path[index:t-1]]
            require(seat.seen[-1]==dict(turn=t,comparison=paired(pairs)),"current/future outcome leakage")
            result.append(dict(key=key,arm=arm,opening=old["opening"],turn=t,history=sha(dump(path[:t-1])),
                               candidate=sha(offer[0]),evidence=paired(pairs),step=step,active=sha(seat.ws.file.source)))
            if seat.ws.file.source not in (files["rules.py"],offer[0]):
                result[-1]["other_source"] = seat.ws.file.source
        if t==limit:
            raise handoff.StopReview()
    try:
        episode.run(case,files,seat,progress=progress)
    except handoff.StopReview:
        pass
    if target:
        require(len(result)==1,"no new handoff")
        return result[0]
    require([t for t,_ in seat.checked]==list(range(index+2,limit+1)),"incomplete observation window")
    return [dict(key=key,turn=t,review=bool(path[t-1]["reasons"]),different=bool(comp)) for t,comp in seat.checked]


def audit(items,prior,cached,n):
    expected = {(r["key"],int(r["turn"])):(r["review"]=="True",r["different"]=="True")
                for r in native.rows(inputs.HERE/"observed_moves.csv")}
    checks = {}
    def test(key):
        rows = run(("observed",key,None),items[key],prior,cached)
        checks[key] = rows
    runner.run(list(items),test,n)
    actual = {(r["key"],r["turn"]):(r["review"],r["different"]) for rows in checks.values() for r in rows}
    require(actual==expected and len(actual)==428,"trigger audit mismatch")
    print("exact prefix replay",len(actual),"reviews",sum(r for r,d in actual.values()),
          "additional handoffs",sum(d and not r for r,d in actual.values()))
    native.save(ROOT/"audit.json",checks)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("task",choices=("audit","smoke","play","verify"))
    p.add_argument("--workers",type=int,default=4)
    p.add_argument("--plain-review",action="store_true")
    args = p.parse_args()
    items = cases()
    jobs = panel(items)
    if args.plain_review:
        jobs = [("review",k,t) for group,k,t in jobs if group=="observed"]
        # Cover independent openings before returning to later observations of the same opening.
        order = {}
        for j in jobs:
            order.setdefault(items[j[1]][1]["opening"],j)
        jobs.sort(key=lambda j:j not in order.values())
    print("panel",jobs,flush=True)
    with budget.requests() as (prior,_,_), runner.client(False) as cached:
        if args.task=="audit":
            return audit(items,prior,cached,args.workers)
        client = nullcontext(lambda *args:dump(dict(move="run",auto=True,shadow=True)))
        if args.task!="smoke":
            from . import meter
            client = meter.client(args.task=="play")
        with client as ask:
            def work(job):
                arm,key,t = job
                dest = ROOT/arm/f"{key}-{t}.json"
                if args.task=="play" and dest.exists():
                    return
                if arm=="review" and args.task=="play":
                    require((ROOT/"observed"/dest.name).exists(),"missing main comparison")
                record = run(job,items[key],prior,cached,ask)
                if args.task=="verify":
                    require(record==load(dest),"handoff drift")
                elif args.task=="play":
                    native.save(dest,record)
            runner.run(jobs,work,args.workers)


if __name__=="__main__":
    main()
