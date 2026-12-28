"""Offline sensitivity to repeated drafts and to pairing a fixed offer with another proposal."""
from collections import defaultdict
from math import isclose
from statistics import fmean
from .score import HERE, BLIND, BASE, native, frozen, require, export


def summarize(label, groups):
    # Average the losses, never pool the original probabilities from different drafts.
    for name in (*BASE, *BLIND):
        def mean(field):
            return fmean(fmean(float(r[field]) for r in rows) for rows in groups)
        yield dict(group=label, pairs=len(groups), seats=len({g[0]["key"] for g in groups}),
                   boards=len({g[0]["opening"] for g in groups}), arm=name,
                   brier=mean(name+"_brier"), mean_over_program=mean(name)-mean("program"),
                   mean_over_separate=mean(name)-mean("separate"))


def components(label, groups):
    """For two uncertain actions, split squared error into level and difference."""
    dual = [g for g in groups if g[0]["events"]=="2"]
    for arm in (*BASE, *BLIND):
        levels, gaps, errors, ranks = [], [], [], []
        for repeats in dual:
            terms = []
            for r in repeats:
                a,b = (float(r[arm+"_"+who+"_p"])-float(r[who+"_actual"]) for who in ("program","draft"))
                level, gap = ((a+b)/2)**2, ((a-b)/2)**2
                loss = float(r[arm+"_brier"])
                require(isclose(level+gap,loss,abs_tol=1e-10),"Brier decomposition failed")
                terms.append((level,gap,loss))
            for column, target in zip(zip(*terms), (levels,gaps,errors)):
                target.append(fmean(column))
            if repeats[0][arm+"_rank"]:
                ranks.append(fmean(r[arm+"_rank"]=="right" for r in repeats))
        yield dict(group=label,pairs=len(dual),arm=arm,level=fmean(levels),difference=fmean(gaps),
                   brier=fmean(errors),one_accepted=len(ranks),rank_accuracy=fmean(ranks))


def run():
    pairs, index = frozen()
    by_id = defaultdict(list)
    by_seat = defaultdict(list)
    for row in native.rows(HERE/"results_games.csv"):
        if row["uid"]:
            require(index[row["sample"],row["key"]]==row["uid"], "unexpected pair")
            by_id[row["uid"]].append(row)
    require(len(by_id)==46 and sum(map(len,by_id.values()))==90,"incomplete pairs")
    checks = []
    for group in ("fresh","extra","all"):
        cases = [by_id[p["uid"]] for p in pairs if group in ("all",p["group"])]
        checks.extend(summarize(group,cases))
    export("results_unique",checks)
    decomposition=[]
    for group in ("all","extra","main"):
        cases = [by_id[p["uid"]] for p in pairs if group=="all" or p["group"]==group]
        if group=="main":
            cases = [[r for r in rows if r["sample"]=="fresh"] for rows in by_id.values()
                     if any(r["sample"]=="fresh" for r in rows)]
        decomposition.extend(components(group,cases))
    export("results_probability_components",decomposition)
    for pair in pairs:
        rows = by_id[pair["uid"]]
        cols = ("opening","program","draft","program_actual","draft_actual",*BLIND,
                "first_program_p","swap_program_p","average_program_p")
        require(all(row[k]==rows[0][k] for row in rows for k in cols),"different matched outcomes")
        by_seat[pair["key"]].append((pair["data"],rows[0]))
    spans = []
    for key, items in sorted(by_seat.items()):
        if len(items)<2:
            continue
        base, first = items[0]
        for data, row in items:
            require(data["view"]==base["view"] and data["history"]==base["history"] and
                    data["candidates"][0]==base["candidates"][0] and
                    base["candidates"][0]["forecast_required"],"different context")
            require(all(first[t]==row[t] for t in ("program_actual","program","opening","separate_program_p")),
                    "different program action or outcome")
        values = [float(row["average_program_p"]) for _, row in items]
        spans.append(dict(key=key, pairs=len(items), true_reply=first["program_actual"],
                          original=first["separate_program_p"], low=min(values), high=max(values),
                          spread=max(values)-min(values)))
    require(len(spans)==12,"unexpected repeat count")
    export("results_fixed_offer",spans)
    print("matched",len(spans),"mean range",fmean(r["spread"] for r in spans))


if __name__=="__main__":
    run()
