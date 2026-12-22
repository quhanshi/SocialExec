"""Evaluation only. Enumerate one native reply from both real V4.6 histories on b32."""
from copy import deepcopy
from itertools import product
import json

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p46.opportunity import check_rule
from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p48.audit import compact
from socialrsi.workspace import ct_offers
from .run import HERE, NEW, check, jobs, native, p, read, sha256_file, prior


def play(adapter,state,payload):
    move,error,_=adapter.parse_action(state,"P1",json.dumps(payload))
    check(move and move.payload==payload,error or "noncanonical action")
    return p.branch(adapter,state,move)


def frames():
    """The history used to price a candidate contains no responses to that candidate."""
    record,=[r for r in rows(HERE/"episodes.csv") if r["item"]=="ct_b32" and r["arm"]==NEW]
    task,root=jobs()[int(record["slot"])-1]
    episode,=p.read_jsonl(root/"episodes.jsonl")
    check(record["status"]=="complete" and task.item_id==record["item"] and task.arm_alias==NEW and
          sha256_file(root/episode["trace"])==record["trace_sha256"],"unverified b32 trace")
    trace=read(root/episode["trace"])
    adapter,state=native.initialize(task)
    adapter.advance_non_evaluated(state,None)
    for index,t in enumerate(trace["turns"],1):
        check(adapter.current_actor(state)=="P1" and t["turn_idx"]==index and
              state.events==trace["events"][:len(state.events)],"history drift")
        proj=p._trial_projection(adapter,state,"P1",index)
        data=ct_offers.catalogue(proj["parameters"],proj["public_moves"],"P1")
        ev=ct_offers.preview(data)
        audit=t["audit"]
        check(all(audit["ct_offer_evidence"][k]==v for k,v in ev.items()),"incorrect preview")
        yield adapter,state,proj["parameters"],data,audit,index
        play(adapter,state,audit["submitted_action"]["payload"])
    check(adapter.is_terminal(state) and state.events==trace["events"],"wrong final state")


def evaluate(adapter,state,view,data,audit,index,best_joint):
    check(view["rules"]["action_cost"]==1 and view["can_accept"] and not data["expires"],"wrong protocol")
    incoming=view["incoming_offer_for_me"]
    shown={tuple(r[0]) for r in ct_offers.preview(data)["shown"]}
    offers={tuple(h):(net,d) for h,net,d,_ in data["proposals"]}
    chosen=audit["submitted_action"]["payload"]
    compared=[r["action"] for e in audit["bash_audit"] if e.get("comparison") and e["result_delivered"]
              for r in e["comparison"]["rows"]]
    answers=[]
    for vec in product(*(range(n+1) for n in view["total_chip_pool"])):
        if list(vec)==incoming:
            act=dict(action="accept")
        elif list(vec)==view["own_initial_chips"]:
            act=dict(action="withdraw")
        else:
            act=dict(action="propose",offer=list(vec))
        copy=deepcopy(state)
        step=play(adapter,copy,act)
        score=step["terminal_score"]
        check(step["action"]["offer_for_actor"]==list(vec) and step["terminal"]==(score is not None),"bad branch")
        if score is not None:
            check(score==(step["focal_gain"] if step["deal_reached"] else 0)-copy.actions_count,"bad net score")
        d=sum(abs(x-y) for x,y in zip(vec,incoming,strict=True))
        if act["action"]=="propose":
            check(offers[vec]==(step["focal_gain"]+data["decline"],d),"incorrect own payoffs")
        else:
            check(score==data[act["action"]] and vec not in offers,"overlapping aliases")
        answers.append(dict(item="ct_b32",seat="P1",other="ToM0",decision=index,incoming=compact(incoming),
                            offer=compact(list(vec)),action=act["action"],distance=d,
                            net_if_accepted=offers[vec][0] if vec in offers else None,
                            shown=int(vec in shown),compared=int(act in compared),chosen=int(act==chosen),
                            reply=(step["reply"] or {}).get("outcome"),terminal=int(step["terminal"]),
                            score=int(score) if score is not None else None))
    check(len(answers)==len(offers)+2 and sum(r["shown"] for r in answers)==len(shown),"missing holdings")
    best=max(r["score"] for r in answers if r["terminal"])
    # A fresh proposal takes at least two actions to agree. The fixed opponent
    # never takes a nonpositive gross gain. A later deal can only cost more.
    bound=max(data["accept"],data["withdraw"],best_joint+data["decline"])
    check(best==bound,"highest immediate outcome may not be the game maximum")
    top=[r for r in answers if r["score"]==best]
    played,=[r for r in answers if r["chosen"]]
    near=[r for r in answers if r["shown"]]
    positive=[r for r in answers if r["score"] is not None and r["score"]>0]
    table=[r for r in answers if r["compared"]]
    record=dict(decision=index,allocations=len(answers),proposals=len(offers),incoming=compact(incoming),
                positive_if_accepted=sum(x[0]>0 for x in offers.values()),open=sum(not r["terminal"] for r in answers),
                terminal_positive=len(positive),shown=len(near),open_shown=sum(not r["terminal"] for r in near),
                positive_shown=sum(r["shown"] for r in positive),compared=len(table),
                open_compared=sum(not r["terminal"] for r in table),
                best_compared_terminal=max((r["score"] for r in table if r["terminal"]),default=None),
                maximum=best,nearest_max_distance=min(r["distance"] for r in top),
                witnesses=len(top),witness=top[0]["offer"],witness_shown=top[0]["shown"],witness_compared=top[0]["compared"],
                chosen=played["offer"],reply=played["reply"],score=played["score"])
    return record,answers


def main():
    check_rule()
    limit,=[r for r in rows(HERE/"limits.csv") if r["item"]=="ct_b32" and r["other"]=="ToM0"]
    baseline={r["offer"]:r for r in rows(prior.price.HERE/"receiver_options.csv")
              if r["item"]==limit["item"] and r["other"]==limit["other"]}
    summary,details=[],[]
    for frame in frames():
        row,options=evaluate(*frame,int(limit["best_joint_gross"]))
        if row["decision"]==1:
            fields=("action","distance","net_if_accepted","terminal","reply","score","incoming")
            check(all(all(baseline[o["offer"]][k]==("" if o[k] is None else str(o[k])) for k in fields)
                      for o in options),"P49 first-response mismatch")
        summary.append(row)
        details.extend(options)
    csv_report(HERE/"b32_options.csv",details)
    csv_report(HERE/"b32_summary.csv",summary)
    print(summary)


if __name__=="__main__":
    main()
