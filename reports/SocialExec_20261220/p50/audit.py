"""Reconstruct P50 from immutable input digests, native seat views, and request journals."""
from collections import defaultdict
import json
from math import fsum, isclose
from statistics import mean

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p41.verify import sources
from reports.SocialExec_20261220.p46.audit import count, USAGE
from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p48.audit import compact
from reports.SocialExec_20261220.p49.audit import price_log
from socialrsi.workspace import branches, ct_offers
from .run import (A, V, NEW, HERE, ORDER, ROOT, LIMITS, directory, check_input, evidence,
                  fixed, base, p, read, check, sha256_file)


def check_receipt(table, catalogue, corrected):
    check(("ct_checks" in table)==corrected, "correction in wrong arm")
    changes={}
    if corrected:
        changes={(r["row"],r["reply"]):r for r in table["ct_checks"]["corrections"]}
    prices={tuple(v):net for v,net,_,_ in catalogue["proposals"]}
    for i,row in enumerate(table["rows"],1):
        replies=row["responses"]
        mass=fsum(prob for _,prob,_ in replies)
        check(isclose(mass,1,abs_tol=1e-8) and isclose(row["expected"],
              fsum(prob*u for _,prob,u in replies)/mass,abs_tol=1e-6),"invalid probabilities or mean")
        if not corrected:
            continue
        a=row["action"]
        for reply,_,u in replies:
            if reply=="propose" and not catalogue["expires"]:
                check((i,reply) not in changes,"open continuation altered")
                continue
            if reply=="end":
                net=catalogue["accept"] if a["action"]=="accept" else catalogue["withdraw"]
            else:
                net=prices[tuple(a["offer"])] if reply=="accept" else catalogue["decline"]
            check(u==net,"incorrect deterministic value")
            change=changes.pop((i,reply),None)
            if change:
                check(change["net"]==u and change["stated"]!=u,"invalid correction record")
    check(not changes,"spurious correction")


def inspect_decision(root,task,prefix,m,reqs,episode,report,receipts):
    check(all(episode[k]==v for k,v in task.items()) and
          episode["trace"]=="transcripts/"+p._digest(task["record_key"])[:20]+".json","wrong identity")
    path=root/episode["trace"]
    tr=read(path)
    turn,=tr["turns"]
    arm=task["arm_alias"]
    seat=task["evaluated_seat"]
    check(all(tr[k]==v for k,v in task.items()) and tr["outcome"]==episode["outcome"]
          and turn["seat_name"]==seat and turn["round_no"]==task["turn"]
          and turn["turn_idx"]==prefix.visible.decision,"trace drift")
    calls=turn["call_records"]
    clean=[q for q in reqs if q["ok"]]
    check(0<len(calls)==episode["model_calls"]==len(clean)<=m["budget"]["max_model_calls_per_turn"],
          "model budget")
    check(all(all(c[k]==q["usage"][k] for k in USAGE[:3]) and c["requested_effort"]==base.EFFORT and
              0<c["requested_max_tokens"]<=m["budget"]["max_tokens_per_call"]
              for c,q in zip(calls,clean,strict=True)), "model request")
    check(all(episode[k]==turn["budget"][k]==count(clean)[k] for k in USAGE[:3]),"token balance")
    audit=turn["audit"]
    tools=audit.get("bash_audit",[])
    check(len(tools)==episode["tool_calls"]==turn["budget"]["tool_calls"] <= (0 if arm==A else 4)
          and not any(b.get("scheduled_check") for b in tools) and not turn["used_fallback"]
          and not audit.get("program_submitted"),"nonempty workspace or program submitted action")
    proj=p._trial_projection(p.SEATS["ct"](),prefix.visible,seat,prefix.visible.decision)
    cat=ct_offers.catalogue(proj["parameters"],proj["public_moves"],seat)
    ev=ct_offers.preview(cat)
    if arm==NEW:
        check(all(audit["ct_offer_evidence"][k]==v for k,v in ev.items()),"private evidence mismatch")
    else:
        check("ct_offer_evidence" not in audit,"unexpected domain evidence")
    valid=[e for e in tools if e.get("comparison") and e["result_delivered"]]
    matches=[e for e in valid if e.get("comparison_committed") is not None]
    check(len(matches)<=1,"ambiguous comparison")
    for e in valid:
        table=e["comparison"]
        check(table["cursor"]==len(prefix.history),"stale comparison")
        check_receipt(table,cat,arm==NEW)
        receipts.append(dict(slot=report["slot"],call=e["call"],committed=e.get("comparison_committed"),
                             version=table["version"],receipt=branches.render(table)))
    report.update(tools=len(tools), valid_tables=len(valid), matched=len(matches),
                  comparisons_rejected=sum(bool(e.get("comparison_error")) for e in tools),
                  corrections=sum(len(e["comparison"].get("ct_checks",{}).get("corrections",[])) for e in valid),
                  versions=len({e["comparison"]["version"] for e in valid}),
                  offer_code_mentions=sum("w.offers" in e["command"] for e in tools),
                  private_preview_rows=len(ev["shown"]) if arm==NEW else 0,
                  private_calc_ms=1000*audit["ct_offer_evidence"]["elapsed_s"] if arm==NEW else None,
                  repair=int(episode["repair_attempted"]),elapsed_s=episode["elapsed_s"],trace_sha256=sha256_file(path))
    if episode["parse_failed"]:
        check(tr["outcome"] is None,"invalid scored submission")
        report.update(status="invalid")
        return
    payload=audit["submitted_action"]["payload"]
    with p.replay(prefix.source,prefix.history) as (adapter,state):
        check(adapter.seat_view(state,seat)==prefix.visible.view,"seat mismatch")
        action,error,_=adapter.parse_action(state,seat,json.dumps(payload))
        check(action and action.payload==payload,error or "action drift")
        result=p.branch(adapter,state,action)
    check(result==tr["outcome"] and (result["terminal"]==(result["terminal_score"] is not None)),"native replay")
    vector=result["action"]["offer_for_actor"]
    proposed=payload["action"]=="propose"
    chosen_top=None
    if matches:
        event,=matches
        items=event["comparison"]["rows"]
        chosen=items[event["comparison_committed"]]
        check(chosen["action"]==payload,"selected candidate differs")
        chosen_top=int(chosen["expected"]==max(r["expected"] for r in items))
    report.update(status="complete" if result["terminal"] else "open",
                  score=int(result["terminal_score"]) if result["terminal"] else None,
                  action=result["action"]["outcome"],offer=compact(vector),reply=(result["reply"] or {}).get("outcome"),
                  deal=int(result["deal_reached"]) if result["terminal"] else None,
                  repeat_countered=int(proposed and any(vector==v for v,_ in ev["countered"])),
                  in_near_set=int(proposed and any(vector==r[0] for r in ev["shown"])),chose_table_top=chosen_top)


