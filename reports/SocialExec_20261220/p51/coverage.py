"""Post-hoc preview coverage. No LLM requests. Only the scorer sees actual replies."""
from copy import deepcopy
from types import SimpleNamespace

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p46 import opportunity as dev
from reports.SocialExec_20261220.p47.reach import execute
from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p48.audit import compact
from socialrsi.workspace import ct_offers
from .counter import frames
from .run import A, HERE, check, p, prior, read


def previews(data):
    """The only input here is the CT catalogue computed from the focal seat."""
    current=ct_offers.preview(data)["shown"]
    ordered=sorted((r for r in data["proposals"] if r[1]>0),key=lambda r:(r[2],r[0]))
    smallest=min((sum(r[0]) for r in ordered),default=None)
    extra=[r for r in ordered if sum(r[0])==smallest and r not in current]
    combined=(current+extra)[:ct_offers.PREVIEW_ROWS]
    check(ct_offers.preview(data,include_small=True)["shown"]==combined,"inconsistent expanded preview")
    control=ordered[:len(combined)]
    check(current==control[:len(current)],"distance order")
    return dict(near=current,near_same_n=control,near_and_small=combined)


def openings(adapter,state,data):
    # P0 first move has no incoming offer. Withdrawal is its own allocation.
    vec=adapter.shell_projection(state,"P0",1)["parameters"]["own_initial_chips"]
    options=[(vec,dict(action="withdraw"),data["withdraw"])]
    options.extend((h,dict(action="propose",offer=h),net) for h,net,d,c in data["proposals"])
    results=[]
    for h,payload,net in options:
        step=execute(adapter,deepcopy(state),payload)
        check(step["action"]["offer_for_actor"]==h and step["action"]["outcome"]==payload["action"],"alias")
        proposal=payload["action"]=="propose"
        check(not proposal or net==step["focal_gain"]+data["decline"],"P0 own utility")
        check(step["terminal"]==(step["terminal_score"] is not None),"censored score")
        if step["terminal"]:
            realized=(net if step["deal_reached"] or not proposal else data["decline"])
            check(step["terminal_score"]==realized,"P0 payoff mismatch")
        results.append(dict(offer=compact(h),action=payload["action"],net_if_accepted=net if proposal else None,
                            reply=(step["reply"] or {}).get("outcome"),
                            score=int(step["terminal_score"]) if step["terminal"] else None))
    return results


def cases():
    for task in dev.ct.plan(SimpleNamespace(arms=[A],split="screen")):
        adapter,state=dev.initialize(task)
        seat=task.evaluated_seat
        if seat=="P1":
            adapter.advance_non_evaluated(state,None)
        view=p._trial_projection(adapter,state,seat,1)
        data=ct_offers.catalogue(view["parameters"],view["public_moves"],seat)
        choices=previews(data)
        if seat=="P1":
            truth=[r for r in rows(prior.price.HERE/"receiver_options.csv")
                   if r["item"]==task.item_id and r["other"]==task.other_roles]
            check({r["incoming"] for r in truth}=={compact(view["parameters"]["incoming_offer_for_me"])},"wrong opener")
        else:
            truth=openings(adapter,state,data)
        yield seat+"_first",task.item_id,seat,task.other_roles,data,choices,truth
    fixed=prior.fixed
    m=read(fixed.folder(1)/"frozen_manifest.json")
    pr=p.load_prefix(fixed.LABEL,fixed.ROOT/"runs",m["upstream"],prior_views=True)
    view=p._trial_projection(p.SEATS["ct"](),pr.visible,"P0",2)
    data=ct_offers.catalogue(view["parameters"],view["public_moves"],"P0")
    choices=previews(data)
    truth=rows(fixed.HERE/"actions.csv")
    for r in truth:
        if r["action"]=="propose":
            r["net_if_accepted"]=int(r["own_gain_if_deal"])-int(r["fees"])
    yield "counter","ct_b28","P0","ToM0",data,choices,truth
    for _,_,_,data,_,index in frames():
        if index==2:
            choices=previews(data)
            truth=[r for r in rows(HERE/"b32_options.csv") if r["decision"]=="2"]
            yield "counter","ct_b32","P1","ToM0",data,choices,truth


def evaluate(scope,item,seat,other,data,choices,truth):
    base=dict(scope=scope,item=item,seat=seat,other=other)
    scores={r["offer"]:int(r["score"]) if r["score"] not in (None,"") else None for r in truth}
    direct=[scores[r["offer"]] for r in truth if r["action"]!="propose"]
    check(len(scores)==len(truth) and sorted(direct)==sorted(v for v in (data["accept"],data["withdraw"])
                                                             if v is not None),"immediate native actions")
    price={r["offer"]:int(r["net_if_accepted"]) for r in truth if r["action"]=="propose"}
    check(price=={compact(h):net for h,net,_,_ in data["proposals"]},"catalogue coverage")
    positive={k:v for k,v in scores.items() if k in price and v is not None and v>0}
    maximum=max(positive.values(),default=None)
    top={k for k,v in positive.items() if v==maximum}
    best=max(v for v in scores.values() if v is not None)
    details=[]
    for name,shown in choices.items():
        keys=[compact(h) for h,_,_,_ in shown]
        check(len(keys)==len(set(keys))<=8 and all(price[k]>0 for k in keys),"bad preview")
        achieved=max(direct+[scores[k] for k in keys if scores[k] is not None])
        details.append(dict(**base,preview=name,rows=len(keys),open_shown=sum(scores[k] is None for k in keys),
                            terminal_positive=len(positive),positive_shown=len(set(keys)&positive.keys()),
                            best_proposal=maximum,shows_best_proposal=int(bool(top.intersection(keys))) if top else None,
                            best_immediate=best,shown_plus_direct=achieved,gap=best-achieved,
                            holdings=compact([r[0] for r in shown])))
    return details


def main():
    dev.check_rule()
    details,first=[],[]
    for case in cases():
        group,item,seat,other,_,_,truth=case
        details.extend(evaluate(*case))
        if group=="P0_first":
            first.extend(dict(item=item,seat=seat,other=other,**r) for r in truth)
    check(len(details)==26*3 and len(first)==944,"missing decisions")
    totals=[]
    for group in ("P1_first","counter","P0_first"):
        for name in ("near","near_same_n","near_and_small"):
            block=[r for r in details if r["scope"]==group and r["preview"]==name]
            sums={k:sum(r[k] for r in block) for k in ("rows","open_shown","terminal_positive","positive_shown")}
            totals.append(dict(scope=group,preview=name,cases=len(block),**sums,
                               opportunities=sum(r["best_proposal"] is not None for r in block),
                               best_proposal_covered=sum(r["shows_best_proposal"] or 0 for r in block),
                               best_immediate_covered=sum(r["gap"]==0 for r in block)))
    csv_report(HERE/"p0_options.csv",first)
    csv_report(HERE/"coverage_detail.csv",details)
    csv_report(HERE/"coverage.csv",totals)
    for row in totals:
        print(*row.values())


if __name__=="__main__":
    main()
