"""One strict comparison per task and panel. No resampling or cross-policy splicing."""
from collections import Counter
from math import fsum, isfinite
from statistics import mean, median

from reports.SocialExec_20261220.p62.analyze import KEY, cluster

from .run import BASE, SIZES, arm_for, check
from .verify import verified


def pair(games, batch):
    keyed = {}
    for g in games:
        check(g["batch"] == batch and g["arm"] in ("A","SD") and isfinite(g["score"]), "Invalid game")
        cell = keyed.setdefault(g["pair"], {})
        check(g["arm"] not in cell, "Duplicate game")
        cell[g["arm"]] = g
    check(len(keyed)==SIZES[batch], "Missing paired condition")
    rows = []
    for _, cell in sorted(keyed.items()):
        check(set(cell)=={"A","SD"}, "Missing arm")
        a,b = cell["A"],cell["SD"]
        check(all(a[k]==b[k] for k in KEY), "Different opening or treatment conditions")
        x,y = a["rhs_expected"],b["rhs_expected"]
        check(all((v is not None)==(a["game"]=="rhs") for v in (x,y)), "Bad expectation")
        rows.append(dict(**{k:a[k] for k in KEY}, text=a["score"], candidate=b["score"],
                         delta=b["score"]-a["score"], text_expected=x, candidate_expected=y,
                         expected_delta=y-x if y is not None else None, text_end=a["termination"],
                         candidate_end=b["termination"]))
    return rows


def summarize(rows):
    check(rows and len({r["batch"] for r in rows})==1, "Cannot mix panels or tasks")
    deltas = [r["delta"] for r in rows]
    check(all(isfinite(x) and x==r["candidate"]-r["text"] for x,r in zip(deltas,rows)), "Score mismatch")
    excluded = []
    for group in sorted({cluster(r) for r in rows}):
        inside = [r for r in rows if cluster(r) != group]
        if inside:
            excluded.append(dict(batch=rows[0]["batch"], omitted=group, remaining=len(inside),
                                 delta=mean(r["delta"] for r in inside)))
    summary = dict(batch=rows[0]["batch"], pairs=len(rows), text=mean(r["text"] for r in rows),
                   candidate=mean(r["candidate"] for r in rows), delta=mean(deltas),
                   total_delta=fsum(deltas), lead=fsum(deltas)>0, median=median(deltas),
                   wins=sum(x>0 for x in deltas), ties=deltas.count(0), losses=sum(x<0 for x in deltas),
                   omit_min=min((r["delta"] for r in excluded),default=None),
                   omit_max=max((r["delta"] for r in excluded),default=None))
    for k in ("text_expected","candidate_expected","expected_delta"):
        summary[k] = mean(r[k] for r in rows) if rows[0]["game"]=="rhs" else None
    return summary, excluded


def compare(name, batch):
    check(arm_for(name) == "SD", "Expected candidate")
    a,b = [verified(who,batch) for who in (BASE,name)]
    rows = pair([r["game"] for d in (a,b) for r in d["records"]], batch)
    group, excluded = summarize(rows)
    group.update(policy=b["inputs"]["policy_sha256"], version=name)
    return group, rows, excluded


def passed(groups):
    return (Counter(r["batch"] for r in groups) == Counter(SIZES.keys())
            and len({(r["version"],r["policy"]) for r in groups})==1
            and all(r["pairs"]==SIZES[r["batch"]] and r["total_delta"]>0 and r["lead"] for r in groups))
