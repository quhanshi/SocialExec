"""Paired descriptive statistics. One fixed history, five adjacent pairs."""
from collections import Counter
from decimal import Decimal
from statistics import mean, median

from reports.SocialExec_20261220.p47.select import check
from reports.SocialExec_20261220.p52.audit import pairing

USAGE = ("requests", "failed", "unknown_usage", "unknown_price", "tokens", "input_tokens",
         "cached_input_tokens", "uncached_input_tokens", "output_tokens", "reasoning_tokens")


def group_summary(records):
    output = []
    for mode in ("near", "expanded"):
        group = [r for r in records if r["mode"] == mode]
        done = [r for r in group if r["status"] == "complete"]
        scores = [r["score"] for r in done]
        usage = {k: sum(r[k] for r in group) for k in USAGE}
        costs = sum(Decimal(r["reported_usd"]) for r in group)
        output.append(dict(mode=mode, planned=len(group), terminal=len(done),
                           mean=mean(scores) if scores else None, median=median(scores) if scores else None,
                           deals=sum(r["deal"] for r in done), positive=sum(x>0 for x in scores),
                           chosen_added=sum(r["chosen_added"] for r in done),
                           chosen_best=sum(r["chosen_best"] for r in done),
                           printed_best=sum(r["printed_best"] for r in done),
                           retained_best=sum(r["retained_best"] for r in done),
                           used_comparison=sum(bool(r["valid_tables"]) for r in done),
                           table_has_best=sum(bool(r["table_has_best"]) for r in done),
                           chose_table_top=sum(bool(r["chose_table_top"]) for r in done),
                           tools=sum(r["tools"] or 0 for r in group), **usage, reported_usd=f"{costs:.9f}"))
    return output


def paired(records):
    check(len({(r["pair"],r["mode"]) for r in records})==len(records), "replacement in pairing")
    out = pairing(records)
    for pair in out:
        group = {r["mode"]: r for r in records if r["pair"]==pair["pair"]}
        a,b = group["near"],group["expanded"]
        pair.update(first="near" if a["slot"]<b["slot"] else "expanded",
                    near_offer=a["offer"], expanded_offer=b["offer"], near_usd=a["reported_usd"],
                    expanded_usd=b["reported_usd"],
                    token_change=b["tokens"]-a["tokens"] if pair["complete"] else None,
                    usd_change=str(Decimal(b["reported_usd"])-Decimal(a["reported_usd"])) if pair["complete"] else None)
    return out


def sensitivity(pairs):
    complete = [r for r in pairs if r["complete"]]
    output = []
    for excluded in [None] + [r["pair"] for r in complete]:
        kept = [r for r in complete if r["pair"]!=excluded]
        delta = [r["delta"] for r in kept]
        cost = {}
        for unit in ("tokens","usd"):
            a,b = (sum((Decimal(r[mode+"_"+unit]) for r in kept), Decimal(0))
                   for mode in ("near","expanded"))
            cost.update({"near_"+unit:a, "expanded_"+unit:b,
                         unit+"_change_pct":round(100*(b/a-1),3) if a else None})
        output.append(dict(excluded_pair=excluded, n=len(kept),
                           near_mean=mean(r["near"] for r in kept) if kept else None,
                           expanded_mean=mean(r["expanded"] for r in kept) if kept else None,
                           mean_delta=mean(delta) if delta else None, median_delta=median(delta) if delta else None,
                           wins=sum(x>0 for x in delta),ties=delta.count(0),losses=sum(x<0 for x in delta),**cost))
    return output


def choices(records):
    counts = Counter((r["mode"],r["action"],r["offer"],r["score"],r["chosen_added"],r["chosen_best"])
                     for r in records if r["status"]=="complete")
    return [dict(mode=k[0],action=k[1],offer=k[2],score=k[3],in_added_set=k[4],best=k[5],n=n)
            for k,n in sorted(counts.items())]


def candidate_counts(records, estimates, truth, near, expanded):
    """Count opportunities once per matched decision even if a model revises its program."""
    outputs=[]
    selected={r["slot"]:r for r in records}
    options={r["offer"]:r for r in truth}
    observed=set(r["offer"] for r in records)
    compared={(r["slot"],r["offer"]) for r in estimates if r["slot"] in selected}
    for key in [*expanded,*sorted((observed | {v for _,v in compared})-set(expanded))]:
        row=options[key]
        event=dict(offer=key,action=row["action"],near_shown=int(key in near),
                   expanded_shown=int(key in expanded),net_if_accepted=row["net_if_accepted"],
                   native_reply=row["reply"],native_score=int(row["score"]))
        for mode in ("near","expanded"):
            subset=[r for r in records if r["mode"]==mode]
            event[mode+"_compared"]=sum((r["slot"],key) in compared for r in subset)
            event[mode+"_submitted"]=sum(r["offer"]==key for r in subset)
        outputs.append(event)
    return outputs
