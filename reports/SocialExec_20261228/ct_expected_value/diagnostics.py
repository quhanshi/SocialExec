"""Scorer-only checks. No requests, no new decisions, no model-visible summaries."""
import argparse
from collections import Counter, defaultdict
from itertools import product
from math import isclose, fsum
from statistics import fmean

from ..ct_compare.playout import route
from .study import ARMS, ROOT, load, native, packets, require, dump
from .offline import HERE, PRIOR, export


def scenario(tag, forecasts):
    past = {r["key"]:r for r in native.rows(PRIOR/(tag+"_games.csv"))}
    observed = {(r["key"],r["arm"]):r for r in native.rows(PRIOR/(tag+"_events.csv"))}
    rows=[]
    for key,packet in packets(tag).items():
        prior=past[key]
        evidence=packet["evidence"]
        raw=evidence["valuation"]
        hyp=raw.get("if_assumed",raw)
        actions=evidence["actions"]
        values=[]
        nets=[]
        for i,a in enumerate(actions):
            arm=("program","draft")[i]
            require(dump(a["move"])==prior[arm+"_move"],"candidate order")
            seen=a.get("hypothetical_only",{}).get("estimates",[])
            fills={x["branch"]:x["continuation"] for x in seen}
            require(set(fills)=={j for j,b in enumerate(a["branches"]) if b["continuation"] is None},
                    "unaccounted continuation")
            branches=a["branches"]
            net=[b["gain"]-b["cost"]+fills.get(j,b["continuation"]) for j,b in enumerate(branches)]
            p=[b["p"] for b in branches]
            expected=fsum(u*w for u,w in zip(net,p,strict=True))
            require(isclose(fsum(p),1) and isclose(expected,hyp["values"][i]["expected"],abs_tol=1e-8),
                    "expected return differs")
            values.append(expected)
            nets.append(net)
            # The following fields are scored after prediction and never used by study.py.
            event=observed[key,arm]
            elapsed=packet["data"]["view"]["actions_elapsed"]
            score=float(event["score"])
            require(score==float(prior[arm]) and event["alias"]=="False","event mismatch")
            direct=event["action"]=="propose"
            counter=event["reply"]=="propose"
            forecasts.append(dict(tag=tag,key=key,option=arm,action=event["action"],
                p_accept=p[0] if direct else None,p_withdraw=p[1] if len(p)>1 else (0 if direct else None),
                p_counter=p[2] if len(p)>2 else (0 if direct else None),
                assumed_later=fills.get(2),estimated_score=expected-elapsed,
                reply=event["reply"],score=score,later_if_counter=score+elapsed+2 if counter else None))
        for crossing in hyp["thresholds"]:
            i,j=crossing["action"],crossing["reference"]
            k,l=crossing["branch"],crossing["balancing_branch"]
            p=[b["p"] for b in actions[i]["branches"]]
            change=crossing["p_at_tie"]-p[k]
            p[k]+=change
            p[l]-=change
            require(min(p)>=-1e-9 and isclose(fsum(u*w for u,w in zip(nets[i],p,strict=True)),
                                               values[j],abs_tol=1e-7),"wrong crossing")
        actual=float(prior["draft"])-float(prior["program"])
        margin=values[-1]-values[0] if len(values)==2 else None
        choice=margin is not None and margin>1e-9
        rows.append(dict(tag=tag,key=key,opening=prior["opening"],seat=prior["seat"],
            candidates=len(actions),known=sum(x["expected"] is not None for x in raw["values"]),
            raw_thresholds=len(raw["thresholds"]),raw_missing=dump(raw["missing_returns"]),
            program_est=values[0],draft_est=values[1] if len(values)>1 else None,
            estimated_delta=margin,thresholds=len(hyp["thresholds"]),draft_actual_delta=actual,
            take_draft=choice,mechanical_delta=actual if choice else 0))
    paired=[r for r in rows if r["candidates"]==2]
    require(len(paired)==(13 if tag=="primary" else 16),"unmatched candidates")
    print(tag,"pairs",len(paired),"raw points",sum(r["known"] for r in rows),
          "pairs with thresholds",sum(bool(r["thresholds"]) for r in paired),
          "draft tied",sum(abs(r["estimated_delta"])<=1e-9 for r in paired),
          "draft higher",sum(r["take_draft"] for r in paired),
          "if mechanical",sum(r["mechanical_delta"] for r in rows))
    return rows


