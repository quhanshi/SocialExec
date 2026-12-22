"""Descriptive statistics, keeping the paired unit at one CT decision or one RHS window."""
from decimal import Decimal
from statistics import mean, median

from .run import ARMS,check

CODES=("A","D","S","SD")
CONTRASTS=("S_A","SD_D","D_A","SD_S","interaction")


def contrasts(a,d,s,sd):
    return dict(S_A=s-a,SD_D=sd-d,D_A=d-a,SD_S=sd-s,interaction=sd-d-s+a)


def money(values):
    total=sum((Decimal(str(value)) for value in values),Decimal("0"))
    return format(total,".9f")


def paired(trials,names):
    result=[]
    for game,group in sorted({(r["game"],r["group"]) for r in trials}):
        rows=[r for r in trials if (r["game"],r["group"])==(game,group)]
        q={r["arm"]:r for r in rows}
        check(len(rows)==4 and set(q)==set(names.values()) and
              len({(r["case"],r["repeat"]) for r in rows})==1,"unbalanced unit")
        ordered=[q[names[arm]] for arm in ARMS]
        complete=all(r["status"]=="complete" and r.get("score") is not None for r in rows)
        for row in rows:
            row["included"]=int(complete)
        item=dict(game=game,group=group,case=rows[0]["case"],repeat=rows[0]["repeat"],complete=int(complete))
        for field in ("score","tokens","requests","reported_usd"):
            values=[r.get(field) if r["status"]=="complete" else None for r in ordered]
            exact=[Decimal(x) if field=="reported_usd" and x is not None else x for x in values]
            for k,v in zip(CODES,values,strict=True):
                item[field+"_"+k]=v
            diffs=contrasts(*exact) if complete else dict.fromkeys(CONTRASTS)
            item.update({field+"_"+k:money([v]) if isinstance(v,Decimal) else v for k,v in diffs.items()})
        result.append(item)
    return result


def summarize(trials,names):
    rows=[]
    for game in sorted({r["game"] for r in trials}):
        members=[r for r in trials if r["game"]==game and r["included"]]
        for case in ["all"]+sorted({r["case"] for r in members}):
            for arm in ARMS:
                q=[r for r in members if r["arm"]==names[arm] and (case=="all" or r["case"]==case)]
                if not q:
                    continue
                numeric=("decisions","tokens","requests","failed","input_tokens","cached_input_tokens",
                         "uncached_input_tokens","output_tokens","reasoning_tokens","latency_s","elapsed_s",
                         "model_calls","tool_calls","tool_elapsed_s","bash_calls","auto","manual","domain_calls",
                         "domain_ok","skipped_reads","unexecuted","computation","created","modified","removed",
                         "reuse","valid_tables","matched","top_chosen","comparison_failed","overrides",
                         "changed_previews","clipped","default_clipped","delta_chars")
                sums={k:sum(r[k] for r in q) for k in numeric}
                scores=[r["score"] for r in q]
                tokens=sums["tokens"]
                positive=sum(x>0 for x in scores)
                rows.append(dict(game=game,case=case,arm=names[arm],units=len(q),mean_score=mean(scores),
                                 median_score=median(scores),positive=positive,
                                 hits=sum(r["hits"] for r in q) if game=="rhs" else None,
                                 deals=sum(r["deal"] for r in q) if game=="ct" else None,
                                 best=sum(r["score"]==r["best"] for r in q) if game=="ct" else None,
                                 tokens_per_step=tokens/sums["decisions"],
                                 reported_usd=money(r["reported_usd"] for r in q),**sums))
    return rows


def sensitivity(pairs):
    """Leave one complete unit out. With unequal repeats also report equal board means."""
    result=[]
    for game in sorted({p["game"] for p in pairs}):
        units=[p for p in pairs if p["game"]==game and p["complete"]]
        if not units:
            continue
        for omitted in [None]+units:
            keep=[r for r in units if r!=omitted]
            if not keep:
                continue
            cases=sorted({r["case"] for r in keep})
            for weighting in (("unit","board") if game=="ct" and omitted is None else ("unit",)):
                def calc(k):
                    if weighting=="board":
                        return mean(mean(p[k] for p in keep if p["case"]==case) for case in cases)
                    return mean(p[k] for p in keep)
                result.append(dict(game=game,omit=omitted["group"] if omitted else None,weighting=weighting,
                                   units=len(keep),conditions=len(cases),
                                   **{k:calc("score_"+k) for k in CODES+CONTRASTS},
                                   **{"tokens_"+k:calc("tokens_"+k) for k in CONTRASTS}))
    return result


