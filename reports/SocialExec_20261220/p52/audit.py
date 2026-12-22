"""Recompute the paired suffix intervention, admission log and native results without model calls."""
from math import fsum
from statistics import mean

from reports.SocialExec_20261220.p41.verify import sources
from reports.SocialExec_20261220.p46.audit import USAGE, count
from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p48.audit import compact
from reports.SocialExec_20261220.p50.audit import inspect_decision, save
from socialrsi.runtime.accounting import _empty, _accumulate
from .run import (ORDER,LIMITS,HERE,STUDY,RECHECK,RECHECK_LIMITS,LABEL,base,old,p,prior,restore,tasks_for,check,read,
                  stop,previews,sha256_file)


def verify_inputs(prefix,tasks,m,*,folder,limits):
    check(m==read(folder/"preview_manifest.json") and m["tasks"]==[t.manifest_entry() for t in tasks] and
          m["extra"]["order"]==list(ORDER[:len(tasks)]) and m["extra"]["limits"]==limits and
          m["extra"]["cases"]=={LABEL:prefix.metadata()} and m["effort"]==base.EFFORT and
          not m["transport_streaming"] and m["shell_workspaces"][tasks[0].arm]["revision"]==10 and
          all(m["budget"][k]==v for k,v in prior.fixed.STEPS.items()),"wrong protocol")
    views=previews(prefix)
    inputs=read(folder/"inputs.json")
    prior.check_input(inputs["near"],old.NEW,prefix)
    check(m["extra"]["inputs"]=={k:p._digest(v) for k,v in inputs.items()} and
          inputs["expanded"]==dict(inputs["near"],user=inputs["near"]["user"]+
                                  views["expanded"]["text"][len(views["near"]["text"]):]),"suffix drift")
    return inputs,views


def journal(requests,tasks,*,limits=LIMITS,modes=ORDER):
    keys=[t.record_key for t in tasks]
    reqs={k:[] for k in keys}
    usage,seen,dispatch=_empty(),set(),[]
    start=None
    order=[]
    for q in requests:
        key=q["record_key"]
        check(key in keys and q["model"]==base.MODEL and q["turn_idx"]==2 and q["round_no"]==4,"wrong request")
        slot=keys.index(key)+1
        attempt=q["attempt"]
        identity=(slot,attempt)
        if not order or order[-1]!=identity:
            check(identity not in order,"interleaved attempt")
            order.append(identity)
            start=usage.copy()
        rid=q.get("request_id")
        check((not rid and not q["ok"]) or (rid and rid not in seen),"request reuse")
        if rid:
            seen.add(rid)
        check(not stop(usage,start,limits=limits),"scheduled after threshold")
        before=usage["input_tokens"]+usage["output_tokens"]
        spent=usage["provider_reported_usd"]
        reqs[key].append(q)
        dispatch.append(dict(slot=slot,mode=modes[slot-1],attempt=attempt,request=len(reqs[key]),batch_before=before,
                             over_slot_requests=int(len(reqs[key])>limits["per_decision"]["max_requests"]),
                             local_before=before-start["input_tokens"]-start["output_tokens"],
                             batch_usd_before=str(spent),local_usd_before=str(spent-start["provider_reported_usd"]),
                             reported_usd=str(q["cost_usd"]) if q["cost_origin"]=="provider_reported" else None,
                             **count([q])))
        _accumulate(usage,q)
    return reqs,dispatch,usage


def pairing(records):
    output=[]
    for pair in sorted({r['pair'] for r in records}):
        group={r["mode"]:r for r in records if r["pair"]==pair}
        near,extra=group["near"],group["expanded"]
        ok=near["status"]==extra["status"]=="complete"
        output.append(dict(pair=pair,complete=int(ok),near=near["score"],expanded=extra["score"],
                           delta=extra["score"]-near["score"] if ok else None,
                           near_tokens=near["tokens"],expanded_tokens=extra["tokens"]))
    return output


