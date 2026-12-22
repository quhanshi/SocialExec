"""Post-hoc sensitivity to the value of a counteroffer. Arithmetic only, no model execution."""
from decimal import Decimal
from math import isclose, fsum

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p48.audit import compact
from reports.SocialExec_20261220.p48.sensitivity import visible_estimates
from .run import (HERE, STUDY, RECHECK, old, prior, p, read, restore, check, sha256_file)


def decisions():
    # A given decision may contain multiple successful versions.
    fixed=prior.fixed
    m=read(fixed.folder(1)/"frozen_manifest.json")
    b28=p.load_prefix(fixed.LABEL,fixed.ROOT/"runs",m["upstream"],prior_views=True)
    b32,_=restore()
    for label,folder,prefix in (("p50",prior.HERE,b28),("p52",HERE,b32),("technical",HERE/"technical",b32)):
        for row in rows(folder/"decisions.csv"):
            if row["status"]!="complete" or not int(row["valid_tables"]):
                continue
            i=int(row["slot"])
            root=prior.directory(i) if label=="p50" else STUDY if label=="p52" else RECHECK
            ep,=[r for r in p.read_jsonl(root/"episodes.jsonl") if sha256_file(root/r["trace"])==row["trace_sha256"]]
            turn,=read(root/ep["trace"])["turns"]
            seat=prefix.source["evaluated_seat"]
            view=p._trial_projection(p.SEATS["ct"](),prefix.visible,seat,2)["parameters"]
            truth=(rows(fixed.HERE/"actions.csv") if label=="p50"
                   else [r for r in rows(old.HERE/"b32_options.csv") if r["decision"]=="2"])
            yield label,i,ep["item_id"],ep["arm_alias"],turn,view,truth
    for record,(task,root) in zip(rows(old.HERE/"episodes.csv"),old.jobs(),strict=True):
        if record["status"]!="complete" or not int(record["comparison_tables"]):
            continue
        ep,=p.read_jsonl(root/"episodes.jsonl")
        check(record["trace_sha256"]==sha256_file(root/ep["trace"]),"unverified P51 history")
        adapter,state=old.native.initialize(task)
        adapter.advance_non_evaluated(state,None)
        for t in read(root/ep["trace"])["turns"]:
            num=t["turn_idx"]
            view=p._trial_projection(adapter,state,"P1",num)["parameters"]
            if num==1:
                truth=[r for r in rows(prior.price.HERE/"receiver_options.csv")
                       if r["item"]==task.item_id and r["other"]==task.other_roles]
            else:
                check(task.item_id=="ct_b32" and num==2,"not the same b32 history")
                truth=[r for r in rows(old.HERE/"b32_options.csv") if r["decision"]=="2"]
            yield "p51",int(record["slot"]),task.item_id,task.arm_alias,t,view,truth
            p.branch(adapter,state,p._recorded_action(adapter,state,"P1",
                     dict(outcome=t["audit"]["submitted_action"]["payload"]["action"],
                          offer_for_actor=t["audit"]["submitted_action"]["payload"].get("offer"))))


def rank(table,view,truth):
    native={r["offer"]:r for r in truth}
    by_action={r["action"]:r["offer"] for r in truth if r["action"]!="propose"}
    scored=[]
    for i,r in enumerate(table["rows"],1):
        action=r["action"]
        kind=action["action"]
        key=compact(action["offer"]) if kind=="propose" else by_action[kind]
        probabilities={k:prob for k,prob,u in r["responses"]}
        row=dict(row=i,offer=key,action=kind,prob_accept=probabilities.get("accept"),
                 prob_counter=probabilities.get("propose"),prob_withdraw=probabilities.get("withdraw"))
        # Same probabilities, rule-determined terminal payoffs, exit at our next decision.
        fallback=visible_estimates(row,view,set())["fixed_probability_score"]
        counter=next((v for k,prob,v in r["responses"] if k=="propose"),None)
        check(isclose(fsum(v*prob for k,prob,v in r["responses"]),r["expected"],abs_tol=1e-6),"wrong mean")
        if counter is not None:
            check(isclose(r["expected"]+probabilities["propose"]*(-view["actions_elapsed"]-3-counter),
                          fallback,abs_tol=1e-6),"other terms changed")
        else:
            check(isclose(r["expected"],fallback,abs_tol=1e-6),"terminal drift")
        outcome=native[key]
        value=int(outcome["score"]) if outcome["score"] else None
        scored.append(dict(**row,counter_value=counter,model_mean=r["expected"],exit_on_counter=fallback,
                           native_reply=outcome.get("reply",outcome.get("response")),terminal_score=value))
    return scored


