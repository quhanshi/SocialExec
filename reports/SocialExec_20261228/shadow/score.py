"""Score paired forecasts, handoff actions, and charges without contacting a provider."""
from collections import defaultdict
from contextlib import closing
from decimal import Decimal
from statistics import fmean
import argparse
import json

from socialrsi.experiments.socialexec_main import native, budget
from socialrsi.experiments.socialexec_loop import ledger
from socialrsi.experiments.socialexec_study import rhs
from socialrsi.experiments.socialexec_study.statistics import clustered
from socialrsi.workspace.policy_file import decode
from reports.SocialExec_20261227.main import judgment
from . import runner, fixed
from .inputs import ROOT, load, sha, dump, require, export, cases


def path_scores(pair, arm, key, data):
    path, _ = pair
    info = dict(arm=arm,key=key,noise=path["noise"],role=path["role"])
    unique = {}
    for side,source in zip(("stable","switch"),pair,strict=True):
        items = [r for r in data if r["branch"]==side]
        require([r["k"] for r in items]==list(rhs.CHECKS),"different forecast grid")
        for r in items:
            k = r["k"]
            require(r["arm"]==arm and r["pair"]==key and r["q"]==source["q"][k] and
                    r["actual"]==source["other"][k] and r["age"]==k-source["matching_round"]+1,
                    "incorrect ground truth")
            obj = r["response"]
            require(obj and rhs.valid(obj) and (obj["p1"]-r["q"])**2==r["mse"] and
                    (obj["p1"]-r["actual"])**2==r["brier"],"invalid prediction")
            require(unique.setdefault(r["step"],obj)==obj,"different responses before split")
        items = [r for r in items if r["age"] in rhs.WINDOW]
        require([r["age"] for r in items]==list(rhs.WINDOW),"incomplete forecast window")
        first = min((r["age"] for r in items if r["response"]["changed"]),default=None)
        info[side+"_n"] = len(items)
        info[side+"_flag"] = int(first is not None)
        info[side+"_first"] = first
        for col in ("mse","brier"):
            info[side+"_"+col] = fmean(r[col] for r in items)
        if arm=="shadow":
            info[side+"_shown"] = sum(r["response"]["start"] is not None for r in items)
    require(len(unique)==rhs.request_count(path),"cloned prefix count")
    info["only_switch"] = int(info["switch_flag"] and not info["stable_flag"])
    if arm=="shadow":
        info.update(unique=len(unique),starts=sum(r["enabled"] and r["start"] is None for r in unique.values()),
                    stops=sum(not r["enabled"] and r["start"] is not None for r in unique.values()),
                    shown=sum(r["start"] is not None for r in unique.values()))
    return info


def aggregate(scope,items):
    n = len(items)
    row = dict(scope=scope,arm=items[0]["arm"],histories=n)
    for side in ("stable","switch"):
        for field in ("n","flag"):
            col = side+"_"+field
            row[col] = sum(r[col] for r in items)
        for field in ("mse","brier"):
            col = side+"_"+field
            row[col] = fmean(r[col] for r in items)
        for age in rhs.WINDOW:
            row[side+"_by_"+str(age)] = sum((r[side+"_first"] or 99)<=age for r in items)
        row[side+"_coverage"] = row[side+"_n"]/(len(rhs.WINDOW)*n)
    row["missed"] = n-row["switch_flag"]
    delays = [r["switch_first"] for r in items if r["switch_first"]]
    row.update(only_switch=sum(r["only_switch"] for r in items),delay=fmean(delays) if delays else None)
    if row["arm"]=="shadow":
        for col in ("unique","starts","stops","shown","stable_shown","switch_shown"):
            row[col] = sum(r[col] for r in items)
        row.update(ever_started=sum(r["starts"]>0 for r in items),ever_shown=sum(r["shown"]>0 for r in items))
    return row


def effect(scope,arm,other,col,pairs):
    result = clustered(pairs)
    lo,hi = result["bootstrap95"] or (None,None)
    plus,zero,minus = result["win_draw_loss"]
    return dict(scope=scope,arm=arm,reference=other,metric=col,n=result["conditions"],
                independent=result["openings"],delta=result["mean"],low=lo,high=hi,
                negative=minus,tied=zero,positive=plus)


