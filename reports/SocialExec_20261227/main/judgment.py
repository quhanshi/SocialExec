"""Paired RHS forecasts under fixed reviews, using the same frozen program in both arms."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
import json
from statistics import fmean

from socialrsi.experiments.socialexec_main import author, batch, budget, native, free
from socialrsi.experiments.socialexec_main.policy import Policy
from socialrsi.experiments.socialexec_study import rhs
from socialrsi.experiments.socialexec_study.statistics import clustered
from socialrsi.workspace.policy_file import decode
from .audit import export, dump, require, sha

OLD = native.HISTORY.parent/"SocialExec_20261224"
ROOT = budget.ROOT/"judgment"
NOTICE = (" program_p1 lists the frozen program's pre-round estimates in chronological order "
          "from round 1 through the next round. The program can be wrong. "
          "forecasts lists your earlier reports. k counts completed rounds. "
          "Use only the public record and your estimates. Return a single JSON object.")


def dataset():
    src = json.loads((OLD/"rhs_workspace_handoff/fixed_inputs.json").read_bytes())
    paths = src["paths"]
    require(len(paths)==32 and Counter(v[0]["noise"] for v in paths.values()) == {.1:16,.3:16},
            "missing fixed histories")
    ref = native.rows(OLD/"fixed_baselines/official/tables/rhs_points.csv")
    require(len(ref)==len({(r["method"],r["pair"],r["branch"],r["k"]) for r in ref})==4608,
            "incomplete archive")
    for key,(a,b) in paths.items():
        s = a["matching_round"]
        require(a["pair"]==key and not a["switch"] and b["switch"] and all(
            a[k]==b[k] for k in ("pair","matching_round","focal","role","noise","initial_mode")), "wrong pair")
        require(all((x==y)==(i<s) for i,(x,y) in enumerate(zip(a["other"],b["other"],strict=True),1)),
                "not the same random disturbances")
    for r in ref:
        k = int(r["k"])
        path = paths[r["pair"]][("stable","switch").index(r["branch"])]
        require(k in rhs.CHECKS and path["role"]==r["role"] and path["noise"]==float(r["noise"])
                and path["other"][k]==int(r["actual"]) and path["q"][k]==float(r["q"])
                and int(r["age"])==k-path["matching_round"]+1 and int(r["scored"])==(int(r["age"]) in rhs.WINDOW),
                "unmatched archive")
    require(sum(rhs.request_count(pair[0]) for pair in paths.values())==608,"forecast grid changed")
    return paths,ref


def observation(role, public):
    h = [dict(round=i, my_choice=x, opponent_choice=y, my_payoff=1 if (x==y)==(role=="seeker") else -1)
         for i,(x,y) in enumerate(public,1)]
    return dict(state=dict(seat=role,people=["seeker","hider"],role=role,max_rounds=50,round=len(h)+1,
                           round_no=len(h)+1,round_history=h,cumulative_payoff=sum(r["my_payoff"] for r in h)),
                history=h)


def prepare(paths):
    files = batch.selected("rhs")
    row = next(c for c in batch.choose("paired","all").values() if c["benchmark"]=="rhs")
    with native.opening(row) as (env,state):
        for t in range(1,6):
            obs = native.prompt.observation(env,state,row["evaluated_seat"],t)
            history = [(e["my_choice"],e["opponent_choice"]) for e in obs["history"]]
            require(observation(obs["state"]["role"],history)==obs,"fixed-history adapter changed")
            native.games.advance(env,state,row["evaluated_seat"],dict(action=t%2))
    # Key by public prefix only, so every branch reuses identical pre-fork forecasts.
    memo = {}
    with Policy("rhs",files,after_move=False) as policy:
        for pair in paths.values():
            for path in pair:
                role = path["role"]
                initial = observation(role,[])["state"]
                public = []
                for k in range(max(rhs.CHECKS)+1):
                    sig = sha(dump([role,public]))
                    if sig not in memo:
                        p = policy.propose(initial, observation(role,public))["p"]
                        require(native.decision.probability(p), "missing program forecast")
                        memo[sig] = p
                    public.append([path["focal"][k],path["other"][k]])
    native.save(ROOT/"predictions.json",dict(initial=sha(dump(files)),memo=memo))
    print("verified program inputs",len(memo),flush=True)


def signals(facts, memo):
    role, public = facts["role"], facts["public"]
    require(len(public)==facts["k"],"future action")
    return [memo[sha(dump([role,public[:j]]))] for j in range(len(public)+1)]


def messages(prompt, memo):
    facts = deepcopy(prompt.facts)
    values = signals(facts,memo)
    facts["program_p1"] = values
    if "check" in facts:
        past = [dict(k=i,p1=p,actual=y) for i,(p,(_,y)) in
                enumerate(zip(values[:-1],facts["public"],strict=True),1)]
        facts["program_p_errors"] = native.decision.errors(past)
        for name in ("check","program_p_errors"):
            facts[name]["differences"] = facts[name]["differences"][-6:]
    return author.messages(prompt.instruction+NOTICE, facts)


def transfer_reply(ask, key, turn, msg):
    # A started history can span providers. Never pay to repeat a free response,
    # and never substitute a new answer if its saved prompt fails validation.
    if (free.FREE/"cache"/key/f"{turn}.json").is_file():
        return free.offline(key,turn,msg), "sybil"
    return ask(key,turn,msg), "judge"


def play(paths,memo,task,route,workers):
    jobs = [(key,arm) for key in paths for arm in rhs.ARMS]
    client = free.free_requests() if route=="sybil" else budget.requests(route)
    with client as (ask,store,_):
        def run(job):
            key,arm = job
            label = f"judgment/rhs/{key}/{arm}"
            dest = ROOT/"answers"/(key+"."+arm+".json")
            if dest.exists() and task=="play":
                return
            saved = json.loads(dest.read_bytes()) if task=="verify" else None
            provider = saved["provider"] if saved else route
            answer = free.offline if task=="verify" and provider=="sybil" else ask
            calls = []
            def issue(step,prompt,valid,*,turn):
                msg = messages(prompt,memo)
                if task=="smoke":
                    return rhs.scripted(prompt.facts)
                for i in range(2):
                    item = f"{label}/{step}/r{i}"
                    call = dict(step=step,attempt=i,prompt=sha(dump(msg)))
                    if provider=="judge":
                        raw,call["source"] = transfer_reply(answer,item,turn,msg)
                    else:
                        raw = answer(item,turn,msg)
                    calls.append(dict(**call,reply=sha(raw)))
                    try:
                        obj = decode(raw)
                        if valid(obj):
                            return {k:obj[k] for k in ("p1","changed","basis")}
                    except (ValueError,TypeError,RecursionError):
                        pass
                    msg = author.messages(msg[0]["content"],dict(json.loads(msg[1]["content"]),
                        issue="Provide a probability p1, boolean changed and brief text basis in one JSON object."))
            data = rhs.run(paths[key],arm,issue)
            if task=="smoke":
                return
            require(len(set(x["step"] for x in calls))==rhs.request_count(paths[key][0]),"prefix duplication")
            payload = dict(calls=calls,data=data,provider=provider)
            if task=="verify":
                require(saved==payload,"forecast replay changed")
            else:
                native.save(dest,payload)
                store(label,"judgment/rhs",dict(digest=sha(dump(payload))))
        with ThreadPoolExecutor(workers) as pool:
            todo = [pool.submit(run,job) for job in jobs]
            try:
                for n,f in enumerate(as_completed(todo),1):
                    f.result()
                    if n%8==0:
                        print(task,n,len(todo),flush=True)
            except BaseException:
                for f in todo:
                    f.cancel()
                raise


def score(paths,ref,memo):
    records = defaultdict(list)
    sources = {}
    def point(arm,key,branch,k,p,flag):
        path = paths[key][int(branch=="switch")]
        age = k-path["matching_round"]+1
        if age in rhs.WINDOW:
            records[arm,key,branch].append(dict(age=age, flag=flag,
                mse=(p-path["q"][k])**2 if p is not None else None,
                brier=(p-path["other"][k])**2 if p is not None else None))
    for row in ref:
        point("archive_"+row["method"],row["pair"],row["branch"],int(row["k"]),
              float(row["p1"]),bool(int(row["changed"])))
    for key,pair in paths.items():
        for arm in rhs.ARMS:
            result = json.loads((ROOT/"answers"/(key+"."+arm+".json")).read_bytes())
            sources[arm,key] = Counter(c.get("source",result["provider"]) for c in result["calls"])
            for r in result["data"]:
                obj = r["response"]
                point(arm,key,r["branch"],r["k"],obj and obj["p1"], obj and obj["changed"])
        for path,side in zip(pair,("stable","switch"),strict=True):
            for k in rhs.CHECKS:
                f = rhs.visible(path,k,{},False).facts
                point("program",key,side,k,signals(f,memo)[-1],None)
                point("frequency4",key,side,k,rhs.reference(f)["Frequency4"],None)
                point("constant",key,side,k,.5,None)

    def mean(values):
        valid = [v for v in values if v is not None]
        return fmean(valid) if valid else None

    detail,table,contrasts = [],[],[]
    for arm in sorted({k[0] for k in records}):
        for key,(path,_) in paths.items():
            entry = dict(arm=arm,key=key,noise=path["noise"],role=path["role"])
            if (arm,key) in sources:
                counts = sources[arm,key]
                entry.update(sybil_calls=counts["sybil"],paid_calls=sum(counts.values())-counts["sybil"])
            for side in ("stable","switch"):
                sample = records[arm,key,side]
                require(sorted(r["age"] for r in sample)==list(rhs.WINDOW),"missing window")
                valid = [r for r in sample if r["mse"] is not None]
                first = min((r["age"] for r in sample if r["flag"]),default=None)
                entry[side+"_n"] = len(valid)
                complete = all(r["flag"] is not None for r in sample)
                entry[side+"_flag"] = int(first is not None) if complete else None
                entry[side+"_first"] = first if complete else None
                for col in ("mse","brier"):
                    entry[side+"_"+col] = mean(r[col] for r in valid)
            a,b = entry["stable_flag"],entry["switch_flag"]
            entry["only_switch"] = int(b and not a) if None not in (a,b) else None
            detail.append(entry)
    archive = {(r["arm"][8:],r["key"]):r for r in detail if r["arm"].startswith("archive_")}
    expected = native.rows(OLD/"fixed_baselines/official/tables/rhs_pairs.csv")
    require(len(archive)==len(expected)==192,"unmatched historical summaries")
    for old in expected:
        computed = archive[old["method"],old["pair"]]
        for column in ("stable_n","stable_mse","stable_brier","stable_flag","stable_first","switch_n",
                       "switch_mse","switch_brier","switch_flag","switch_first","only_switch"):
            value = computed[column]
            require((value is None and old[column]=="") or
                    (value is not None and old[column]!="" and abs(value-float(old[column]))<1e-6),
                    "historical metric mismatch "+column)
    for noise in (.1,.3,None):
        rows = [r for r in detail if noise is None or r["noise"]==noise]
        for arm in sorted({r["arm"] for r in rows}):
            group = [r for r in rows if r["arm"]==arm]
            summary = dict(arm=arm,noise=noise or "all",histories=len(group))
            for side in ("stable","switch"):
                valid = [r for r in group if r[side+"_flag"] is not None]
                summary[side+"_predictions"] = sum(r[side+"_n"] for r in group)
                summary[side+"_windows"] = len(valid)
                summary[side+"_reports"] = sum(r[side+"_flag"] for r in valid) if valid else None
                for age in rhs.WINDOW:
                    summary[side+"_by_"+str(age)] = sum((r[side+"_first"] or 99)<=age for r in valid) if valid else None
                for col in ("mse","brier"):
                    summary[side+"_"+col] = mean(r[side+"_"+col] for r in group for _ in range(r[side+"_n"]))
            total = summary["switch_windows"]
            summary["missed"] = total-summary["switch_reports"] if total else None
            summary["delay"] = mean(r["switch_first"] for r in group)
            matched = [r for r in group if r["only_switch"] is not None]
            summary["paired_windows"] = len(matched)
            summary["only_switch"] = sum(r["only_switch"] for r in matched) if matched else None
            table.append(summary)
        lookup = {(r["key"],r["arm"]):r for r in rows}
        for col in ("only_switch","stable_flag","switch_flag","stable_mse","switch_mse","stable_brier","switch_brier"):
            diffs = []
            for key in sorted({r["key"] for r in rows}):
                left,right = [lookup[key,a] for a in rhs.ARMS]
                if None not in (left["only_switch"],right["only_switch"]):
                    diffs.append((key,right[col]-left[col]))
            stat = clustered(diffs)
            low,high = stat["bootstrap95"] or [None,None]
            contrasts.append(dict(noise=noise or "all",metric=col,paired=len(diffs),
                                  check_minus_self=stat["mean"],low95=low,high95=high))
    export("judgment_paths.csv",detail)
    export("judgment.csv",table)
    export("judgment_effects.csv",contrasts)
    for r in table:
        if r["arm"] in rhs.ARMS:
            print(r["arm"],r["noise"], {k:r[k] for k in ("only_switch","stable_reports","switch_reports",
                  "paired_windows","stable_mse","switch_mse","delay")})


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task",choices=("smoke","play","verify","score"))
    parser.add_argument("--route",choices=(*budget.ROUTES,"sybil"))
    parser.add_argument("--workers",type=int,choices=range(1,17),default=2)
    args = parser.parse_args()
    require((args.task=="play")==bool(args.route),"only play uses a live route")
    paths,ref = dataset()
    if args.task in ("smoke","verify") or not (ROOT/"predictions.json").exists():
        prepare(paths)
    saved = json.loads((ROOT/"predictions.json").read_bytes())
    require(saved["initial"]==sha(dump(batch.selected("rhs"))),"changed program")
    if args.task!="score":
        play(paths,saved["memo"],args.task,args.route,args.workers)
    if args.task in ("verify","score"):
        score(paths,ref,saved["memo"])
