"""Resume a saved forecast handoff. Extra follow-up is separately logged and scored."""
import argparse
from contextlib import nullcontext
from difflib import unified_diff

from socialrsi.experiments.socialexec_main import author, batch, budget, controller, episode, native
from socialrsi.experiments.socialexec_main.revision import paired
from .inputs import ROOT, cases, candidate, dump, sha, require, load
from . import runner


class StopReview(Exception):
    pass


def choice(running):
    status = "is already observing" if running else "is ready but has not started observing"
    return (f"A validated alternative {status}. No new edit is needed. Please decide explicitly. "
            'To discard it include "shadow":false in your decision. To compare future forecasts '
            'without changing the active program include "shadow":true. To grant it control '
            'use the Install tool before the decision. This is separate from move and auto.')


class Trial(controller.SocialExec):
    def __init__(self,game,files,ask,record,index,offer,explicit=False):
        super().__init__(game,files,author.docs(game),ask)
        self.original = self.rule
        self.fork = record["turns"][index]
        self.offer = offer
        self.explicit = explicit
        self.seen = []

    def decide(self,obs,initial,policy,turns):
        if len(turns)+1 == self.fork["turn"]:
            self.mode = "shadow"
            self.rule = self.original.replace(controller.GUIDE,controller.SHADOW_GUIDE,1)
            if self.offer:
                source,edit,_ = self.offer
                result = self.ws.tool(dict(edit,preview=True),policy,initial,obs,turns)
                require(result.get("preview") and self.ws.pending.source==source,"incorrect staged version")
        return super().decide(obs,initial,policy,turns)

    def _ask(self,system,payload):
        if system==self.rule and self.mode=="shadow":
            if not self.attempts:
                if self.turn==self.fork["turn"]:
                    msg = author.messages(self.original,payload)
                    require(sha(dump(msg))==self.fork["attempts"][0]["prompt"],"different handoff")
                self.seen.append(dict(turn=self.turn,comparison=payload.get("subsequent_version_comparison")))
            payload = dict(payload,active_source=self.ws.file.source)
            if self.ws.preview is not None:
                lines = unified_diff(self.ws.file.source.splitlines(),self.ws.pending.source.splitlines(),
                                     fromfile="active",tofile="preview",lineterm="",n=2)
                payload["staged_candidate"] = dict(version=self.ws.pending.version,validated=True,
                    change="\n".join(lines)[:4000],running=self.ws.tracking_preview)
                if self.explicit:
                    payload["candidate_choice"] = choice(self.ws.tracking_preview)
        return super()._ask(system,payload)


def scripted(arm,first,t,i):
    if arm=="spontaneous" and i==0:
        if t==first:
            return dump(dict(tool="Edit",preview=True,edits=[dict(
                old_string="class Rules(Program):",new_string="class Rules(Program):  # replay")]))
        return dump(dict(tool="Install"))
    return dump(dict(move="run",auto=True,shadow=t==first))