def main(*,technical=False):
    folder,limits,output_dir=(RECHECK,RECHECK_LIMITS,HERE/"technical") if technical else (STUDY,LIMITS,HERE)
    prefix,original=restore()
    tasks=tasks_for(prefix)
    if technical:
        tasks=tasks[:2]
    m=read(folder/"frozen_manifest.json")
    status=read(folder/"progress.json")
    check(status["state"] in ("paused","completed","incomplete") and not status["active"] and
          status["token_budget"]==limits["max_tokens"] and status["balance"]["limit"]==limits["max_balance_drop"]
          and m["shell_workspaces"]==original["shell_workspaces"] and
          m["docker_image_id"]==original["docker_image_id"],"unfinished run or settings drift")
    inputs,views=verify_inputs(prefix,tasks,m,folder=folder,limits=limits)
    reqs,dispatch,usage=journal(p.read_jsonl(folder/"requests.jsonl"),tasks,limits=limits)
    errors=list(p.read_jsonl(folder/"attempt_errors.jsonl"))
    if technical:
        check(all(r["attempt"]==1 and not r["over_slot_requests"] for r in dispatch),"unplanned retry")
        check(inputs==read(STUDY/"inputs.json"),"changed opening after repair")
    else:
        check([(r["slot"],r["attempt"]) for r in dispatch]==[(1,1)]*3+[(2,1)]*4+[(3,1)]*4+[(4,1)]*3+[(2,2)]*3
              and [e["record_key"] for e in errors]==[tasks[i].record_key for i in (1,2)]
              and all(e["attempt"]==1 and e["error"]=="missing original preview" for e in errors),
              "original failure evidence changed")
    check(all(status["usage"][k]==usage[k] for k in (*USAGE,"requests","failed_requests","unknown_usage",
          "unpriced_requests","uncached_input_tokens","provider_reported_usd")),"usage mismatch")
    episodes=list(p.read_jsonl(folder/"episodes.jsonl"))
    results={r["record_key"]:r for r in episodes}
    check(len(episodes)==len(results) and results.keys()<=reqs.keys(),"replaced or foreign episode")
    ledger=dict(state=status["state"],stop=status["stop_reason"],hashes=sources(folder,m,snapshot=True),
                attempt_errors=len(errors),errors_sha256=sha256_file(folder/"attempt_errors.jsonl") if errors else None,
                drawdown=status["balance"]["drawdown"],manifest_sha256=sha256_file(folder/"frozen_manifest.json"),
                requests_sha256=sha256_file(folder/"requests.jsonl"),
                episodes_sha256=sha256_file(folder/"episodes.jsonl") if episodes else None)
    truth={r["offer"]:int(r["score"]) for r in rows(old.HERE/"b32_options.csv") if r["decision"]=="2"}
    check(len(truth)==72,"missing terminal outcomes")
    best={h for h,v in truth.items() if v==max(truth.values())}
    extra={compact(r[0]) for r in views["expanded"]["shown"]}-{compact(r[0]) for r in views["near"]["shown"]}
    records,receipts,activity=[],[],[]
    for i,t in enumerate(tasks,1):
        mode=ORDER[i-1]
        q=[r for r in reqs[t.record_key] if r["attempt"]==1]
        failed=any(r["record_key"]==t.record_key and r["attempt"]==1 for r in errors)
        ep=results.get(t.record_key)
        charge=fsum(r["cost_usd"] for r in q if r.get("cost_origin")=="provider_reported")
        output=dict(slot=i,pair=1+(i-1)//2,mode=mode,rows=len(views[mode]["shown"]),
                    status="error" if failed else "unstarted" if not q else "partial",score=None,offer=None,
                    chosen_extra=None,chosen_best=None,extra_in_table=None,best_in_table=None,
                    tools=None,valid_tables=None,matched=None,chose_table_top=None,**count(q),
                    reported_usd=f"{charge:.9f}")
        if ep and not ep.get("error") and not failed:
            inspect_decision(folder,t.manifest_entry(),prefix,m,q,ep,output,receipts)
            # The original receipt covers the unmodified workspace. The experiment
            # wrapper can append rows to the message, recorded separately in "rows".
            output["workspace_rows"]=output.pop("private_preview_rows")
            tr=read(folder/ep["trace"])
            tools=tr["turns"][0]["audit"]["bash_audit"]
            considered=set()
            for e in tools:
                table=e.get("comparison") if e["result_delivered"] else None
                if table:
                    considered.update(compact(r["action"]["offer"]) for r in table["rows"] if
                                      r["action"]["action"]=="propose")
                activity.append(dict(slot=i,call=e["call"],table=int(bool(table)),exit_code=e["exit_code"],
                                     error=e.get("comparison_error"),offer_code_mentions=int("w.offers" in e["command"]),
                                     clipped=int(bool(e.get("preview_clipped"))),elapsed_s=e["elapsed_s"]))
            output.update(extra_in_table=int(bool(considered&extra)) if output["valid_tables"] else None,
                          best_in_table=int(bool(considered&best)) if output["valid_tables"] else None)
            if output["status"]=="complete":
                check(truth[output["offer"]]==output["score"],"different native branch")
                output.update(chosen_extra=int(output["offer"] in extra),chosen_best=int(output["offer"] in best))
        records.append(output)
    # The shared CSV writer defaults absent fields to zero. Unobserved results
    # (including deals and tools in failed attempts) must remain blank here.
    columns=dict.fromkeys(k for r in records for k in r)
    records=[{**columns,**r} for r in records]
    totals=[]
    for mode in ("near","expanded"):
        group=[r for r in records if r["mode"]==mode]
        ok=[r for r in group if r["status"]=="complete"]
        sums={k:sum(r[k] for r in group) for k in ("requests","failed","unknown_usage","tokens","input_tokens",
              "cached_input_tokens","uncached_input_tokens","output_tokens","reasoning_tokens")}
        totals.append(dict(mode=mode,terminal=len(ok),mean=mean(r["score"] for r in ok) if ok else None,
                           selected_best=sum(r["chosen_best"] for r in ok),selected_extra=sum(r["chosen_extra"] for r in ok),
                           confirmed_tools=sum(r["tools"] or 0 for r in group),**sums,
                           reported_usd=f'{fsum(float(r["reported_usd"]) for r in group):.9f}'))
    tables=dict(decisions=records,pairs=pairing(records),dispatch=dispatch,ledger=[ledger],summary=totals)
    if not technical:
        t=tasks[1]
        retry=[r for r in reqs[t.record_key] if r["attempt"]==2]
        other=dict(slot=2,attempt=2,**count(retry),reported_usd=f'{fsum(r["cost_usd"] for r in retry):.9f}')
        inspect_decision(folder,t.manifest_entry(),prefix,m,retry,results[t.record_key],other,[])
        other["workspace_rows"]=other.pop("private_preview_rows")
        other["rows"]=len(views["expanded"]["shown"])
        tables["excluded_retry"]=[other]
    if activity:
        tables["activity"]=activity
    output_dir.mkdir(exist_ok=True)
    save(output_dir,tables,inputs,receipts)
    print([(r["mode"],r["status"],r["score"],r["offer"],r["tools"]) for r in records])
    print(len(dispatch),"requests",sum(r["tokens"] for r in dispatch),"tokens",round(usage["provider_reported_usd"],9),"USD")


if __name__=="__main__":
    main()
    if (RECHECK/"frozen_manifest.json").exists():
        main(technical=True)
