"""Offline checks of current V4.6 evidence against prior native evaluations. No guest code."""
from copy import deepcopy
import json
from math import isclose
from types import SimpleNamespace

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p46 import opportunity as dev
from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p48.audit import compact
from socialrsi.workspace import branches, ct_offers
from .run import HERE, A, V, fixed, p, price, read, check, sha256_file


def confirm(catalogue, answers, *, item, seat, other, group):
    evidence=ct_offers.preview(catalogue)
    indexed={compact(v):(net,d) for v,net,d,_ in catalogue["proposals"]}
    displayed={compact(r[0]) for r in evidence["shown"]}
    legal={a["offer"]:a for a in answers}
    check(len(legal)==len(answers)==len(indexed)+2 and displayed<=indexed.keys(),"coverage mismatch")
    real_positive,room=[],[]
    for h,r in legal.items():
        if r["action"]!="propose":
            check(catalogue[r["action"]]==int(r["score"]),"terminal score")
            continue
        expected=int(r["net_if_accepted"]) if seat=="P1" else int(r["own_gain_if_deal"])-int(r["fees"])
        check(indexed[h][0]==expected and (seat=="P0" or indexed[h][1]==int(r["distance"])),
              "a visible utility disagrees with the engine")
        if r["score"] and int(r["score"])>0:
            real_positive.append(h)
        if h in displayed and r["score"]:
            room.append(int(r["score"]))
    return dict(item=item,seat=seat,other=other,group=group,allocations=len(legal),
                proposals=len(indexed),positive_if_accepted=evidence["positive"],radius=evidence["distance"],
                shown=len(displayed),open_shown=len(displayed)-len(room),
                best_shown_terminal=max(room) if room else None,
                terminal_positive_proposals=len(real_positive),displayed_positive=len(displayed.intersection(real_positive)),
                accept=evidence["accept"],withdraw=evidence["withdraw"])


def validate_allocations():
    # Recompute solely from model-visible views before joining any answer table.
    m=read(fixed.folder(1)/"frozen_manifest.json")
    pr=p.load_prefix(fixed.LABEL,fixed.ROOT/"runs",m["upstream"],prior_views=True)
    view=p._trial_projection(p.SEATS["ct"](),pr.visible,"P0",2)
    focal=ct_offers.catalogue(view["parameters"],view["public_moves"],"P0")
    inventory=[confirm(focal,rows(fixed.HERE/"actions.csv"),item="ct_b28",seat="P0",other="ToM0",group="low")]
    dev.check_rule()
    options=rows(price.HERE/"receiver_options.csv")
    for task in dev.ct.plan(SimpleNamespace(arms=[A],split="screen")):
        if task.evaluated_seat!="P1":
            continue
        adapter,state=dev.initialize(task)
        adapter.advance_non_evaluated(state,None)
        view=p._trial_projection(adapter,state,"P1",1)
        data=ct_offers.catalogue(view["parameters"],view["public_moves"],"P1")
        answers=[r for r in options if r["item"]==task.item_id and r["other"]==task.other_roles]
        check({r["incoming"] for r in answers}=={compact(view["parameters"]["incoming_offer_for_me"])},"wrong anchor")
        inventory.append(confirm(data,answers,item=task.item_id,seat="P1",other=task.other_roles,group=answers[0]["group"]))
    check(len(inventory)==13 and sum(r["allocations"] for r in inventory)==1052,"missing allocation")
    return inventory,focal,pr.history


def reprice(data,history):
    # Recorded numeric rows only. No model program is executed, no assumption about how it would act.
    options={r["offer"]:r for r in rows(fixed.HERE/"actions.csv")}
    output=[]
    for study,paths,report in (
            ("p48",[fixed.folder(i) for i in range(1,5)],fixed.HERE/"decisions.csv"),
            ("p49",[d for _,_,d in price.jobs()],price.HERE/"episodes.csv")):
        for root,record in zip(paths,rows(report),strict=True):
            if record["arm"]!=V:
                continue
            ep,=p.read_jsonl(root/"episodes.jsonl")
            check(sha256_file(root/ep["trace"])==record["trace_sha256"],"trace changed")
            trace=read(root/ep["trace"])
            if study=="p49":
                check(trace["events"][:2]==history,"different public history")
            prior=None
            for turn in trace["turns"]:
                successful=[e for e in turn["audit"]["bash_audit"] if e.get("comparison") and e["result_delivered"]]
                if turn["turn_idx"]==1:
                    prior=successful[-1]["comparison"] if successful else None
                    continue
                for entry in successful:
                    raw=entry["comparison"]
                    check(raw["cursor"]==2,"not the same decision")
                    table=deepcopy(raw)
                    ct_offers.reconcile(table,data,prior)
                    checks=table["ct_checks"]
                    check(len(branches.preview(table))<=branches.PREVIEW,"oversized preview")
                    for old,new in zip(raw["rows"],table["rows"],strict=True):
                        check(old["action"]==new["action"] and all(
                            k==l and q==r and (k!="propose" or v==w) for
                            (k,q,v),(l,r,w) in zip(old["responses"],new["responses"],strict=True)),
                            "changed action, probability or open continuation")
                    top=lambda tab:max(tab["rows"],key=lambda r:r["expected"])
                    old_top,best=top(raw),top(table)
                    check(sum(isclose(r["expected"],best["expected"]) for r in table["rows"])==1,"tied maximum")
                    key=compact(best["action"]["offer"]) if best["action"]["action"]=="propose" else next(
                        k for k,v in options.items() if v["action"]==best["action"]["action"])
                    output.append(dict(study=study,sample=record["sample"],auto=int(bool(entry.get("scheduled_check"))),
                                       committed=int("comparison_committed" in entry),rows=len(table["rows"]),
                                       corrected=len(checks["corrections"]),same_probabilities=len(checks["same_probabilities"]),
                                       repeats=len(checks["countered"]),top_changed=int(old_top["action"]!=best["action"]),
                                       original_mean=old_top["expected"],new_mean=best["expected"],new_top=key,
                                       actual_if_played=options[key]["score"]))
    return output


if __name__=="__main__":
    inventory,focal,history=validate_allocations()
    effects=reprice(focal,history)
    csv_report(HERE/"offline.csv",inventory)
    csv_report(HERE/"reprice.csv",effects)
    print("verified",sum(r["allocations"] for r in inventory),"allocations,",len(effects),"prior receipts")
    print([(r["study"],r["sample"],r["corrected"],r["top_changed"]) for r in effects])