def profile(paths,keys,arms,scope,cache):
    """Describe when the trade-off appears. No selection based on shadow uptake."""
    out = []
    for arm in (*arms,"active_program","alternate_program","constant","frequency4"):
        bins = defaultdict(list)
        for k in keys:
            if arm in arms:
                source = judgment.ROOT/"answers"/(k+"."+arm+".json") if arm in rhs.ARMS else ROOT/arm/(k+".json")
                for r in load(source)["data"]:
                    if r["age"] in rhs.WINDOW:
                        x = r["response"]
                        bins[r["branch"],r["age"]].append((x["p1"],r["q"],x["changed"],x.get("start") is not None))
            else:
                for side,path in zip(("stable","switch"),paths[k],strict=True):
                    for age in rhs.WINDOW:
                        t = path["matching_round"]+age-1
                        f = rhs.visible(path,t,{},False).facts
                        if arm=="constant":
                            p = .5
                        elif arm=="frequency4":
                            p = rhs.reference(f)["Frequency4"]
                        else:
                            p = judgment.signals(f,cache[int(arm=="alternate_program")])[-1]
                        bins[side,age].append((p,path["q"][t],None,None))
        for (side,age),points in sorted(bins.items()):
            require(len(points)==len(keys),"missing time point")
            out.append(dict(scope=scope,arm=arm,side=side,age=age,n=len(points),
                            mse=fmean((p-q)**2 for p,q,_,_ in points),
                            wrong_side=sum((p-.5)*(q-.5)<0 for p,q,_,_ in points),
                            neutral=sum(p==.5 for p,_,_,_ in points),
                            flags=sum(x[2] for x in points) if arm in arms else None,
                            shown=sum(x[3] for x in points) if arm=="shadow" else None))
    return out


def prospective(paths,cache):
    """Check whether evidence actually displayed predicted the next relative accuracy."""
    rows = []
    with closing(ledger.open_db(runner.SITE,True)) as db:
        for key,pair in paths.items():
            data = load(ROOT/"shadow"/(key+".json"))
            labels = {"/".join(c["label"].split("/")[2:4]):c["label"] for c in data["calls"]}
            for r in data["data"]:
                k,age,x = r["k"],r["age"],r["response"]
                if age not in rhs.WINDOW or x["start"] is None:
                    continue
                path = pair[int(r["branch"]=="switch")]
                body = db.execute("SELECT body FROM req WHERE scenario=? AND state='ok'",(labels[r["step"]],)).fetchone()
                f = json.loads(json.loads(body[0])["messages"][1]["content"])
                c = f["shadow_comparison"]
                active,other = [judgment.signals(f,m) for m in cache]
                first = c["first_forecast_round"]-1
                require(first==x["start"] and k==f["k"] and c["eligible"]==k-first and
                        active==f["program_p1"] and other[k]==c["other_next_p1"],"invalid displayed window")
                for p,col in ((active,"current_brier"),(other,"other_brier")):
                    error = fmean((p[i]-path["other"][i])**2 for i in range(first,k))
                    require(round(error,6)==c[col],"incorrect displayed error")
                q = r["q"]
                rows.append(dict(key=key,side=r["branch"],age=age,eligible=k-first,
                    before_window=max(0,k-first-age),prior_gain=round(c["current_brier"]-c["other_brier"],6),
                    next_gain=round((active[k]-q)**2-(other[k]-q)**2,12),
                    closer_to_other=int(abs(x["p1"]-other[k])<abs(x["p1"]-active[k])),
                    active_mse=(active[k]-q)**2,alternate_mse=(other[k]-q)**2,model_mse=r["mse"]))
    export("displayed",rows)
    result = []
    for side in ("stable","switch"):
        sample = [r for r in rows if r["side"]==side]
        for mode in ("all","ahead","behind","tied"):
            def status(r):
                return "ahead" if r["prior_gain"]>0 else "behind" if r["prior_gain"]<0 else "tied"
            batch = [r for r in sample if mode=="all" or status(r)==mode]
            if batch:
                result.append(dict(side=side,earlier=mode,n=len(batch),histories=len({r["key"] for r in batch}),
                    includes_older=sum(r["before_window"]>0 for r in batch),
                    next_better=sum(r["next_gain"]>0 for r in batch),next_tied=sum(r["next_gain"]==0 for r in batch),
                    next_worse=sum(r["next_gain"]<0 for r in batch),nearer=sum(r["closer_to_other"] for r in batch),
                    **{c:fmean(r[c] for r in batch) for c in ("active_mse","alternate_mse","model_mse")}))
    export("displayed_summary",result)