def inspect(i,arm,root,label,study,ids,dispatch,receipts,*,snapshot=False):
    m=read(root/"frozen_manifest.json")
    progress=read(root/"progress.json")
    task,=m["tasks"]
    check(progress["state"] in ("completed","paused","incomplete") and not progress["active"],"in progress")
    check(m==read(root/"preview_manifest.json") and m["extra"]["slot"]==i and m["extra"]["study"]==study and
          task["arm_alias"]==arm and task["case"]==label and task["repeat"]==(i-1)//3 and
          m["model"]==base.MODEL and m["effort"]==base.EFFORT and not m["transport_streaming"] and
          all(m["budget"][k]==v for k,v in fixed.STEPS.items()),"inconsistent task")
    check(m["extra"]["limits"]==LIMITS and progress["token_budget"]==LIMITS["max_tokens"] and
          float(progress["balance"]["limit"])==float(LIMITS["max_balance_drop"]),"incorrect budget")
    prefix=p.load_prefix(label,ROOT/"runs",m["upstream"],prior_views=True)
    check(prefix.metadata()==m["extra"]["cases"][label],"wrong source history")
    opening=read(root/"opening.json")
    check_input(opening,arm,prefix)
    check(p._digest(opening)==m["extra"]["opening_sha256"],"input digest")
    if arm!=A:
        check(m["shell_workspaces"][task["arm"]]["revision"]==(9 if arm==NEW else 8),"workspace version")
    requests=list(p.read_jsonl(root/"requests.jsonl"))
    for q in requests:
        check(q["model"]==base.MODEL and q["record_key"]==task["record_key"] and
              q["round_no"]==task["turn"] and q["turn_idx"]==prefix.visible.decision,"request identity")
        key=q.get("request_id")
        check(not key and not q["ok"] or key and key not in ids,"request duplicated or missing")
        if key:
            ids.add(key)
    usage,beyond=price_log(requests,folder=root.name,dispatch=dispatch)
    check(not beyond and len(requests)<=LIMITS["max_requests"] and all(
          usage[k]==progress["usage"][k] for k in (*USAGE,"uncached_input_tokens","unknown_usage","failed_requests",
          "requests","unpriced_requests","provider_reported_usd")),"physical ledger drift")
    totals=count(requests)
    row=dict(slot=i,sample=task["repeat"]+1,item=task["item_id"],seat=task["evaluated_seat"],other=task["other_roles"],
             arm=arm,status="partial",action=None,offer=None,reply=None,deal=None,score=None,
             repeat_countered=None,in_near_set=None,tools=None,valid_tables=None,matched=None,chose_table_top=None,
             comparisons_rejected=None,corrections=None,versions=None,offer_code_mentions=None,private_preview_rows=None,
             private_calc_ms=None,repair=None,elapsed_s=None,trace_sha256=None,**totals,
             reported_usd=f'{usage["provider_reported_usd"]:.9f}',unknown_price=usage["unpriced_requests"])
    episodes=list(p.read_jsonl(root/"episodes.jsonl"))
    check(len(episodes)<=1,"multiple results")
    if episodes and "error" not in episodes[0]:
        check(progress["completed"]==1,"unfinished result")
        inspect_decision(root,task,prefix,m,requests,episodes[0],row,receipts)
    else:
        check(progress["completed"]==0,"missing completion")
        row["status"]="error" if episodes else "partial" if requests else "unstarted"
    ledger=dict(slot=i,folder=root.name,state=progress["state"],stop=progress["stop_reason"],
                started=progress["started_at"],wall_s=progress["elapsed_s"],hashes=sources(root,m,snapshot=snapshot),
                provider_usd=row["reported_usd"],account_drawdown=progress["balance"]["drawdown"],
                native_user_sha256=p._digest(p.SEATS["ct"]().render_turn_prompt(prefix.visible,task["evaluated_seat"])[1]),
                opening_sha256=p._digest(opening),manifest_sha256=sha256_file(root/"frozen_manifest.json"),
                request_sha256=sha256_file(root/"requests.jsonl"),episode_sha256=sha256_file(root/"episodes.jsonl") if episodes else None)
    return row,ledger,opening


