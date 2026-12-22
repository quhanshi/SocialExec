"""Replay P53 from the frozen CT inputs and the local request journal. No inference or guest calls."""
from decimal import Decimal
import re

from reports.SocialExec_20261220.p41.verify import sources
from reports.SocialExec_20261220.p46.audit import USAGE, count
from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p48.audit import compact
from reports.SocialExec_20261220.p50.audit import inspect_decision, save
from reports.SocialExec_20261220.p52.audit import journal
from reports.SocialExec_20261220.p52.assumptions import rank, switchpoint
from socialrsi.workspace import unified
from .run import (HERE, STUDY, ORDER, FIRST, LIMITS, p, fixed, base, tasks_for, matched_inputs,
                  read, check, sha256_file)
from . import continuation, stats


def verify_inputs(prefix, tasks, m, *, folder=STUDY):
    extra=folder==continuation.FOLDER
    modes,limits=(continuation.ORDER,continuation.LIMITS) if extra else (ORDER,LIMITS)
    original = read(fixed.RECHECK/"frozen_manifest.json")
    inputs = matched_inputs(prefix)
    check(m == read(folder/"preview_manifest.json") and read(folder/"inputs.json")==inputs, "preflight drift")
    check(m["tasks"] == [t.manifest_entry() for t in tasks] and
          m["keys"] == [t.record_key for t in tasks] and not set(m["keys"]).intersection(original["keys"]),
          "unexpected or reused task")
    check(m["experiment_id"]=="workspace/ct_expand_p53"+("_continuation" if extra else "") and
          m["model"]==base.MODEL and m["effort"]==base.EFFORT and not m["transport_streaming"] and
          all(m[k]==original[k] for k in ("budget","upstream","docker_image_id","run_mode","protocol_version","split")),
          "changed environment")
    x=m["extra"]
    check(x["inputs"]=={k:p._digest(v) for k,v in inputs.items()} and x["order"]==list(modes) and
          x["first_repeat"]==tasks[0].repeat and x["limits"]==limits and x["cases"]=={fixed.LABEL:prefix.metadata()} and
          x["reference_sha256"]==sha256_file(fixed.RECHECK/"frozen_manifest.json"),"changed study")
    if extra:
        check(x["first_batch"]==continuation.FROZEN,"wrong parent batch")
    arm=tasks[0].arm
    check(m["shell_workspaces"]=={arm:dict(original["shell_workspaces"][arm],revision=11,ct_call_guide=True)},
          "wrong workspace revision")
    return inputs


def printed_row(e, target):
    """Find an exact catalogue row, ignoring spacing. Do not infer visibility of other representations."""
    if target not in "".join(e["stdout"].split()):
        return 0,0
    # Replay only ordinary r11 stdout. A valid comparison uses a different message.
    check(e["result_delivered"] and not any(e.get(k) for k in (
        "comparison","comparison_error","scheduled_check","forecast","trial_event","rolled_back",
        "deleted","warning","truncated","timed_out","stderr","exit_code"))
        and set(e["changed"])<={unified.AUTO}, "unexpected receipt containing target")
    notice="auto.py paused. Test with python auto.py." if unified.AUTO in e["changed"] else ""
    clone=e.copy()
    message=unified.receipt(clone,notice,compact=not e.get("final_tool_preview"))
    check(clone["preview_clipped"]==e["preview_clipped"], "different preview")
    return 1,int(target in "".join(message.split()))


def tool_event(e, target):
    """Record observable events only. A name in a command does not imply its data affected an action."""
    command=e["command"]
    error=e.get("comparison_error","")
    hint=("printing" if error.startswith("For printing use python -") else
          "function" if error.startswith("w.branches(actions, outcomes) needs a function") else None)
    stderr=e["stderr"].strip().splitlines()
    match=re.match(r"^([A-Za-z]+Error):",stderr[-1]) if stderr else None
    printed, retained=printed_row(e,target)
    return dict(exit_code=e["exit_code"],comparison_error=error,revision11_hint=hint,
                delivered=int(e["result_delivered"]),clipped=int(bool(e.get("preview_clipped"))),
                best_row_in_stdout=printed,best_row_retained=retained,
                elapsed_s=e["elapsed_s"],exception=match[1] if match else None,
                source_read=int("getsource(" in command or "/lib/w/" in command),
                mentions_offers=int("w.offers" in command),
                branch_call_in_command=int("w.branches(" in command),
                wrong_entrypoint=int("Submit via python -m w compare or run python compare.py" in e["stderr"]))


