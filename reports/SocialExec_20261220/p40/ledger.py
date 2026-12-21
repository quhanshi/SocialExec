"""Audit P39 and P40 bills once, and split real decision costs by first request versus follow-ups."""
from collections import Counter

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p36.check_series import ARCHIVES, reconcile, verify_files
from reports.SocialExec_20261220.p39.analyze import stats
from .analyze import ROSTER
from .run import ALIAS, HERE, SEEDS, check, p, read, prior, run_dir, sha256_file


def requests(root,arm,cases):
    episodes={r["record_key"]:r for r in p.read_jsonl(root/"episodes.jsonl")
              if r["case"] in cases and r["arm_alias"]==arm}
    check({r["case"] for r in episodes.values()}==set(cases),"missing case")
    counts=Counter()
    for q in p.read_jsonl(root/"requests.jsonl"):
        key=q["record_key"]
        if key not in episodes:
            continue
        check(q["ok"],"failed request")
        n=q["turn_idx"]
        counts[key,n]+=1
        u=q["usage"]
        check(u["cached_input_tokens"] is not None,"unknown cache")
        yield dict(arm=arm,case=episodes[key]["case"],turn=n,index=counts[key,n],
                   input_tokens=u["input_tokens"],cached=u["cached_input_tokens"],
                   uncached=u["input_tokens"]-u["cached_input_tokens"],output_tokens=u["output_tokens"],
                   reasoning_tokens=u["reasoning_tokens"],tokens=u["input_tokens"]+u["output_tokens"])
    check(len(counts)==len(cases)*4,"turn coverage")


def reconcile_new():
    previous=reconcile()
    ids={q["request_id"] for root in ARCHIVES.values() for q in p.read_jsonl(root/"requests.jsonl")}
    check(len(ids)==sum(x["model_requests"] for x in previous),"archived requests")
    batches=[]
    for label,seeds,folder,dest,arm in (("P39",prior.SEEDS,prior.run_dir,prior.HERE,prior.ALIAS),
                                        ("P40",SEEDS,run_dir,HERE,ALIAS)):
        for seed in seeds:
            root=folder(seed)
            hashes=verify_files(root)
            ledger=read(root/"progress.json")
            u=ledger["usage"]
            calls=list(p.read_jsonl(root/"requests.jsonl"))
            check(ledger["state"]=="completed" and not ledger["retries"] and
                  len(calls)==u["requests"] and all(q["ok"] for q in calls),"unresolved requests")
            for q in calls:
                check(q["request_id"] not in ids,"duplicate request")
                ids.add(q["request_id"])
            for metric in ("input_tokens","output_tokens","reasoning_tokens","cached_input_tokens"):
                check(u[metric]==sum(q["usage"][metric] for q in calls),"ledger "+metric)
            s=read(dest/seed/"summary.json")
            total=s["totals"][arm]
            check(total["model_calls"]==len(calls) and total["tokens"]==u["input_tokens"]+u["output_tokens"],
                  "summary")
            batches.append(dict(batch=f"{label}_{seed}",hashes=hashes,
                                manifest_sha256=sha256_file(root/"frozen_manifest.json"),
                                model_requests=len(calls),tokens=total["tokens"],unpriced=u["unpriced_requests"],
                                elapsed_s=round(s["seconds"],3)))
    return batches


def costs():
    blocks=[]
    for seed in SEEDS:
        roots=(stats.ARCHIVE,stats.ARCHIVE,prior.prior.run_dir(seed),prior.run_dir(seed),run_dir(seed))
        for root,arm in zip(roots,ROSTER,strict=True):
            blocks.extend(requests(root,arm,prior.pilot.labels(seed)))
    totals=read(HERE/"summary.json")["totals"]["all"]
    table=[]
    for arm in ROSTER:
        rows=[x for x in blocks if x["arm"]==arm]
        check(len(rows)==totals[arm]["model_calls"] and sum(x["index"]==1 for x in rows)==16,"model calls")
        fields=("input_tokens","cached","uncached","output_tokens","reasoning_tokens","tokens")
        for k in fields:
            check(sum(r[k] for r in rows)==totals[arm][k],"totals "+k)
        for name,first in (("first",True),("followup",False)):
            selected=[x for x in rows if (x["index"]==1)==first]
            table.append(dict(arm=arm,request=name,n=len(selected),
                              **{k:sum(x[k] for x in selected) for k in fields}))
    return table


def main():
    series=reconcile_new()
    csv_report(HERE/"series.csv",series)
    csv_report(HERE/"requests.csv",costs())
    print("P39–40 only", {k:sum(r[k] for r in series) for k in ("hashes","model_requests","tokens","unpriced")})


if __name__=="__main__":
    main()