def trial(entry,key,arm,previous,ask):
    case,rec,index = entry
    game,first = case["benchmark"], index+1
    saved = load(ROOT/"prompted"/(key+".json")) if arm=="extended" else None
    if saved:
        require(saved["steps"][-1]["observing_preview"] and len(saved["reviews"])==2,"no ongoing preview")
    after = []
    def call(t,i,msg):
        if t<first:
            return previous(f"full/{key}/r{i}",t,msg)
        if ask is None:
            return scripted(arm,first,t,i)
        if saved and t<=saved["steps"][-1]["turn"]:
            return ask(f"prompted/{key}/r{i}",t,msg)
        return ask(f"{arm}/{key}/r{i}",t,msg)

    offer = candidate(key,rec,index) if arm in ("offered","prompted","extended") else None
    files = batch.selected(game)
    agent = Trial(game,files,call,rec,index,offer,arm in ("prompted","extended"))
    def progress(step):
        t = step["turn"]
        if t<first:
            require(step==rec["turns"][t-1],"different prefix")
            return
        if t==first:
            row = rec["turns"][index]
            require(all(step[k]==row[k] for k in ("reasons","version_before","visible_sha","actual",
                                                 "initial_suggestion")),"different state or simultaneous event")
        after.append(step)
        if saved and len(after)<=len(saved["steps"]):
            require(step==saved["steps"][len(after)-1],"continuation prefix changed")
        if not step["observing_preview"] or step["observed_version"]!=after[0]["observed_version"] or (
                step["reasons"] and len(agent.seen)==(4 if saved else 2)):
            raise StopReview()

    try:
        episode.run(case,files,agent,progress=progress)
    except StopReview:
        pass
    require(after and after[0]["turn"]==first and len(agent.seen) in ((3,4) if saved else (1,2)),
            "missing handoff")
    if after[0]["observing_preview"]:
        require(len(agent.seen)>=2 and agent.seen[-1]["turn"]==after[-1]["turn"],"missed next review")
        require(all(s["observed_version"]==after[0]["observed_version"] and
                    s["version"]==after[0]["version"] and s["observing_preview"] for s in after[:-1]),
                "silent version drift")
        for review in agent.seen[1:]:
            outcome = paired([(s["program_p"],s["previous_p"],s["actual"])
                              for s in after if s["turn"]<review["turn"]])
            require(review["comparison"]==outcome,"outcome leakage")
    if saved:
        require(agent.seen[:2]==saved["reviews"] and saved["offered"]==offer[2]["candidate"],
                "continuation mismatch")
        return dict(key=key,arm=arm,opening=rec["opening"],first=first,prefix=sha(dump(saved)),
                    steps=after[len(saved["steps"]):],reviews=agent.seen[2:])
    if ask is None:
        require(after[0]["observing_preview"] and not after[-1]["shadow"] and
                (after[-1]["version"]==after[0]["observed_version"])==(arm=="spontaneous"),
                "unexpected activation")
    return dict(key=key,arm=arm,opening=rec["opening"],first=first,
                original_prompt=rec["turns"][index]["attempts"][0]["prompt"],
                offered=offer[2]["candidate"] if offer else None,steps=after,reviews=agent.seen)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("task",choices=("smoke","play","verify"))
    p.add_argument("--arm",choices=("spontaneous","offered","prompted","extended","both"),default="both")
    p.add_argument("--workers",type=int,default=4)
    args = p.parse_args()
    items = cases()
    arms = ("spontaneous","offered") if args.arm=="both" else (args.arm,)
    keys = list(items)
    if args.arm=="extended":
        keys = [k for k in keys if load(ROOT/"prompted"/(k+".json"))["steps"][-1]["observing_preview"]]
        require(len(keys)==39,"wrong follow-up cohort")
    if args.task=="smoke":
        keys = keys[:2]
    jobs = [(k,a) for k in keys for a in arms]
    client = (nullcontext(None) if args.task=="smoke" and args.arm!="extended"
              else runner.client(args.task=="play"))
    with budget.requests() as (past,_,_), client as ask:
        def work(job):
            k,a = job
            path = ROOT/a/(k+".json")
            if args.task=="play" and path.exists():
                return
            def test_continuation(label,t,msg):
                if label.startswith("prompted/"):
                    return ask(label,t,msg)
                return dump(dict(move="run",auto=False,shadow=k==keys[0]))
            result = trial(items[k],k,a,past,test_continuation if args.task=="smoke" and a=="extended" else ask)
            if args.task=="smoke" and a=="extended":
                require(len(result["reviews"])==(2 if k==keys[0] else 1),"continuation cutoff")
            if args.task=="verify":
                require(result==load(path),"handoff replay drift "+k)
            elif args.task=="play":
                native.save(path,result)
        runner.run(jobs,work,args.workers)


if __name__=="__main__":
    main()
