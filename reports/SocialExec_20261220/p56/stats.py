"""P56 paired summaries. Only complete pairs enter contrasts. Include all attempts in the ledger."""
from collections import defaultdict
from decimal import Decimal
from .run import check

SUMS = ("requests","model_calls","tool_calls","bash_calls","domain_calls","ordinary","inspections",
        "inspect_chars","queried","used_tool","created","valid_tables","with_table","matched","top_chosen",
        "other_prints","compare_attempts","computation","domain_ok","unexecuted","skipped_reads","broader_inspections",
        "comparison_failed","bash_errors","input_tokens","cached_input_tokens","uncached_input_tokens",
        "output_tokens","reasoning_tokens","tokens","first_input","later_input","first_tokens","later_tokens",
        "clipped","repair","elapsed_s","tool_elapsed_s")
DIFFS = ("score","inspections","requests","tool_calls","valid_tables","comparison_failed","bash_errors",
         "input_tokens","cached_input_tokens","uncached_input_tokens","output_tokens","reasoning_tokens",
         "tokens","reported_usd")


def paired(trials):
    groups = defaultdict(list)
    for r in trials:
        groups[r["game"], r["pair"]].append(r)
    result = []
    for (game, pair), members in groups.items():
        check(len(members)==2 and {v["revision"] for v in members}=={12,13}
              and len({(v["case"],v["decision"],v["arm"],v["p55_inspections"],v["first_revision"])
                       for v in members})==1, "invalid pair")
        a,b = sorted(members,key=lambda v:v["revision"])
        ready = all(v["status"] == "complete" and v["score"] is not None and
                    not v["unknown_price"] and not v["unknown_usage"] for v in members)
        for v in members:
            v["included"] = int(ready)
        row = {k:a[k] for k in ("game","pair","case","decision","arm","p55_inspections","first_revision")}
        row.update(complete=int(ready), action_12=a.get("choice"), action_13=b.get("choice"))
        for field in DIFFS:
            x, y = (v.get(field) if v["status"]=="complete" else None for v in (a,b))
            row[field+"_12"], row[field+"_13"] = x,y
            if not ready:
                delta = None
            elif field == "reported_usd":
                delta = str(Decimal(y)-Decimal(x))
            else:
                delta = y-x
            row["delta_"+field] = delta
        result.append(row)
    return result


def summarize(trials):
    groups = defaultdict(list)
    for r in trials:
        if r["included"]:
            labels = ("all", r["game"], "history_lookup" if r["p55_inspections"] else "history_no_lookup",
                      "S" if r["arm"]=="SocialExec" else "SD",
                      "r"+str(r["first_revision"])+"_first")
            for label in labels:
                groups[label, r["revision"]].append(r)
    result = []
    for (label, revision), items in sorted(groups.items()):
        agg = {k:sum(r[k] for r in items) for k in SUMS}
        total = sum(Decimal(r["reported_usd"]) for r in items)
        result.append(dict(scope=label, revision=revision, decisions=len(items),
            score=sum(r["score"] for r in items) if label in ("ct","rhs") else None,
            hits=sum(r["hit"] for r in items) if label=="rhs" else None,
            reported_usd=str(total), **agg))
    return result


def sensitivity(pairs):
    """Drop a whole visible context at a time. ToM2 S and SD share one context."""
    done = [r for r in pairs if r["complete"]]
    keys = sorted({(r["game"], r["case"], r["decision"]) for r in done})
    result = []
    for key in [None, *keys]:
        keep = [r for r in done if (r["game"], r["case"], r["decision"])!=key]
        if not keep:
            continue
        result.append(dict(omitted="_".join(map(str,key)) if key else "none", pairs=len(keep),
            delta_inspections=sum(r["delta_inspections"] for r in keep),
            delta_requests=sum(r["delta_requests"] for r in keep),
            delta_tokens=sum(r["delta_tokens"] for r in keep),
            delta_reported_usd=str(sum(Decimal(r["delta_reported_usd"]) for r in keep))))
    return result