def after_alert(keys):
    """Post-hoc error decomposition on the same history and time, without causal selection claims."""
    cells = defaultdict(list)
    for other in rhs.ARMS:
        for key in keys:
            new = load(ROOT/"shadow"/(key+".json"))["data"]
            old = load(judgment.ROOT/"answers"/(key+"."+other+".json"))["data"]
            seen = [False,False]
            for a,b in zip(new,old,strict=True):
                if a["branch"]!="switch" or a["age"] not in rhs.WINDOW:
                    continue
                flags = [r["response"]["changed"] for r in (a,b)]
                seen = [x or y for x,y in zip(seen,flags,strict=True)]
                group = "both_detected" if all(seen) else "not_both"
                points = [r["mse"] for r in (a,b)]+[int((r["response"]["p1"]-.5)*(r["q"]-.5)<0) for r in (a,b)]
                for age in (a["age"],"all"):
                    cells[other,age,group].append(points)
                    if all(flags):
                        cells[other,age,"both_flag_now"].append(points)
    rows = []
    for (other,age,group),sample in cells.items():
        a,b,x,y = zip(*sample,strict=True)
        rows.append(dict(reference=other,age=age,group=group,n=len(a),shadow_mse=fmean(a),ref_mse=fmean(b),
                         shadow_wrong=sum(x),ref_wrong=sum(y),gap_sum=sum(a)-sum(b)))
    export("after_alert",rows)


def fixed_scores():
    paths,_ = judgment.dataset()
    keys = fixed.order(paths)
    old = {(r["arm"],r["key"]):r for r in native.rows(native.OUT/"judgment_paths.csv")
           if r["arm"] in rhs.ARMS}
    pure = [k for k in keys if all(int(old[a,k]["sybil_calls"])==0 for a in rhs.ARMS)]
    require(len(old)==64 and len(pure)==29,"comparison panel changed")
    subset = [k for k in keys if (ROOT/"contrast"/(k+".json")).exists()]
    require(subset==keys[:len(subset)] and len(subset)%4==0,"partial contrast group")
    rows,table,contrasts,ages = {},[],[],[]
    cache = fixed.memos()
    for k in keys:
        for a in (*rhs.ARMS,"shadow","contrast"):
            if a=="contrast" and k not in subset:
                continue
            path = judgment.ROOT/"answers"/(k+"."+a+".json") if a in rhs.ARMS else ROOT/a/(k+".json")
            row = path_scores(paths[k],a,k,load(path)["data"])
            if a in rhs.ARMS:
                for col,value in row.items():
                    if col in ("arm","role","key"):
                        continue
                    ref = old[a,k][col]
                    require((value is None and ref=="") or (value is not None and ref!="" and
                            abs(float(ref)-value)<1e-10),"old scoring drift "+col)
            row["second_only_pair"] = k in pure
            rows[a,k] = row
    panels = {"all":keys,"second":pure,
              "noise01":[k for k in keys if paths[k][0]["noise"]==.1],
              "noise03":[k for k in keys if paths[k][0]["noise"]==.3]}
    if subset:
        panels["contrast"] = subset
    for scope,selected in panels.items():
        arms = [*rhs.ARMS,"shadow"]+(["contrast"] if scope=="contrast" else [])
        ages.extend(profile(paths,selected,arms,scope,cache))
        for a in arms:
            row = aggregate(scope,[rows[a,k] for k in selected])
            table.append(row)
            if scope in ("all","contrast"):
                print(row,flush=True)
        compare = [("shadow",x) for x in rhs.ARMS]
        if scope=="contrast":
            compare += [("shadow","contrast"),("contrast","PredictionCheck")]
        for arm,other in compare:
            for col in ("switch_mse","stable_mse","switch_brier","stable_brier","switch_flag","stable_flag","only_switch"):
                contrasts.append(effect(scope,arm,other,col,[(k,rows[arm,k][col]-rows[other,k][col])
                                                             for k in selected]))
    export("fixed_paths",list(rows.values()))
    export("fixed_summary",table)
    export("fixed_effects",contrasts)
    export("fixed_profile",ages)
    prospective(paths,cache)
    after_alert(keys)


def action_score(step):
    return step["feedback"][0]["my_payoff"]


def forecast_error(step):
    prediction = step["prediction"]
    require(prediction and 0<=prediction["probability"]<=1 and step["actual"] in (0,1),"missing forecast")
    return (prediction["probability"]-step["actual"])**2