def pairs(records):
    by_unit=defaultdict(dict)
    for r in records:
        key=(r["sample"],r["item"],r["seat"],r["other"])
        check(r["arm"] not in by_unit[key],"repeat within arm")
        by_unit[key][r["arm"]]=r
    paired=[]
    for (sample,item,seat,other),arms in by_unit.items():
        new=arms[NEW]
        for ref in (A,V):
            old=arms[ref]
            complete=new["status"]==old["status"]=="complete"
            paired.append(dict(sample=sample,item=item,seat=seat,other=other,reference=ref,base_score=old["score"],
                               v46_score=new["score"],complete=int(complete),
                               delta=new["score"]-old["score"] if complete else None,
                               ref_tokens=old["tokens"],v46_tokens=new["tokens"]))
    return paired


def summary(records):
    result=[]
    for arm in (A,V,NEW):
        group=[r for r in records if r["arm"]==arm]
        ok=[r for r in group if r["status"]=="complete"]
        totals={k:sum(r[k] for r in group) for k in ("requests","failed","unknown_usage","unknown_price","tokens",
                   "input_tokens","cached_input_tokens","uncached_input_tokens","output_tokens","reasoning_tokens")}
        result.append(dict(arm=arm,attempts=len(group),terminal=len(ok),mean=mean(r["score"] for r in ok) if ok else None,
                           deals=sum(r["deal"] for r in ok),confirmed_tools=sum(r["tools"] or 0 for r in group),
                           **totals,reported_usd=f'{fsum(float(r["reported_usd"]) for r in group):.9f}'))
    return result


def save(folder,tables,inputs,receipts):
    for name,table in tables.items():
        csv_report(folder/(name+".csv"),table)
    for name,content in [("inputs",inputs),("receipts",receipts)]:
        with (folder/(name+".json")).open("w",encoding="utf8",newline="\n") as f:
            json.dump(content,f,indent=2,ensure_ascii=False)
            f.write("\n")


def main():
    shared,digests=fixed.history()
    records,logs,dispatch,receipts=[],[],[],[]
    ids,openings=set(),{}
    legal={r["offer"]:r for r in rows(fixed.HERE/"actions.csv")}
    for i,arm in enumerate(ORDER,1):
        root=directory(i)
        m=read(root/"frozen_manifest.json")
        check(m["extra"]["p47_digests"]==digests and len(shared)==2,"archive drift")
        row,log,opening=inspect(i,arm,root,fixed.LABEL,"ct_offers_p50",ids,dispatch,receipts,snapshot=True)
        if row["status"]=="complete":
            check(int(legal[row["offer"]]["score"])==row["score"],"P48 enumeration mismatch")
        check(row["status"]!="open" and openings.setdefault(arm,opening)==opening, "unexpected prefix result")
        records.append(row)
        logs.append(log)
    check(len({r["native_user_sha256"] for r in logs})==1 and
          all(a["started"]<b["started"] for a,b in zip(logs,logs[1:])),"input or dispatch mismatch")
    tables=dict(decisions=records,ledgers=logs,dispatch=dispatch,pairs=pairs(records),summary=summary(records))
    save(HERE,tables,openings,receipts)
    activity=[]
    for r in records:
        if r["tools"]:
            root=directory(r["slot"])
            episode,=p.read_jsonl(root/"episodes.jsonl")
            tr=read(root/episode["trace"])
            entries=tr["turns"][0]["audit"]["bash_audit"]
            for e in entries:
                cmd=e["command"]
                activity.append(dict(slot=r["slot"],arm=r["arm"],call=e["call"],
                                     script_changed=int("compare.py" in e["changed"]),
                                     table=int("comparison" in e),error=e.get("comparison_error"),
                                     reads_source=int("getsource(" in cmd or "getsourcefile(" in cmd),
                                     offers_mentioned=int("w.offers" in cmd),preview_clipped=int(bool(e.get("preview_clipped"))),
                                     elapsed_s=e["elapsed_s"]))
    if activity:
        csv_report(HERE/"activity.csv",activity)
    print([(r["arm"],r["status"],r["score"],r["tokens"]) for r in records])


if __name__=="__main__":
    main()
