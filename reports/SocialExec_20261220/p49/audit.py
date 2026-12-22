"""Rebuild the P49 terminal scores and verify each billed request admission."""
from math import isclose

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p41.verify import sources
from reports.SocialExec_20261220.p47 import audit as primary
from reports.SocialExec_20261220.p47.select import rows
from socialrsi.runtime.accounting import _accumulate, _empty
from .run import LIMITS, HERE, jobs, p, prior, check, read, sha256_file, stop


def price_log(requests, *, folder=None, dispatch=None):
    usage=_empty()
    flagged=0
    for i,q in enumerate(requests,1):
        before=usage["input_tokens"]+usage["output_tokens"]
        price=usage["provider_reported_usd"]
        check(stop(usage) is None and before<LIMITS["max_tokens"],
              "a request was dispatched past the guard")
        past=int(before>=prior.LIMITS["max_tokens"])
        flagged+=past
        _accumulate(usage,q)
        if dispatch is not None:
            dispatch.append(dict(folder=folder,request=i,decision=q["turn_idx"],tokens_before=before,
                                 usd_before=str(price),blocked_under_80k=past,**primary.count([q]),
                                 reported_usd=str(q["cost_usd"]) if q.get("cost_origin")=="provider_reported" else None,
                                 tokens_after=usage["input_tokens"]+usage["output_tokens"],
                                 usd_after=str(usage["provider_reported_usd"])))
    return usage,flagged


def verify(row,task,root,seen,*,snapshot=False,dispatch=None):
    src=prior.folder(row,task)
    status=read(root/"progress.json")
    check(status["state"] in ("completed","paused","incomplete") and not status["active"],"not final")
    m=read(root/"frozen_manifest.json")
    original=read(src/"frozen_manifest.json")
    check(m==read(root/"preview_manifest.json") and m["extra"]["study"]=="p49_price" and
          m["extra"]["original_manifest_sha256"]==sha256_file(src/"frozen_manifest.json"), "wrong preflight")
    check(all(m[k]==v for k,v in original.items() if k not in ("hashes","extra"))
          and all(m["hashes"][k]==v for k,v in original["hashes"].items())
          and m["extra"]==dict(original["extra"],per_episode_limits=LIMITS,
                               original_manifest_sha256=sha256_file(src/"frozen_manifest.json"),
                               checkpoint_on_budget=False,study="p49_price")
          and m["tasks"]==[task.manifest_entry()] and not m["transport_streaming"], "protocol change")
    check(m["extra"]["per_episode_limits"]==LIMITS and status["token_budget"]==LIMITS["max_tokens"]
          and float(status["balance"]["limit"])==float(LIMITS["max_balance_drop"]), "wrong limits")
    opening=read(root/"opening.json")
    check(opening==read(src/"opening.json") and
          m["extra"]["opening_hashes"]=={task.record_key:p._digest(opening)}, "changed input")
    reqs=list(p.read_jsonl(root/"requests.jsonl"))
    for q in reqs:
        check(q["record_key"]==task.record_key and q["model"]==m["model"],"request identity")
        if q.get("request_id"):
            check(q["request_id"] not in seen,"duplicate request")
            seen.add(q["request_id"])
        else:
            check(not q["ok"],"missing request id")
    usage,flagged=price_log(reqs,folder=root.name,dispatch=dispatch)
    check(all(status["usage"][k]==usage[k] for k in (*primary.USAGE,"uncached_input_tokens","unknown_usage",
              "failed_requests","requests","unpriced_requests")) and
          isclose(status["usage"]["provider_reported_usd"],usage["provider_reported_usd"],abs_tol=1e-10), "usage drift")
    if status["stop_reason"] in ("missing_price_or_usage","provider_price_reached","request_limit_reached"):
        check(status["stop_reason"]==stop(usage), "inconsistent stop")
    episodes=list(p.read_jsonl(root/"episodes.jsonl"))
    check(len(episodes)<=1 and all(r["record_key"]==task.record_key for r in episodes),"episode identity")
    if episodes and "error" not in episodes[0]:
        check(status["completed"]==1,"incomplete record")
        details=primary.replay(task,root,episodes[0],m,reqs,opening)
        trace=read(root/episodes[0]["trace"])
        events=trace["events"]
    else:
        check(status["completed"]==0,"missing completion")
        events=[]
        errors=[e["error_type"] for e in p.read_jsonl(root/"attempt_errors.jsonl")]
        details=dict(status="error" if episodes else "partial" if reqs else "unstarted", score=None,
                     termination=errors[-1] if errors else status["stop_reason"] or status["state"],deal=None,
                     actions=None,decisions=None,tools=None,auto=None,comparison_tables=None,matched=None,
                     repairs=None,elapsed_s=None,trace_sha256=None)
    summary=primary.count(reqs)
    entry=dict(slot=int(row["sample"]),item=task.item_id,group=row["group"],sample=int(row["sample"]),
               seat=task.evaluated_seat,other=task.other_roles,arm=task.arm_alias,first_arm=row["first_arm"],
               **summary,**details,reported_usd=f'{usage["provider_reported_usd"]:.9f}',
               unknown_price=usage["unpriced_requests"],started_beyond_80k=flagged)
    ledger=dict(folder=root.name,start=status["started_at"],elapsed_s=status["elapsed_s"],state=status["state"],
                stop=status["stop_reason"],source_count=sources(root,m,snapshot=snapshot),
                manifest_sha256=sha256_file(root/"frozen_manifest.json"),requests_sha256=sha256_file(root/"requests.jsonl"),
                episodes_sha256=sha256_file(root/"episodes.jsonl") if episodes else None)
    return entry,ledger,events


def collect(snapshot=False):
    schedule=[dict(row,slot=row["sample"]) for row in prior.frozen() if row["item"]=="ct_b28"]
    limits={r["item"]:r for r in rows(primary.HERE/"limits.csv")}
    branches={(r["item"],r["offer"]):r for r in rows(primary.HERE/"branches.csv")}
    records,logs,ids,dispatch=[],[],set(),[]
    for row,task,root in jobs():
        entry,ledger,events=verify(row,task,root,ids,snapshot=snapshot,dispatch=dispatch)
        primary.enrich(entry,events,limits,branches)
        records.append(entry)
        logs.append(ledger)
    check(all(x["start"]<y["start"] for x,y in zip(logs,logs[1:])), "serial order")
    pairs=primary.compare(records,schedule)
    return dict(episodes=records,ledgers=logs,pairs=pairs,dispatch=dispatch)


if __name__=="__main__":
    tables=collect(snapshot=True)
    for name,data in tables.items():
        csv_report(HERE/(name+".csv"),data)
    for r in tables["episodes"]:
        print(r["slot"],r["arm"],r["status"],r["score"],r["tokens"],r["reported_usd"],r["started_beyond_80k"])
