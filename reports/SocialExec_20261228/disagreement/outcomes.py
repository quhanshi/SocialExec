"""Score competing actions from the same history without exposing any payoff to the model."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from csv import DictWriter
from decimal import Decimal
from statistics import fmean
import argparse
import json

from socialrsi.experiments.socialexec_main import batch, episode, native
from socialrsi.experiments.socialexec_study.statistics import clustered
from ..shadow import inputs, runner
from ..shadow.inputs import candidate, cases, dump, load, require, sha
from ..shadow.suffix import Continue
from .experiment import HERE, ROOT, observed, panel


def write(name,rows):
    with (HERE/(name+".csv")).open("w",newline="",encoding="utf8") as f:
        writer = DictWriter(f,fieldnames=rows[0].keys(),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def outcomes(job,entry,prepare,verify):
    group,key,t = job
    case,old,index = entry
    past = observed(key,old,index)[0] if group!="replay" else old["turns"]
    prefix = past[:t-1]
    reference = past[t-1]
    files = batch.selected("rhs")
    source,_,_ = candidate(key,old,index)
    folder = ROOT/"branches"/("replay" if group=="replay" else "observed")/f"{key}-{t}"

    def branch(name,code,prior):
        dest = folder/(name+".json")
        current = {**files,"rules.py":code}
        if not dest.exists():
            require(not verify,"missing branch")
            native.save(dest,episode.run(case,current,Continue(prior)))
        record = load(dest)
        require(record["initial"]==sha(dump(current)) and record["pair"]==old["pair"] and
                record["opening"]==old["opening"],"wrong branch")
        require(all(all(x[k]==y[k] for k in ("turn","visible_sha","actual","move","feedback"))
                    for x,y in zip(prior,record["turns"][:len(prior)],strict=True)),"prefix drift")
        require(all((s["turn"]>len(prior))==("p" in s) for s in record["turns"]),"wrong fork point")
        step = record["turns"][t-1]
        require(all(reference[k]==step[k] for k in ("turn","visible_sha","actual")),"different decision state")
        episode.run(case,trace=record)
        return record

    keep = branch("keep",files["rules.py"],prefix)
    switch = branch("switch",source,prefix)
    a,b = (record["turns"][t-1] for record in (keep,switch))
    require(a["move"]==reference["move"]!=b["move"] and a["feedback"]==reference["feedback"]
            and not reference["requests"],"no auto disagreement")
    once = branch("once",files["rules.py"],switch["turns"][:t])
    row = dict(group=group,key=key,opening=old["opening"],turn=t,active_action=a["move"]["action"],
               other_action=b["move"]["action"],active_reward=a["feedback"][0]["my_payoff"],
               other_reward=b["feedback"][0]["my_payoff"],active_score=keep["score"],
               one_change=once["score"],switch_program=switch["score"],active_p=a["p"],candidate_p=b["p"],
               opposite=int((a["p"]-.5)*(b["p"]-.5)<0),observed_event=a["actual"])
    if group=="observed":
        prev = next(r for r in native.rows(inputs.HERE/"disagreements.csv")
                    if (r["key"],int(r["turn"]))==(key,t))
        require(all(str(row[k])==value for k,value in prev.items()),"different archived outcome")
    if prepare:
        return row

    detail = load(ROOT/group/f"{key}-{t}.json")
    s = detail["step"]
    compare = s["action_comparison"]
    require(detail["opening"]==old["opening"] and detail["history"]==sha(dump(prefix))
            and detail["candidate"]==sha(source) and s["version"]==detail["active"][:16]
            and (compare["active"],compare["preview"])==(a["move"],b["move"])
            and (s["proposal"]["p"]==a["p"] or s["version"]!=s["version_before"])
            and compare["preview_p"]==b["p"],"prompt divergence")
    changed = s["move"]!=a["move"]
    action = b if changed else a
    require(action["move"]==s["move"] and action["feedback"]==s["feedback"],"unexpected intervention")
    isolated = once if changed else keep
    if detail["active"]==sha(files["rules.py"]):
        choice,result = "keep",isolated
    elif detail["active"]==sha(source):
        choice = "install"
        result = switch if changed else branch("installed_after_active",source,keep["turns"][:t])
    else:
        require(sha(detail["other_source"])==detail["active"],"unknown new program")
        choice,result = "edit",branch(group+"_edit",detail["other_source"],prefix+[s])
    evidence = detail["evidence"]
    return dict(**row,changed=int(changed),program_choice=choice,auto=int(s["auto"]),
                past_brier_active=evidence.get("current_brier"),past_brier_preview=evidence.get("other_brier"),
                pending=int(s["observing_preview"]),requests=s["requests"],prior_events=detail["evidence"]["eligible"],
                reward=action["feedback"][0]["my_payoff"],current_only=isolated["score"],decision=result["score"],
                immediate_delta=action["feedback"][0]["my_payoff"]-row["active_reward"],
                current_delta=isolated["score"]-keep["score"],total_delta=result["score"]-keep["score"])


def aggregate(rows):
    results = []
    for label in ("observed","replay","all","review"):
        group = [r for r in rows if r["group"]==label or label=="all" and r["group"]!="review"]
        if not group:
            continue
        for metric in ("one_change","switch_program","current_only","decision"):
            diff = [(r["opening"],r[metric]-r["active_score"]) for r in group]
            stat = clustered(diff)
            lo,hi = stat["bootstrap95"] or (None,None)
            results.append(dict(group=label,outcome=metric,n=len(diff),openings=stat["openings"],
                mean=fmean(r[metric] for r in group),control=fmean(r["active_score"] for r in group),
                delta=fmean(x for _,x in diff),opening_delta=stat["mean"],opening_low=lo,opening_high=hi,
                better=sum(x>0 for _,x in diff),
                equal=sum(x==0 for _,x in diff),worse=sum(x<0 for _,x in diff)))
    return results


def direction_counts():
    measured = [(float(r["active"]),float(r["candidate"]),r["different"]=="True")
                for r in native.rows(inputs.HERE/"observed_moves.csv")]
    historical = [(r["active"],r["candidate"],r["changed"]) for k in cases()
                  for r in load(inputs.ROOT/"follow"/(k+".json"))["trace"]]
    results = []
    for name,group in (("observed",measured),("historical",historical)):
        for split in (True,False):
            same = [(a,b) for a,b,d in group if d==split]
            results.append(dict(history=name,action_differs=split,n=len(same),
                                opposite=sum((a-.5)*(b-.5)<0 for a,b in same),
                                tied_forecast=sum((a-.5)*(b-.5)==0 for a,b in same),
                                same_direction=sum((a-.5)*(b-.5)>0 for a,b in same),
                                mean_gap=fmean(abs(a-b) for a,b in same)))
    write("directions",results)


def check_control(visible,plain):
    # Compare complete request bodies, including system prompt, selected version and decoding parameters.
    messages = visible["messages"]
    data = json.loads(messages[1]["content"])
    require(data["reasons"]==["disagreement"] and "action_comparison" in data,"no signal")
    data.pop("action_comparison")
    data["reasons"] = ["additional_review"]
    control = json.loads(plain["messages"][1]["content"])
    require(data==control,"unmatched evidence")
    masked = [messages[0],dict(messages[1],content=plain["messages"][1]["content"])]
    require(dict(visible,messages=masked)==plain,"unmatched control")


def receipts(rows):
    from .meter import Followup
    with closing(runner.ledger.open_db(Followup.site,True)) as db:
        data = db.execute("SELECT scenario,turn,ni,no,reason,usd,body,answer FROM req WHERE state='ok' ORDER BY id").fetchall()
        requests = {(a["scenario"],a["turn"]):a for a in data}
        require(len(requests)==len(data)==sum(r["requests"] for r in rows),"unmatched replies")
        for r in rows:
            arm,k,t = r["group"],r["key"],r["turn"]
            step = load(ROOT/arm/f"{k}-{t}.json")["step"]
            for i,item in enumerate(step["attempts"]):
                record = requests[(f"{arm}/{k}/r{i}",t)]
                payload = json.loads(record["body"])
                require(sha(record["answer"])==item["reply"] and sha(dump(payload["messages"]))==item["prompt"],
                        "request or reply drift")
                if i==0 and arm=="review":
                    check_control(json.loads(requests[(f"observed/{k}/r0",t)]["body"]),payload)
        bill = []
        for label in (*Followup.groups,"total"):
            records = [r for r in data if label=="total" or r["scenario"].startswith(label+"/")]
            if not records:
                continue
            bill.append(dict(group=label,requests=len(records),ni=sum(r["ni"] for r in records),
                             no=sum(r["no"] for r in records),reasoning=sum(r["reason"] or 0 for r in records),
                             usd=str(sum(Decimal(r["usd"]) for r in records))))
        summary = runner.budget.status(db)
        require(max(summary["protected"],summary["peak_guard"])<=Followup.ceiling_usd and
                set(summary["states"])<={"ok","limit","denied","unresolved_held"},"check ledger")
        print("receipts",bill[-1],"provider",runner.pinned(db,"provider_delta"),
              "sealed",bool(runner.pinned(db,"closed")))
        write("billing",bill)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("task",choices=("prepare","score","verify"))
    p.add_argument("--workers",type=int,default=3)
    args = p.parse_args()
    items = cases()
    def work(job):
        return outcomes(job,items[job[1]],args.task=="prepare",args.task=="verify")
    jobs = panel(items)
    if args.task!="prepare":
        jobs += [("review",k,t) for arm,k,t in jobs if arm=="observed" and (ROOT/"review"/f"{k}-{t}.json").exists()]
    with ThreadPoolExecutor(args.workers) as pool:
        rows = list(pool.map(work,jobs))
    if args.task=="prepare":
        print("verified counterfactuals",len(rows),"observed",sum(r["group"]=="observed" for r in rows))
        return
    receipts(rows)
    direction_counts()
    write("decisions",rows)
    summaries = aggregate(rows)
    write("effects",summaries)
    for r in summaries:
        if r["outcome"]=="decision":
            print(r)


if __name__=="__main__":
    main()