def switchpoint(table):
    """Vary only the leading proposal's acceptance mass. Hold the conditional
    mixture of all other replies fixed. Never read an actual reply or score.
    """
    choices=table["rows"]
    i=max(range(len(choices)),key=lambda k:choices[k]["expected"])
    first=choices[i]
    second=max(r["expected"] for j,r in enumerate(choices) if j!=i)
    result=dict(top_index=i+1,top_mean=first["expected"],runner_up_mean=second,
                accept_probability=None,if_accepted=None,if_not_accepted=None,threshold=None,
                drop_to_tie_pp=None,regime="undefined")
    accept=[(q,u) for label,q,u in first["responses"] if label=="accept"]
    other=[(q,u) for label,q,u in first["responses"] if label!="accept"]
    mass=fsum(q for q,_ in other)
    if first["action"]["action"]!="propose" or not accept or not mass:
        return result
    (prob,net),=accept
    prob/=mass+prob
    residual=fsum(q*u for q,u in other)/mass
    check(isclose(prob*net+(1-prob)*residual,first["expected"],abs_tol=1e-6),"invalid conditional mixture")
    result.update(accept_probability=prob,if_accepted=net,if_not_accepted=residual)
    if min(residual,net)>=second:
        result["regime"]="always_at_least_tied"
    else:
        check(net!=residual,"constant proposal cannot lose rank")
        threshold=(second-residual)/(net-residual)
        check(0<=threshold<=1 and isclose(threshold*net+(1-threshold)*residual,second,abs_tol=1e-6),"root")
        result.update(threshold=threshold,regime="above" if net>residual else "below",
                      drop_to_tie_pp=(prob-threshold)*100 if net>residual else None)
    return result


def collect():
    details,summary,switches=[],[],[]
    for label,slot,item,arm,turn,view,truth in decisions():
        for e in turn["audit"]["bash_audit"]:
            if not e.get("comparison") or not e["result_delivered"]:
                continue
            meta=dict(study=label,slot=slot,item=item,arm=arm,decision=turn["turn_idx"],call=e["call"])
            switches.append(dict(**meta,**switchpoint(e["comparison"])))
            block=rank(e["comparison"],view,truth)
            def top(key):
                maximum=max(r[key] for r in block)
                winner,=[r for r in block if isclose(r[key],maximum)]
                return winner
            before,after=top("model_mean"),top("exit_on_counter")
            idx=e.get("comparison_committed")
            chosen=block[idx] if idx is not None else None
            for r in block:
                details.append(dict(**meta,**r,committed=int(r is chosen)))
            summary.append(dict(**meta,rows=len(block),model_top=before["offer"],model_top_score=before["terminal_score"],
                                fallback_top=after["offer"],fallback_top_score=after["terminal_score"],
                                top_changed=int(after is not before),committed=chosen["offer"] if chosen else None,
                                actual_score=chosen["terminal_score"] if chosen else None))
    return details,summary,switches


def costs():
    result=[]
    for label,path in (("p50",prior.HERE),("p51",old.HERE),("p52",HERE),("technical",HERE/"technical")):
        batch=rows(path/"dispatch.csv")
        for group in ("first","retry"):
            records=[q for q in batch if (q.get("attempt","1")=="1")==(group=="first")]
            if records:
                check(all(q["reported_usd"] and q["unknown_usage"]=="0" for q in records),"missing usage or cost")
                amount=sum(Decimal(q["reported_usd"]) for q in records)
                totals={k:sum(int(q[k]) for q in records) for k in ("requests","input_tokens","cached_input_tokens",
                        "uncached_input_tokens","output_tokens","reasoning_tokens","tokens")}
                result.append(dict(study=label,attempt=group,**totals,reported_usd=f"{amount:.9f}"))
    return result


if __name__=="__main__":
    detail,result,switches=collect()
    billing=costs()
    csv_report(HERE/"estimates.csv",detail)
    csv_report(HERE/"sensitivity.csv",result)
    csv_report(HERE/"thresholds.csv",[
        dict(r,threshold=f'{r["threshold"]:.9f}') if r["threshold"] is not None else r for r in switches
    ])
    csv_report(HERE/"billing.csv",billing)
    print(len(result),"tables",sum(r["top_changed"] for r in result),"ranking changes")
    print(sum(r["requests"] for r in billing),sum(r["tokens"] for r in billing),
          sum(Decimal(r["reported_usd"]) for r in billing))