def table_report(trace, slot, mode, view, truth, best, extra, target, activity, estimates, thresholds):
    seen=set()
    entries=trace["turns"][0]["audit"]["bash_audit"]
    for e in entries:
        table=e.get("comparison") if e["result_delivered"] else None
        tag=dict(slot=slot,mode=mode,call=e["call"])
        activity.append(dict(**tag,valid_table=int(bool(table)),**tool_event(e,target)))
        if not table:
            continue
        values=rank(table,view,truth)
        threshold=switchpoint(table)
        if threshold["threshold"] is not None:
            threshold["threshold"]=f'{threshold["threshold"]:.9f}'
        leading=values[threshold["top_index"]-1]
        thresholds.append(dict(**tag,leading=leading["offer"],**threshold,
                         best_if_counter_then_exit=max(v["exit_on_counter"] for v in values),
                         leader_if_counter_then_exit=leading["exit_on_counter"],
                         leader_still_top=int(leading["exit_on_counter"]==max(v["exit_on_counter"] for v in values))))
        for j,v in enumerate(values):
            seen.add(v["offer"])
            estimates.append(dict(**tag,**v,committed=int(e.get("comparison_committed")==j),
                                  in_added_set=int(v["offer"] in extra),best=int(v["offer"] in best)))
    events=[ev for ev in activity if ev["slot"]==slot]
    return dict(printed_best=int(any(ev["best_row_in_stdout"] for ev in events)),
                retained_best=int(any(ev["best_row_retained"] for ev in events)),
                table_has_added=int(bool(seen&extra)) if seen else None,
                table_has_best=int(bool(seen&best)) if seen else None,
                best_listed=max((int(r["score"]) for r in truth if r["offer"] in seen),default=None))


def ledger(tasks, m, folder, modes, limits):
    status=read(folder/"progress.json")
    check(status["state"] in ("paused","completed","incomplete") and not status["active"] and
          status["token_budget"]==limits["max_tokens"] and status["balance"]["limit"]==limits["max_balance_drop"],
          "batch active or wrong limits")
    reqs,dispatch,usage=journal(p.read_jsonl(folder/"requests.jsonl"),tasks,limits=limits,modes=modes)
    check(all(e["attempt"]==1 and not e["over_slot_requests"] for e in dispatch) and
          all(a["slot"]<=b["slot"] for a,b in zip(dispatch,dispatch[1:])), "whole-task retry or order drift")
    check(all(status["usage"][k]==usage[k] for k in (*USAGE,"requests","failed_requests","unknown_usage",
          "unpriced_requests","uncached_input_tokens","provider_reported_usd")), "billing drift")
    errors=list(p.read_jsonl(folder/"attempt_errors.jsonl"))
    failed={e["record_key"] for e in errors}
    episodes=list(p.read_jsonl(folder/"episodes.jsonl"))
    results={r["record_key"]:r for r in episodes}
    check(len(episodes)==len(results)==status["completed"] and results.keys()<=reqs.keys() and
          not failed.intersection(results),"multiple results or foreign episode")
    info=dict(batch=folder.name,requests=usage["requests"],tokens=usage["input_tokens"]+usage["output_tokens"],
              reported_usd=f'{usage["provider_reported_usd"]:.9f}',unknown_usage=usage["unknown_usage"],
              unknown_price=usage["unpriced_requests"],state=status["state"],stop=status["stop_reason"],revision=11,completed=len(results),
              attempts_failed=len(errors),hashes=sources(folder,m,snapshot=True),drawdown=status["balance"]["drawdown"],
              manifest_sha256=sha256_file(folder/"frozen_manifest.json"),
              requests_sha256=sha256_file(folder/"requests.jsonl"),episodes_sha256=sha256_file(folder/"episodes.jsonl") if results else None,
              errors_sha256=sha256_file(folder/"attempt_errors.jsonl") if errors else None)
    return reqs,dispatch,results,failed,info