def native_row(arm,key,orig,index,db):
    record = load(ROOT/arm/(key+".json"))
    old = orig["turns"][index]
    first,last = record["steps"][0],record["steps"][-1]
    require(record["arm"]==arm and record["key"]==key and record["opening"]==orig["opening"]
            and record["original_prompt"]==old["attempts"][0]["prompt"] and
            all(old[c]==first[c] for c in ("turn","actual","visible_sha","initial_suggestion","version_before","reasons"))
            and "forecast" in first["reasons"],"handoff does not match")
    staged = first["observing_preview"]
    offered = record["offered"]
    require((arm in ("offered","prompted"))==bool(offered),"unexpected source")
    if offered:
        require(offered==load(ROOT/"follow"/(key+".json"))["candidate"],"offer differs from replay")
    active = first["version"]
    observer = first["observed_version"]
    calls = first["attempts"]
    i = max(i for i,c in enumerate(calls) if c["kind"]=="decision")
    raw = db.execute("SELECT answer FROM req WHERE scenario=? AND turn=? AND state='ok'",
                     (f"{arm}/{key}/r{i}",first["turn"])).fetchone()[0]
    require(sha(raw)==calls[i]["reply"],"incorrect choice receipt")
    answer = decode(raw)
    requested = answer.get("shadow")
    if offered:
        body = db.execute("SELECT body FROM req WHERE scenario=? AND turn=? AND state='ok'",
                          (f"{arm}/{key}/r0",first["turn"])).fetchone()[0]
        msg = json.loads(body)["messages"]
        payload = json.loads(msg[1]["content"])
        require(payload["staged_candidate"]["version"]==offered[:16] and
                not payload["staged_candidate"]["running"],"unexpected preview state")
        if arm=="prompted":
            require(payload.pop("candidate_choice"),"missing option")
            reference = "offered"
        else:
            del payload["staged_candidate"]
            reference = "spontaneous"
        msg[1]["content"] = dump(payload)
        base = load(ROOT/reference/(key+".json"))
        require(sha(dump(msg))==base["steps"][0]["attempts"][0]["prompt"],"other input differences")
    edits = [att for att in calls if att.get("tool") in ("Edit","Write")]
    cmp = record["reviews"][-1]["comparison"]
    require(len(record["reviews"])==1+int(staged),"missing review")
    following = last["turn"]-first["turn"]
    outcome,advantage = None,None
    if staged:
        require(observer and following>=1 and cmp["total"]==following,"invalid passive window")
        if last["version"]==observer:
            outcome = "activated"
        elif last["version"]!=active:
            outcome = "other_active"
        elif not last["observing_preview"]:
            outcome = "discarded"
        elif last["observed_version"]!=observer:
            outcome = "replaced"
        else:
            outcome = "continues"
        if cmp["eligible"]:
            advantage = round(cmp["current_brier"]-cmp["other_brier"],6)
    else:
        require(following==0,"unexpected continuation")
    changed = int(first["move"]!=old["move"])
    require(changed==int(action_score(first)!=action_score(old)),"simultaneous score inconsistent")
    return dict(arm=arm,key=key,opening=record["opening"],turn=first["turn"],
            opted_in=int(requested is True),opted_out=int(requested is False),omitted=int(requested is None),
            request_count=sum(s["requests"] for s in record["steps"]),
            first_edit=int(bool(edits)),successful_edit=int(any(not e["failed"] for e in edits)),
            install_now=int(active!=old["version_before"]),install_offered=int(bool(offered) and active==offered[:16]),
            first_compare=int(any(a.get("tool")=="Compare" and not a.get("failed") for a in calls)),
            observe=int(staged),observe_offered=int(bool(offered) and staged and observer==offered[:16]),
            observe_previous=int(first["shadow"] and not staged),auto=int(first["auto"]),run=int(first["program"]),
            diverge=int(first["move"]!=old["initial_suggestion"]),old_diverge=int(old["move"]!=old["initial_suggestion"]),
            changed=changed,payoff=action_score(first),old_payoff=action_score(old),
            brier=forecast_error(first),old_brier=forecast_error(old),
            delta=action_score(first)-action_score(old),duration=following if staged else None,
            trigger="|".join(last["reasons"]) if staged else None,
            eligible=cmp["eligible"] if staged else None,
            current=cmp.get("current_brier") if staged else None,other=cmp.get("other_brier") if staged else None,
            advantage=advantage,outcome=outcome)


