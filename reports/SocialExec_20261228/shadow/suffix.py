"""Exploratory payoff check after the eight observations used in candidate_windows."""
from concurrent.futures import ThreadPoolExecutor
from statistics import fmean
import argparse

from socialrsi.experiments.socialexec_main import batch, episode, native
from socialrsi.experiments.socialexec_main.policy import Policy
from .inputs import HERE, ROOT, candidate, cases, export, require, load, dump, sha
from .score import effect


class Continue:
    after_move = False

    def __init__(self,prefix):
        self.prefix = prefix

    def decide(self,obs,initial,policy,turns):
        i = len(turns)
        if i<len(self.prefix):
            old = self.prefix[i]
            require(old["visible_sha"]==sha(dump(obs)),"prefix observations changed")
            return old["move"],{}
        info = policy.propose(initial,obs)
        return info["move"],dict(p=info["p"])

    def settle(self,step):
        if step["turn"]<=len(self.prefix):
            old = self.prefix[step["turn"]-1]
            require(old["feedback"]==step["feedback"] and old["actual"]==step["actual"],"prefix outcomes changed")

    def close(self):
        pass


def run(item):
    key,(case,old,index) = item
    source,_,past = candidate(key,old,index)
    info = load(ROOT/"follow"/(key+".json"))
    first8 = info["trace"][:8]
    cut = index+1+len(first8)
    require(first8[0]["turn"]==index+2 and first8[-1]["turn"]==cut and
            info["candidate"]==past["candidate"]==sha(source),"candidate timing changed")
    earlier = fmean((r["candidate"]-r["y"])**2-(r["active"]-r["y"])**2 for r in first8)
    files = batch.selected("rhs")
    scores = {}
    for tag,version in (("active",files),("candidate",{**files,"rules.py":source})):
        path = ROOT/"suffix"/tag/(key+".json")
        if not path.exists():
            result = episode.run(case,version,Continue(old["turns"][:cut]))
            native.save(path,result)
        result = load(path)
        require(result["initial"]==sha(dump(version)) and result["pair"]==old["pair"] and
                result["turns"][cut]["visible_sha"]==old["turns"][cut]["visible_sha"] and
                result["turns"][cut]["actual"]==old["turns"][cut]["actual"] and
                all((t["turn"]>cut)==("p" in t) for t in result["turns"]),"different start")
        episode.run(case,trace=result)
        scores[tag] = result
    base,alt = (scores[t] for t in ("active","candidate"))
    first = next((i+1 for i in range(cut,50) if base["turns"][i]["move"]!=alt["turns"][i]["move"]),None)
    stop = first or 50
    require(all(base["turns"][i]["visible_sha"]==alt["turns"][i]["visible_sha"] and
                base["turns"][i]["actual"]==alt["turns"][i]["actual"] for i in range(stop)),
            "different history before the first intervening move")
    return dict(key=key,opening=old["opening"],begins=cut+1,early_gain=earlier<0,installed=info["installed"],
                first_disagreement=first,active=base["score"],candidate=alt["score"],delta=alt["score"]-base["score"])


def main():
    with ThreadPoolExecutor(3) as pool:
        rows = list(pool.map(run,cases().items()))
    export("suffix_scores",rows)
    results = []
    for group,subset in (("all",rows),("early_gain",[r for r in rows if r["early_gain"]]),
                         ("other",[r for r in rows if not r["early_gain"]]),
                         ("installed",[r for r in rows if r["installed"]])):
        summary = effect(group,"candidate","active","score",[(r["opening"],r["delta"]) for r in subset])
        summary.update(diverged=sum(bool(r["first_disagreement"]) for r in subset),
                       wins=sum(r["delta"]>0 for r in subset),losses=sum(r["delta"]<0 for r in subset))
        results.append(summary)
        print(summary,flush=True)
    export("suffix_effects",results)