def main():
    prefix,_=fixed.restore()
    inputs=matched_inputs(prefix)
    batches=[(STUDY,tasks_for(prefix),ORDER,LIMITS),
             (continuation.FOLDER,continuation.tasks_for(prefix),continuation.ORDER,continuation.LIMITS)]
    combined,dispatch,ledgers=[],[],[]
    request_ids=set()
    for folder,tasks,modes,limits in batches:
        m=read(folder/"frozen_manifest.json")
        check(verify_inputs(prefix,tasks,m,folder=folder)==inputs,"different opening inputs")
        reqs,events,results,failed,info=ledger(tasks,m,folder,modes,limits)
        for q in p.read_jsonl(folder/"requests.jsonl"):
            if q.get("request_id"):
                check(q["request_id"] not in request_ids,"duplicate request between batches")
                request_ids.add(q["request_id"])
        ledgers.append(info)
        for event in events:
            dispatch.append(dict(event,batch=folder.name,slot=event["slot"]+tasks[0].repeat-FIRST))
        for task,mode in zip(tasks,modes,strict=True):
            key=task.record_key
            if folder==STUDY and task.repeat>=FIRST+6:
                check(not reqs[key] and key not in results and key not in failed,"unexpected overlap")
                continue
            combined.append((task.repeat-FIRST+1,task,mode,folder,m,reqs[key],key in failed,results.get(key)))
    check(len(dispatch)<=LIMITS["max_requests"] and [r[0] for r in combined]==list(range(1,13)),
          "unexpected continuation slots or request count")
    views=fixed.previews(prefix)
    view=p._trial_projection(p.SEATS["ct"](),prefix.visible,"P1",2)["parameters"]
    truth=[r for r in rows(fixed.old.HERE/"b32_options.csv") if r["decision"]=="2"]
    check(len(truth)==72 and all(r["incoming"]==compact(view["incoming_offer_for_me"]) and
          r["terminal"]=="1" and r["score"] for r in truth),"wrong scoring table")
    scores={r["offer"]:int(r["score"]) for r in truth}
    best={h for h,v in scores.items() if v==max(scores.values())}
    extra={compact(r[0]) for r in views["expanded"]["shown"]}-{compact(r[0]) for r in views["near"]["shown"]}
    check(len(scores)==72 and len(best)==1 and len(extra)==3 and best<=extra, "changed candidate conditions")
    target,=(compact(r) for r in views["expanded"]["shown"] if compact(r[0]) in best)
    records,receipts,activity,values,thresholds=[],[],[],[],[]
    for slot,t,mode,folder,m,q,failed,ep in combined:
        paid=sum((Decimal(str(r["cost_usd"])) for r in q if r.get("cost_origin")=="provider_reported"),Decimal(0))
        status="error" if failed else "partial" if q else "unstarted"
        row=dict(slot=slot,pair=(slot+1)//2,mode=mode,batch=folder.name,preview_rows=len(views[mode]["shown"]),status=status,
                 action=None,score=None,deal=None,offer=None,chosen_added=None,chosen_best=None,tools=None,
                 valid_tables=None,chose_table_top=None,**count(q),reported_usd=str(paid),
                 unknown_price=sum(r.get("cost_origin")!="provider_reported" for r in q))
        if ep is not None:
            tag=ep["p53"]
            check(tag["mode"]==mode and tag["slot"]==slot and tag["pair"]==row["pair"] and
                  len(tag["checks"])==ep["model_calls"] and
                  all(c["opening"]==p._digest(inputs[mode]["user"]) for c in tag["checks"]), "input mismatch")
            inspect_decision(folder,t.manifest_entry(),prefix,m,q,ep,row,receipts)
            row["regular_preview_rows"]=row.pop("private_preview_rows")
            row["forced_closing"]=int(any(c["text_closing"] for c in tag["checks"]))
            trace=read(folder/ep["trace"])
            row.update(table_report(trace,slot,mode,view,truth,best,extra,target,activity,values,thresholds))
            if row["status"]=="complete":
                check(scores[row["offer"]]==row["score"],"native replay cannot reproduce score")
                row.update(chosen_added=int(row["offer"] in extra),chosen_best=int(row["offer"] in best))
        records.append(row)
    fields=dict.fromkeys(k for r in records for k in r)
    records=[{**fields,**r} for r in records]
    pairs=stats.paired(records)
    complete={r["pair"] for r in pairs if r["complete"]}
    matched=[r for r in records if r["pair"] in complete]
    for r in records:
        r["included"]=int(r["pair"] in complete)
    tables=dict(decisions=records,pairs=pairs,summary=stats.group_summary(matched),sensitivity=stats.sensitivity(pairs),
                choices=stats.choices(matched),ledger=ledgers,dispatch=dispatch,all_attempts=stats.group_summary(records))
    tables["candidates"]=stats.candidate_counts(matched,values,truth,
        [compact(r[0]) for r in views["near"]["shown"]],[compact(r[0]) for r in views["expanded"]["shown"]])
    for name,items in (("activity",activity),("estimates",values),("thresholds",thresholds)):
        if items:
            tables[name]=items
    save(HERE,tables,inputs,receipts)
    print([(r["near"],r["expanded"],r["delta"]) for r in pairs])
    print(tables["sensitivity"][0])
    print(len(dispatch),"requests",sum(r["tokens"] for r in dispatch),"tokens",
          round(sum(Decimal(r["reported_usd"] or "0") for r in dispatch),9),"USD")


if __name__=="__main__":
    main()