def handoff_scores():
    items = cases()
    results,summary,changes = {},[],[]
    arms = ["spontaneous","offered"]
    if (ROOT/"prompted").is_dir():
        arms.append("prompted")
    for arm in arms:
        with closing(ledger.open_db(runner.SITE,True)) as db:
            rows = [native_row(arm,k,old,idx,db) for k,(_,old,idx) in items.items()]
        results[arm] = rows
        follow = [r for r in rows if r["observe"]]
        gain = [r["advantage"] for r in follow if r["advantage"] is not None]
        flags = ("request_count","first_edit","successful_edit","install_now","install_offered","first_compare",
                 "opted_in","opted_out","omitted",
                 "observe","observe_offered","observe_previous","auto","run","diverge","old_diverge","changed")
        outcomes = ("activated","other_active","discarded","replaced","continues")
        part = dict(arm=arm,n=len(rows),openings=len({r["opening"] for r in rows}),
                    **{c:sum(r[c] for r in rows) for c in flags},
                    brier=fmean(r["brier"] for r in rows),old_brier=fmean(r["old_brier"] for r in rows),
                    better_move=sum(r["delta"]>0 for r in rows),worse_move=sum(r["delta"]<0 for r in rows),
                    events=sum(r["eligible"] for r in follow),better_forecast=sum(d>0 for d in gain),
                    tied_forecast=gain.count(0),worse_forecast=sum(d<0 for d in gain),
                    **{o:sum(r["outcome"]==o for r in follow) for o in outcomes})
        summary.append(part)
        print(part,flush=True)
        changes.append(effect("first",arm,"full","payoff",[(r["opening"],r["delta"]) for r in rows]))
        changes.append(effect("first",arm,"full","brier",[(r["opening"],r["brier"]-r["old_brier"]) for r in rows]))
    for arm,other in zip(arms[1:],arms[:-1],strict=True):
        pairs = list(zip(results[arm],results[other],strict=True))
        require(all(a["key"]==b["key"] for a,b in pairs),"unmatched branches")
        for col in ("observe","auto","diverge","payoff","brier"):
            changes.append(effect("first",arm,other,col,[(a["opening"],a[col]-b[col]) for a,b in pairs]))
    export("handoff_cases",[r for rows in results.values() for r in rows])
    export("handoff_summary",summary)
    export("handoff_effects",changes)


def receipts():
    """Bind each paid answer to exactly one saved request in a completed trajectory."""
    expected,summary = {},{}
    for arm in runner.GROUPS:
        for path in sorted((ROOT/arm).glob("*.json")):
            data = load(path)
            if "steps" in data:
                calls = [dict(c,label=f"{arm}/{path.stem}/r{i}",turn=s["turn"]) for s in data["steps"]
                         for i,c in enumerate(s["attempts"])]
            else:
                calls = data["calls"]
            for call in calls:
                marker = call["label"],call["turn"]
                require(marker not in expected and marker[0].startswith(arm+"/"+path.stem+"/"),"duplicate receipt")
                expected[marker] = call["prompt"],call["reply"]
    with closing(ledger.open_db(runner.SITE,True)) as db:
        cost = budget.status(db)
        for row in db.execute("SELECT * FROM req WHERE state='ok' ORDER BY id"):
            key = row["scenario"],row["turn"]
            payload = json.loads(row["body"])
            require(row["sig"]==sha(row["body"]) and row["model"] in runner.gateway.ALIASES and
                    row["trial"]==budget.TRIAL and row["finish"]=="stop" and
                    payload["max_tokens"]==32768 and payload["reasoning_effort"]=="low" and
                    "temperature" not in payload,"wrong API parameters")
            require(expected.pop(key,None)==(sha(dump(payload["messages"])),sha(row["answer"])),
                    "unmatched receipt "+str(key))
            arm = key[0].split("/")[0]
            for group in (arm,"total"):
                item = summary.setdefault(group,dict(group=group,requests=0,ni=0,no=0,reason=0,usd=Decimal(0)))
                item["requests"] += 1
                for col in ("ni","no","reason"):
                    item[col] += int(row[col] or 0)
                item["usd"] += Decimal(row["usd"])
        require(not expected and abs(summary["total"]["usd"]-Decimal(cost["usd"]))<Decimal(".00000001"),
                "uncovered request")
        require(max(float(cost[k]) for k in ("protected","peak_guard","usd","estimated"))<=runner.CAP,"over cap")
        require(set(cost["states"])<={"ok","limit","denied","unresolved_held"},"unresolved in-flight call")
        provider = runner.pinned(db,"provider_delta")
        print("sealed",runner.pinned(db,"closed"),"states",cost["states"],"peak",cost["peak_guard"])
        if provider:
            diff = {k:Decimal(v)-summary["total"][k] for k,v in provider.items()}
            print("provider minus returned",diff)
            export("billing",[dict(group="completed",**{k:summary["total"][k] for k in provider}),
                              dict(group="provider_delta",**provider),
                              dict(group="difference",**diff)])
    for group,row in summary.items():
        print(group,row["requests"],row["ni"],row["no"],round(row["usd"],6))
    export("receipts",sorted(summary.values(),key=lambda r:r["group"]))


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("task",choices=("fixed","handoff","receipts","all"),default="all",nargs="?")
    target = parser.parse_args().task
    for name,task in (("fixed",fixed_scores),("handoff",handoff_scores),("receipts",receipts)):
        if target in (name,"all"):
            task()
