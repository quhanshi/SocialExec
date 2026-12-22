"""P57 descriptive contrasts. A repeat is a sampling unit at one fixed CT history."""
from collections import defaultdict
from decimal import Decimal
from statistics import mean, median

from reports.SocialExec_20261220.p56 import stats as previous
from .run import REVISIONS, check


COUNTS = previous.SUMS + (
    "tried", "attempts", "rejected", "non_tied", "non_tied_tables", "copied", "tied_tables", "zero_tables",
    "strict_top", "matched_non_tied", "deal", "selected_best", "best_in_table", "best_ranked_first",
    "best_holding_in_output", "positive", "overrides", "first_cached", "later_cached",
    "first_state", "print_calls", "scripts", "computed", "cap_used", "missing_execution",
    "tried_upper", "priced_best_shown", "priced_best_chosen",
    "first_state_chars", "default_clipped", "priced_best_default", "priced_best_added",
)
DIFFS = ("score", "deal", "tried", "with_table", "non_tied", "best_in_table", "selected_best",
         "requests", "tool_calls", "inspections", "tokens", "reported_usd")


def paired(trials):
    groups = defaultdict(list)
    for r in trials:
        groups[r["pair"]].append(r)
    output = []
    for pair, members in sorted(groups.items()):
        check(len(members)==2 and {v["revision"] for v in members}==set(REVISIONS) and
              len({(v["case"],v["decision"],v["arm"],v["first_revision"]) for v in members})==1,
              "invalid pair")
        a,b = sorted(members,key=lambda v:v["revision"])
        valid = all(r["status"]=="complete" and r.get("score") is not None and not r["unknown_usage"]
                    and not r["unknown_price"] for r in members)
        for r in members:
            r["included"] = int(valid)
        row = dict(pair=pair, first_revision=a["first_revision"], complete=int(valid),
                   choice_13=a.get("choice"), choice_14=b.get("choice"))
        for field in DIFFS:
            x,y = (r.get(field) if r["status"]=="complete" else None for r in (a,b))
            row[field+"_13"], row[field+"_14"] = x,y
            row["delta_"+field] = (None if not valid else str(Decimal(y)-Decimal(x))
                                   if field=="reported_usd" else y-x)
        output.append(row)
    return output


def summarize(trials):
    output = []
    for version in REVISIONS:
        sample = [r for r in trials if r["revision"]==version]
        items = [r for r in sample if r["included"]]
        omitted = [r for r in sample if not r["included"]]
        scores = [r["score"] for r in items]
        counts = {k:sum(r[k] for r in items) for k in COUNTS}
        output.append(dict(revision=version, scheduled=len(sample), decisions=len(items),
            mean_score=mean(scores) if scores else None, median_score=median(scores) if scores else None,
            reported_usd=str(sum(Decimal(r["reported_usd"]) for r in items)), **counts,
            excluded_requests=sum(r["requests"] for r in omitted), excluded_tokens=sum(r["tokens"] for r in omitted),
            excluded_reported_usd=str(sum(Decimal(r["reported_usd"]) for r in omitted))))
    return output


def sensitivity(pairs):
    rows = [r for r in pairs if r["complete"]]
    output = []
    for omit in ["none", *(r["pair"] for r in rows)]:
        kept = [r for r in rows if r["pair"]!=omit]
        if not kept:
            continue
        scores = [r["delta_score"] for r in kept]
        output.append(dict(omitted_pair=omit, pairs=len(kept), mean_delta=mean(scores),
            wins=sum(v>0 for v in scores), ties=scores.count(0), losses=sum(v<0 for v in scores),
            delta_attempted=sum(r["delta_tried"] for r in kept), delta_distinct=sum(r["delta_non_tied"] for r in kept),
            delta_best=sum(r["delta_selected_best"] for r in kept), delta_tokens=sum(r["delta_tokens"] for r in kept),
            delta_reported_usd=str(sum(Decimal(r["delta_reported_usd"]) for r in kept))))
    return output


def choices(trials):
    groups = defaultdict(list)
    for r in trials:
        if r["included"]:
            groups[r["revision"],r["choice"],r["score"],r["deal"]].append(r)
    return [dict(revision=v,holding=h,score=s,deal=d,count=len(g),pairs=" ".join(str(r["pair"]) for r in g),
                 with_table=sum(r["with_table"] for r in g),non_tied=sum(r["non_tied"] for r in g),
                 matched=sum(r["matched"] for r in g))
            for (v,h,s,d),g in sorted(groups.items(),key=lambda x:(x[0][0],-x[0][2],x[0][1]))]
