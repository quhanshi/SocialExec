"""Offline coverage only. Resolve at most one opponent move and keep open outcomes censored."""
from copy import deepcopy
from itertools import product
import json
from types import SimpleNamespace

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p46 import opportunity as dev
from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p48 import run as fixed
from reports.SocialExec_20261220.p48.audit import compact
from .nearby import nearby
from .run import HERE, A, p, check, read


def focal():
    m = read(fixed.folder(1)/"frozen_manifest.json")
    prefix = p.load_prefix(fixed.LABEL,fixed.ROOT/"runs",m["upstream"],prior_views=True)
    view = p.SEATS["ct"]().shell_projection(prefix.visible,"P0",2)["parameters"]
    # All candidate holdings and potential own gains are fixed before reading any outcomes.
    proposed = nearby(view)
    outcomes = {r["offer"]:r for r in rows(fixed.HERE/"actions.csv")}
    checks = []
    for row in proposed:
        key = compact(row["offer"])
        original = outcomes[key]
        check(original["action"]=="propose" and int(original["own_gain_if_deal"]) == row["own_gain"],
              "visible path calculation disagrees with native engine")
        checks.append(dict(**row,observed_if_played=original["response"],score=original["score"]))
    return proposed, checks


def evaluate(adapter,state,task,group):
    seat = task.evaluated_seat
    view = adapter.shell_projection(state,seat,1)["parameters"]
    check(adapter.current_actor(state)==seat=="P1" and view["can_accept"] and view["actions_elapsed"]==1,
          "need P1 first offer")
    proposed = nearby(view)
    keyed = {tuple(r["offer"]):r for r in proposed}
    known = dict(item=task.item_id,seat=seat,other=task.other_roles,group=group,
                 incoming=compact(view["incoming_offer_for_me"]))
    branch = []
    for vec in product(*(range(n+1) for n in view["total_chip_pool"])):
        if list(vec)==view["incoming_offer_for_me"]:
            payload = dict(action="accept")
        elif list(vec)==view["own_initial_chips"]:
            payload = dict(action="withdraw")
        else:
            payload = dict(action="propose",offer=list(vec))
        replica = deepcopy(state)
        move,error,_ = adapter.parse_action(replica,seat,json.dumps(payload))
        check(move and move.payload == payload, error or "noncanonical offer")
        step = p.branch(adapter,replica,move)
        check(step["action"]["offer_for_actor"]==list(vec), "wrong holding")
        if vec in keyed:
            check(payload["action"]=="propose" and keyed[vec]["own_gain"]==step["focal_gain"],
                  "visible proposal gain drift")
        score = step["terminal_score"]
        check(step["terminal"] == (score is not None), "open alternative with a score")
        if score is not None:
            gross = step["focal_gain"] if step["deal_reached"] else 0
            check(score==gross-replica.actions_count, "native net score mismatch")
        branch.append(dict(**known,offer=compact(vec),action=payload["action"],one_chip=int(vec in keyed),
                           distance=sum(abs(x-y) for x,y in zip(view["incoming_offer_for_me"],vec,strict=True)),
                           own_gain=step["focal_gain"],reply=(step["reply"] or {}).get("outcome"),
                           net_if_accepted=step["focal_gain"]-3 if payload["action"]=="propose" else None,
                           terminal=int(step["terminal"]),score=int(score) if score is not None else None))
    check(sum(r["one_chip"] for r in branch)==len(proposed), "incomplete candidate check")
    always = [r["score"] for r in branch if r["action"]!="propose"]
    check(len(always)==2 and None not in always, "accept or withdraw missing")
    good = [r for r in branch if r["action"]=="propose" and r["score"] is not None and r["score"]>0]
    hits = [r for r in good if r["one_chip"]]
    return dict(**known,allocations=len(branch),proposals=len(branch)-2,
                open=sum(not r["terminal"] for r in branch),one_chip=len(proposed),
                one_chip_profitable_if_accepted=sum(r["net_if_accepted"]>0 for r in proposed),
                positive_terminal_proposals=len(good),covered_positive=len(hits),best_accept_or_exit=max(always),
                best_with_one_chip=max(always+[r["score"] for r in branch if r["terminal"] and r["one_chip"]]),
                best_immediate=max(r["score"] for r in branch if r["terminal"])),branch


def collect():
    dev.locked()
    dev.check_rule()
    groups = {(r["item"],r["other"]):r["group"] for r in rows(dev.HERE/"ct_opportunity.csv") if r["seat"]=="P1"}
    details,summary = [],[]
    for task in dev.ct.plan(SimpleNamespace(arms=[A],split="screen")):
        if task.evaluated_seat!="P1":
            continue
        adapter,state = dev.initialize(task)
        adapter.advance_non_evaluated(state,None)
        row,branches = evaluate(adapter,state,task,groups.pop((task.item_id,task.other_roles)))
        summary.append(row)
        details.extend(branches)
    check(not groups and len(summary)==12,"missing receiving condition")
    return summary,details


def distances(summary,details):
    """Post-hoc coverage by edit distance. Keep ongoing negotiations out of terminal scores."""
    proposals = [r for r in details if r["action"]=="propose"]
    relevant = {(r["item"],r["other"]):r for r in summary if r["positive_terminal_proposals"]}
    output = []
    for radius in range(1,max(r["distance"] for r in proposals)+1):
        selected = [r for r in proposals if r["distance"]<=radius]
        if radius==1:
            check(all(bool(r["one_chip"])==(r["distance"]==1) for r in proposals),"proposal radius drift")
        viable = [r for r in selected if r["net_if_accepted"]>0]
        hits = [r for r in viable if r["terminal"] and r["score"]>0]
        covered = {(r["item"],r["other"]) for r in hits}
        check(covered.issubset(relevant),"unexpected positive condition")
        output.append(dict(max_chip_changes=radius,proposals=len(selected),positive_if_accepted=len(viable),
                           actual_accept=len(hits),actual_withdraw=sum(r["reply"]=="withdraw" for r in viable),
                           still_open=sum(not r["terminal"] for r in viable),conditions_covered=len(covered),
                           conditions_with_positive_proposal=len(relevant)))
    return output


if __name__=="__main__":
    proposed,checks=focal()
    summary,details=collect()
    with (HERE/"nearby_visible.json").open("w",encoding="utf8",newline="\n") as f:
        json.dump(proposed,f,ensure_ascii=False,indent=2)
        f.write("\n")
    csv_report(HERE/"nearby_outcomes.csv",checks)
    csv_report(HERE/"receiver_coverage.csv",summary)
    csv_report(HERE/"receiver_options.csv",details)
    csv_report(HERE/"distance.csv",distances(summary,details))
    print(len(summary),"receiving conditions",len(details),"holdings")