def preview_stats(logs):
    result=[]
    for game in sorted({r["game"] for r in logs})+["all"]:
        subset=[r for r in logs if (game=="all" or r["game"]==game) and r["delivered"] and not r["auto"]]
        for arm in ["all"]+sorted({r["arm"] for r in subset}):
            manual=[r for r in subset if arm=="all" or r["arm"]==arm]
            if not manual:
                continue
            ordinary=[r for r in manual if r["kind"]=="ordinary"]
            requested=[r for r in ordinary if r["requested"] is not None]
            actual=sum(r["chars"] for r in ordinary)
            default=sum(r["default_chars"] for r in ordinary)
            result.append(dict(game=game,arm=arm,manual=len(manual),
                explicit=sum(r["requested"] is not None for r in manual),ordinary=len(ordinary),
                explicit_ordinary=len(requested),changed=sum(r["changed"] for r in requested),
                longer=sum(r["delta_chars"]>0 for r in requested),shorter=sum(r["delta_chars"]<0 for r in requested),
                default_clipped=sum(r["default_clipped"] for r in ordinary),
                clipped=sum(r["clipped"] for r in ordinary),
                restored=sum(r["default_clipped"] and not r["clipped"] for r in ordinary),
                new_clip=sum(r["clipped"] and not r["default_clipped"] for r in ordinary),
                widened_after_clip=sum(r["widened_after_clip"] for r in ordinary),
                wider_same_command=sum(r["wider_same_command"] for r in ordinary),
                read_again=sum(r["read_again"] for r in ordinary),
                actual_chars=actual,default_chars=default,delta_chars=actual-default,
                change_pct=100*(actual/default-1) if default else None))
    return result


def rhs_alignment(turns,comparisons):
    """Latest delivered table per step, evaluated against that simultaneous opponent move only."""
    rows=[]
    for t in turns:
        if t["game"]!="rhs" or not t["valid_tables"]:
            continue
        available=[r for r in comparisons if r["game"]=="rhs" and
                   (r["slot"],r["turn"])==(t["slot"],t["turn"])]
        latest=max(r["call"] for r in available)
        items=[r for r in available if r["call"]==latest]
        chosen=[r for r in items if r["committed"]]
        leaders=[r for r in items if r["highest"]]
        winner=next(x for x in items if x["same_round_payoff"]==1)
        unique=len(leaders)==1
        check(len(items)==2 and len(chosen)<=1 and all(x["same_round_payoff"]==t["score"] for x in chosen),
              "wrong simultaneous action")
        rows.append(dict(slot=t["slot"],case=t["case"],arm=t["arm"],round=t["round"],call=latest,
                         auto=items[0]["auto"],program=items[0]["version"],p_one=items[0]["predicted_one"],
                         leader=leaders[0]["action"] if unique else None,
                         leader_hit=winner["highest"] if unique else None,matched=len(chosen),
                         followed=chosen[0]["highest"] if chosen and unique else None,
                         actual=t["action"],opponent=t["opp"],hit=t["hit"],changed=t["modified"]))
    return rows


def call_costs(trials,events,names):
    """The first physical request per hand versus all later requests, including closing and repair."""
    result=[]
    for game in sorted({r["game"] for r in trials}):
        for arm in names.values():
            include=[t for t in trials if t["included"] and t["game"]==game and t["arm"]==arm]
            if not include:
                continue
            slots={t["slot"] for t in include}
            batch=[r for r in events if r["game"]==game and r["slot"] in slots]
            total=sum(t["tokens"] for t in include)
            check(sum(r["tokens"] for r in batch)==total,"request usage drift")
            for phase in ("first","followup"):
                rows=[r for r in batch if (r["number"]==1)==(phase=="first")]
                usage={k:sum(r[k] for r in rows) for k in ("tokens","input_tokens","output_tokens",
                       "cached_input_tokens","uncached_input_tokens","reasoning_tokens","latency_s","failed")}
                result.append(dict(game=game,arm=arm,phase=phase,requests=len(rows),**usage,
                              token_share=usage["tokens"]/total if total else None,
                              reported_usd=money(r["reported_usd"] for r in rows)))
    return result


def missing_bounds(pairs,catalogues):
    """Post hoc support bounds. No imputation, success model, or equal probability assumption."""
    units=[p for p in pairs if p["game"]=="ct"]
    if not units:
        return []
    result=[]
    for scenario in ("all_native","miss_unique_top_after_text_top"):
        by_group=[]
        for unit in units:
            scores=list(catalogues[unit["case"]].values())
            leaders=max(scores)
            observed=unit["score_A"]
            program=unit["score_S"]
            options=[program] if program is not None else scores
            if (scenario!="all_native" and program is None and observed==leaders and scores.count(leaders)==1):
                options=[x for x in options if x!=leaders]
            text=[observed] if observed is not None else scores
            by_group.append(dict(scenario=scenario,group=unit["group"],case=unit["case"],
                                 observed_A=observed,observed_S=program,
                                 lower_S_A=min(options)-max(text),upper_S_A=max(options)-min(text)))
        result.extend(by_group)
        result.append(dict(scenario=scenario,group="mean",case="all",observed_A=None,observed_S=None,
                           lower_S_A=mean(r["lower_S_A"] for r in by_group),
                           upper_S_A=mean(r["upper_S_A"] for r in by_group)))
    return result