def chosen(tag):
    outcomes=[]
    games=native.rows(HERE/(tag+"_games.csv"))
    inputs=packets(tag)
    for row in games:
        if row["eligible"]!="True":
            continue
        key=row["key"]
        acts=inputs[key]["evidence"]["actions"]
        elapsed=inputs[key]["data"]["view"]["actions_elapsed"]
        for arm in ARMS:
            decision=load(ROOT/"choices"/tag/arm/(key+".json"))
            move=decision["move"]
            path=route(key,move)
            trace=load(path if path.is_file() else ROOT/"branches"/key/path.name)["trace"]
            first=trace["turns"][0]
            direct=first["feedback"][0]["action"]
            reply=first["feedback"][1]["action"] if len(first["feedback"])>1 else None
            obs=int(reply=="accept") if direct=="propose" and reply else None
            score=float(row[arm])
            require(first["move"]==move and score==trace["score"] and first["actual"]==obs,
                    "unmatched continuation")
            if reply=="withdraw" or direct=="withdraw":
                require(score==-elapsed-len(first["feedback"]),"incorrect terminal loss")
            source=next((name for name in ("program","draft") if row[name+"_move"]==dump(move)),"other")
            require((source=="other")==all(a["move"]!=move for a in acts),"unexpected candidate")
            p=decision["p"] if obs is not None else None
            outcomes.append(dict(tag=tag,key=key,arm=arm,paired=len(acts)==2,source=source,
                action=direct,reply=reply,alias=move["action"]!=direct,turns=len(trace["turns"]),
                actual=obs,p=p,brier=(p-obs)**2 if p is not None else None,
                score=score,vs_program=score-float(row["program"])))
    require(len(outcomes)==2*len(inputs),"missing score")
    return outcomes


def summarize(rows):
    for tag in dict.fromkeys(r["tag"] for r in rows):
        for arm in ARMS:
            cases=[x for x in rows if x["tag"]==tag and x["arm"]==arm]
            pred=[r["brier"] for r in cases if r["brier"] is not None]
            out=dict(tag=tag,arm=arm,cases=len(cases),aliases=sum(r["alias"] for r in cases),
                     events=sum(r["actual"] is not None for r in cases),forecasts=len(pred),
                     brier=fmean(pred) if pred else None)
            for src in ("program","draft","other"):
                selected=[r for r in cases if r["source"]==src]
                out[src]=len(selected)
                out[src+"_delta"]=sum(r["vs_program"] for r in selected)
            losses=[r for r in cases if r["vs_program"]<0]
            out["lost_after_withdraw"]=-sum(r["vs_program"] for r in losses if r["reply"]=="withdraw")
            out["lost_elsewhere"]=-sum(r["vs_program"] for r in losses if r["reply"]!="withdraw")
            print(tag,arm,Counter(r["source"] for r in cases),"delta",sum(r["vs_program"] for r in cases))
            yield out


def differences(tag,events):
    """Exploratory checks on sparse, paired differences, after both choices are frozen."""
    by_key={(r["key"],r["arm"]):r for r in events if r["tag"]==tag}
    boards=defaultdict(list)
    swings=[]
    for row in native.rows(HERE/(tag+"_games.csv")):
        key=row["key"]
        a,b=ARMS
        delta=float(row[b])-float(row[a])
        boards[row["opening"]].append(delta)
        if row[a+"_move"]==row[b+"_move"]:
            require(delta==0,"identical moves scored differently")
            continue
        sources=[by_key[key,arm]["source"] for arm in ARMS]
        swings.append(dict(tag=tag,key=key,opening=row["opening"],original_pair=row["disagreed"],
            branches=sources[0],expected_value=sources[1],outside_either="other" in sources,
            branches_score=row[a],expected_value_score=row[b],delta=delta))
    active=[fmean(group) for group in boards.values() if sum(group)]
    # Entire openings are swapped together. Zero differences do not affect the tail probability.
    observed=abs(sum(active))
    tail=sum(abs(sum(d*s for d,s in zip(active,signs)))>=observed
             for signs in product((-1,1),repeat=len(active)))
    summary=dict(tag=tag,boards=len(boards),nonzero_boards=len(active),swaps=2**len(active),
                 two_sided_p=tail/2**len(active),different_actions=len(swings),
                 net=sum(x["delta"] for x in swings),
                 net_outside_either=sum(x["delta"] for x in swings if x["outside_either"]),
                 net_both_listed=sum(x["delta"] for x in swings if not x["outside_either"]))
    return swings,summary


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--scenarios-only",action="store_true")
    parser.add_argument("--repeat",action="store_true")
    opts=parser.parse_args()
    forecasts=[]
    export("scenarios",scenario("primary",forecasts)+scenario("scope",forecasts))
    require(len(forecasts)==112,"candidate coverage")
    export("candidate_forecasts",forecasts)
    if not opts.scenarios_only:
        suffix="_repeat" if opts.repeat else ""
        tags=("primary"+suffix,"scope"+suffix)
        rows=chosen(tags[0])+chosen(tags[1])
        export("events"+suffix,rows)
        export("choices"+suffix,list(summarize(rows)))
        parts=[differences(t,rows) for t in tags]
        export("changed_actions"+suffix,[r for changes,_ in parts for r in changes])
        export("sensitivity_by_board"+suffix,[r for _,r in parts])