def review_point(job):
    """Would the staged program have suggested a different move at the next real review?"""
    key,(case,old,index),arm,*number = job
    base = "prompted" if arm=="extended" else arm
    record = load(ROOT/base/(key+".json"))
    if arm=="extended":
        extra = load(ROOT/arm/(key+".json"))
        require(extra["prefix"]==sha(dump(record)),"wrong continuation")
        review = extra["reviews"][number[0]]
        record["steps"].extend(s for s in extra["steps"] if s["turn"]<=review["turn"])
        record["reviews"].append(review)
    first,last = record["steps"][0],record["steps"][-1]
    if not first["observing_preview"] or first["observed_version"]!=record["offered"][:16]:
        return None
    trace = load(ROOT/"follow"/(key+".json"))
    require(trace["candidate"]==record["offered"] and
            first["version_before"]==first["version"]==last["version_before"],"changed program pair")
    t = last["turn"]
    original = old["turns"][t-1]
    matched = original["visible_sha"]==last["visible_sha"]
    if matched:
        point = trace["trace"][t-first["turn"]-1]
        require(point["turn"]==t and point["y"]==last["actual"],"mismatched feedback")
        changed,a,b = point["changed"],point["active"],point["candidate"]
    else:
        source,_,_ = candidate(key,old,index)
        seat = case["evaluated_seat"]
        with native.opening(case) as (env,state):
            for step in old["turns"][:index]+record["steps"]:
                obs = native.prompt.observation(env,state,seat,step["turn"])
                require(sha(dump(obs))==step["visible_sha"],"different history on resumption")
                if step["turn"]==1:
                    initial = obs["state"]
                if step["turn"]==t:
                    break
                native.games.advance(env,state,seat,step["move"])
        files = batch.selected("rhs")
        with Policy("rhs",files,after_move=False) as current, Policy(
                "rhs",{**files,"rules.py":source},after_move=False) as pending:
            left,right = [p.propose(initial,obs) for p in (current,pending)]
        require(last["initial_suggestion"] in (None,left["move"]),"active recommendation drift")
        changed,a,b = left["move"]!=right["move"],left["p"],right["p"]
    y = last["actual"]
    c = record["reviews"][-1]["comparison"]
    require(c["total"]==t-first["turn"]==c["eligible"],"incomplete review comparison")
    return dict(arm=arm,key=key,opening=record["opening"],turn=t,matching_original=matched,
                previous_n=c["eligible"],prior_gain=round(c["current_brier"]-c["other_brier"],6),
                next_gain=round((a-y)**2-(b-y)**2,10),different_action=changed,
                took_control=last["version"]==first["observed_version"],
                **(dict(review=number[0]+2,still_observing=last["observing_preview"] and
                        last["observed_version"]==first["observed_version"],
                        replaced=last["version"] not in (first["version"],first["observed_version"]),
                        last=review==extra["reviews"][-1]) if number else {}))


def reviews(extended=False):
    arms = ("extended",) if extended else ("offered","prompted")
    items = cases()
    if extended:
        keys = [k for k in items if load(ROOT/"prompted"/(k+".json"))["steps"][-1]["observing_preview"]]
        require(len(keys)==39,"wrong continued panel")
        jobs = [(k,items[k],"extended",i) for k in keys
                for i,_ in enumerate(load(ROOT/"extended"/(k+".json"))["reviews"])]
    else:
        jobs = [(k,entry,arm) for k,entry in items.items() for arm in arms]
    with ThreadPoolExecutor(2) as pool:
        data = [row for row in pool.map(review_point,jobs) if row]
    if extended:
        require(len(data)==len(jobs) and sum(r["last"] for r in data)==39,"incomplete continuation")
    export("later_reviews" if extended else "next_review",data)
    for arm in arms:
        rows = [r for r in data if r["arm"]==arm]
        print(arm,len(rows),"different",sum(r["different_action"] for r in rows),
              "recomputed",sum(not r["matching_original"] for r in rows))


