"""Keep the P47 full games, P48 single decisions and P49 budget trial separate."""
from collections import defaultdict
from math import fsum, isclose

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p46.audit import count
from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p48 import run as one
from .run import HERE, prior, check, read, jobs, p, A, V


def directories(study):
    if study=="p47":
        return [(t.arm_alias,prior.folder(row,t)) for row in prior.frozen() for t in prior.native.planned(row)]
    if study=="p48":
        return [(arm,one.folder(i)) for i,arm in enumerate(one.ORDER,1)]
    check(study=="p49","unknown study")
    return [(task.arm_alias,root) for _,task,root in jobs()]


def inspect(studies):
    seen, records=set(),[]
    for study in studies:
        report=HERE.parent/study
        results=rows(report/("decisions.csv" if study=="p48" else "episodes.csv"))
        for (arm,root),res in zip(directories(study),results,strict=True):
            check(arm==res["arm"],"wrong order")
            status=read(root/"progress.json")
            reqs=list(p.read_jsonl(root/"requests.jsonl"))
            totals=count(reqs)
            for q in reqs:
                key=q.get("request_id")
                check(not key or key not in seen,"repeated request")
                if key:
                    seen.add(key)
                check(q.get("cost_origin") in ("provider_reported","unknown"),"not a direct provider price")
            check(all(int(res[k])==totals[k] for k in ("requests","tokens","unknown_usage","failed")),
                  "inconsistent published totals")
            provider=fsum(q["cost_usd"] for q in reqs if q.get("cost_origin")=="provider_reported")
            missing=sum(q.get("cost_origin")!="provider_reported" for q in reqs)
            check(isclose(provider,status["usage"]["provider_reported_usd"],abs_tol=1e-10)
                  and missing==status["usage"]["unpriced_requests"],"price drift")
            records.append(dict(study=study,folder=root.name,sample=res["sample"],item=res.get("item","ct_b28"),
                                arm=arm,complete=int(res["status"]=="complete"),score=res["score"],
                                **totals,reported_usd=f"{provider:.9f}",unknown_price=missing))
    return records


def summarize(records):
    by_group=defaultdict(list)
    for r in records:
        by_group[r["study"],r["item"],r["arm"]].append(r)
    result=[]
    for (study,item,arm),group in sorted(by_group.items()):
        combined={k:sum(x[k] for x in group) for k in
                  ("complete","requests","failed","unknown_usage","input_tokens","cached_input_tokens",
                   "uncached_input_tokens","output_tokens","reasoning_tokens","tokens","unknown_price")}
        result.append(dict(study=study,item=item,arm=arm,attempted=len(group),**combined,
                           reported_usd=f'{fsum(float(x["reported_usd"]) for x in group):.8f}'))
    return result


if __name__=="__main__":
    data=inspect(("p47","p48","p49"))
    grouped=summarize(data)
    csv_report(HERE/"cost_per_run.csv",data)
    csv_report(HERE/"cost_by_condition.csv",grouped)
    for r in grouped:
        print(*(r[k] for k in ("study","item","arm","complete","tokens","reported_usd","unknown_price")))