def during(item):
    """Audit silent moves as well as model reviews along the actually observed trajectory."""
    key,(case,old,index) = item
    start = load(ROOT/"prompted"/(key+".json"))
    if not start["steps"][0]["observing_preview"]:
        return []
    steps = list(start["steps"])
    if steps[-1]["observing_preview"]:
        extra = load(ROOT/"extended"/(key+".json"))
        require(extra["prefix"]==sha(dump(start)),"wrong observation window")
        steps += extra["steps"]
    source,_,_ = candidate(key,old,index)
    files = batch.selected("rhs")
    seat = case["evaluated_seat"]
    rows = []
    with native.opening(case) as (env,state), Policy("rhs",files,after_move=False) as active, Policy(
            "rhs",{**files,"rules.py":source},after_move=False) as other:
        for step in old["turns"][:index]+steps:
            t = step["turn"]
            obs = native.prompt.observation(env,state,seat,t)
            require(sha(dump(obs))==step["visible_sha"],"different input")
            if t==1:
                initial = obs["state"]
            if t>start["first"]:
                prev = steps[t-start["first"]-1]
                require(prev["observing_preview"] and prev["observed_version"]==other.version and
                        active.version==step["version_before"],"wrong passive program")
                left,right = [p.propose(initial,obs) for p in (active,other)]
                require(step["initial_suggestion"] in (None,left["move"]),"recommendation changed")
                if step["observing_preview"]:
                    require(step["previous_p"]==right["p"],"passive prediction changed")
                if not step["reasons"]:
                    require(step["move"]==left["move"] and step["program"],"non-program action")
                rows.append(dict(key=key,turn=t,review=bool(step["reasons"]),different=left["move"]!=right["move"],
                    active=left["p"],candidate=right["p"],actual=step["actual"],payoff=step["feedback"][0]["my_payoff"]))
            native.games.advance(env,state,seat,step["move"])
    return rows


def check_during():
    with ThreadPoolExecutor(3) as pool:
        rows = [r for group in pool.map(during,cases().items()) for r in group]
    by_review = {(r["key"],r["turn"]):r["different"] for r in rows if r["review"]}
    previous = [r for f in ("next_review","later_reviews") for r in native.rows(HERE/(f+".csv"))
                if r["arm"]!="offered"]
    require(by_review=={(r["key"],int(r["turn"])):r["different_action"]=="True" for r in previous},
            "review check failed")
    export("observed_moves",rows)
    print("steps",len(rows),"reviews",len(by_review),"different",sum(r["different"] for r in rows))


def fork_disagreement(job):
    """Isolate a single different suggestion, then distinguish a lasting program change."""
    row,(case,old,index) = job
    key,t = row["key"],int(row["turn"])
    first = load(ROOT/"prompted"/(key+".json"))
    path = old["turns"][:index]+first["steps"]
    if t>len(path):
        path += load(ROOT/"extended"/(key+".json"))["steps"]
    files = batch.selected("rhs")
    source,_,_ = candidate(key,old,index)
    base = episode.run(case,files,Continue(path[:t-1]))
    alternate = episode.run(case,{**files,"rules.py":source},Continue(path[:t-1]))
    a,b = base["turns"][t-1],alternate["turns"][t-1]
    require(a["visible_sha"]==b["visible_sha"]==path[t-1]["visible_sha"] and
            a["move"]==path[t-1]["move"]!=b["move"] and not path[t-1]["reasons"] and
            a["actual"]==b["actual"]==path[t-1]["actual"] and
            a["p"]==float(row["active"]) and b["p"]==float(row["candidate"]),"different intervention")
    single = episode.run(case,files,Continue(alternate["turns"][:t]))
    return dict(key=key,opening=old["opening"],turn=t,active_reward=a["feedback"][0]["my_payoff"],
                other_reward=b["feedback"][0]["my_payoff"],active_score=base["score"],
                one_change=single["score"],switch_program=alternate["score"])


def disagreements():
    items = cases()
    jobs = [(r,items[r["key"]]) for r in native.rows(HERE/"observed_moves.csv") if r["different"]=="True"]
    with ThreadPoolExecutor(3) as pool:
        rows = list(pool.map(fork_disagreement,jobs))
    export("disagreements",rows)
    print("forks",len(rows),"conditions",len({r["key"] for r in rows}))


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reviews",action="store_true")
    parser.add_argument("--extended",action="store_true")
    parser.add_argument("--during",action="store_true")
    parser.add_argument("--disagreements",action="store_true")
    args = parser.parse_args()
    if args.disagreements:
        disagreements()
    elif args.during:
        check_during()
    elif args.reviews or args.extended:
        reviews(args.extended)
    else:
        main()
