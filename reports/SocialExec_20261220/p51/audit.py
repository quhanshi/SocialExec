"""Verify native CT games, visible receipts, version changes and joint admission limits."""
from decimal import Decimal
import json
import re

from reports.SocialExec_20261220.p41.verify import sources
from reports.SocialExec_20261220.p46.audit import count, replay, USAGE
from reports.SocialExec_20261220.p46.opportunity import check_rule, gains
from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p48.audit import compact
from reports.SocialExec_20261220.p50.audit import check_receipt, pairs, save, summary
from socialrsi.experiments import social_tom_checkpoint as ck
from socialrsi.runtime.accounting import _empty, _accumulate
from socialrsi.workspace import branches, ct_offers
from .run import (A,V,NEW, HERE, STUDY, LIMITS, ORDER, p, native, prior, jobs, observe, local_stop,
                  read, check, sha256_file)


def journal(reqs,task,root,previous,ids):
    usage=_empty()
    dispatch=[]
    for i,q in enumerate(reqs,1):
        check(q["record_key"]==task.record_key and q["model"]==task.model and q["turn_idx"]>=1 and
              q["turn_idx"]*2==q["round_no"],"wrong request")
        rid=q.get("request_id")
        check((not rid and not q["ok"]) or (rid and rid not in ids),"missing or duplicate request ID")
        if rid:
            ids.add(rid)
        before=usage["input_tokens"]+usage["output_tokens"]
        check(local_stop(usage,previous) is None and before<LIMITS["max_tokens"],"request after limit")
        charge=usage["provider_reported_usd"]
        dispatch.append(dict(folder=root.name,request=i,decision=q["turn_idx"],tokens_before=before,
                             usd_before=str(charge),batch_usd_before=str(previous+Decimal(str(charge))),
                             reported_usd=str(q["cost_usd"]) if q["cost_origin"]=="provider_reported" else None,
                             **count([q])))
        _accumulate(usage,q)
    return usage,dispatch


def check_ceiling(task):
    """Evaluation only. P1 can accept immediately or wait at least two additional actions for a deal."""
    adapter,state=native.initialize(task)
    g=state.game
    other,own=[gains(adapter,state,i) for i in (0,1)]
    positive=[v for k,v in own.items() if v>0 and other[g.flip_array[k]]>0]
    adapter.advance_non_evaluated(state,None)
    ref=[r for r in rows(prior.price.HERE/"receiver_options.csv")
         if r["item"]==task.item_id and r["seat"]==task.evaluated_seat and r["other"]==task.other_roles]
    accept,=[int(r["score"]) for r in ref if r["action"]=="accept"]
    bound=max(-2,accept,max(positive)-3)
    winning=next(r for r in ref if r["score"] and int(r["score"])==bound)
    act=dict(action=winning["action"])
    if act["action"]=="propose":
        act["offer"]=json.loads(winning["offer"])
    move,err,_=adapter.parse_action(state,"P1",json.dumps(act))
    check(move and move.payload==act,err or "upper witness")
    step=p.branch(adapter,state,move)
    check(step["terminal"] and step["terminal_score"]==bound,"unattained maximum")
    return dict(item=task.item_id,seat=task.evaluated_seat,other=task.other_roles,
                best_joint_gross=max(positive),direct_accept=accept,direct_exit=-2,
                maximum=bound,witness=winning["offer"],distance=winning["distance"])


def turns_report(task,turns,slot,receipts,*,partial=None):
    result=[]
    adapter,state=native.initialize(task)
    adapter.advance_non_evaluated(state,None)
    seen_versions=set()
    for number,t in enumerate(turns,1):
        check(adapter.current_actor(state)==task.evaluated_seat and t["turn_idx"]==number,"turn alignment")
        projected=p._trial_projection(adapter,state,"P1",number)
        cat=ct_offers.catalogue(projected["parameters"],projected["public_moves"],"P1")
        evidence=ct_offers.preview(cat)
        a=t["audit"]
        if task.arm_alias==NEW:
            check(all(a["ct_offer_evidence"][k]==v for k,v in evidence.items()),"non-visible evidence")
        else:
            check("ct_offer_evidence" not in a,"arm contamination")
        entries=a.get("bash_audit",[])
        check(len(entries)==t["budget"]["tool_calls"]<=4 and t["budget"]["model_calls"]<=5,
              "per-turn limits")
        matched=None
        valid=edits=corrected=0
        for e in entries:
            if e.get("comparison") and e["result_delivered"]:
                table=e["comparison"]
                check(table["cursor"]==len(projected["public_moves"]),"stale receipt")
                check_receipt(table,cat,task.arm_alias==NEW)
                valid+=1
                corrected+=len(table.get("ct_checks",{}).get("corrections",[]))
                edits+=int(table["version"] not in seen_versions)
                seen_versions.add(table["version"])
                chosen=e.get("comparison_committed")
                if chosen is not None:
                    check(matched is None and table["rows"][chosen]["action"]==a["submitted_action"]["payload"],
                          "invalid commit")
                    matched=int(table["rows"][chosen]["expected"]==max(r["expected"] for r in table["rows"]))
                receipts.append(dict(slot=slot,decision=number,call=e["call"],version=table["version"],
                                     scheduled=bool(e.get("scheduled_check")),selected=chosen,receipt=branches.render(table)))
        if a["submitted_action"] is None:
            check(partial is None and t==turns[-1],"invalid partial")
            break
        payload=a["submitted_action"]["payload"]
        check(not t["used_fallback"] and not a.get("program_submitted"),"non-model action")
        if partial:
            saved=partial["actions"][number-1]
            check(saved["payload"]==payload and saved["seat"]=="P1","checkpoint action drift")
        move,error,_=adapter.parse_action(state,"P1",json.dumps(payload))
        check(move and move.payload==payload,error or "action mismatch")
        step=p.branch(adapter,state,move)
        vec=step["action"]["offer_for_actor"]
        proposals={tuple(v):(net,d,c) for v,net,d,c in cat["proposals"]}
        net,d,previous=proposals.get(tuple(vec),(None,None,0))
        shown=any(r[0]==vec for r in evidence["shown"])
        if net is not None:
            check(net==step["focal_gain"]+cat["decline"],"visible net mismatch")
        result.append(dict(slot=slot,item=task.item_id,arm=task.arm_alias,decision=number,
                           action=step["action"]["outcome"],offer=compact(vec),reply=(step["reply"] or {}).get("outcome"),
                           terminal=int(step["terminal"]),score=step["terminal_score"],
                           if_accepted=net,changed_chips=d,countered_before=previous,
                           in_near_set=int(shown),shown_to_model=int(shown and task.arm_alias==NEW),
                           model_calls=t["budget"]["model_calls"],tools=len(entries),
                           auto=sum(bool(e.get("scheduled_check")) for e in entries),tables=valid,new_versions=edits,
                           chose_table_top=matched,corrected=corrected,
                           errors=sum(bool(e.get("comparison_error")) for e in entries),
                           source_lookups=sum("getsource(" in e["command"] or "getsourcefile(" in e["command"] for e in entries),
                           offer_code_mentions=sum(bool(re.search(r"""w\.offers\b|getattr\(w,\s*['"]offers['"]""",
                                                                  e["command"])) for e in entries),
                           nonzero_exit=sum(bool(e.get("exit_code")) for e in entries),
                           clipped=sum(bool(e.get("preview_clipped")) for e in entries),
                           preview_rows=len(evidence["shown"]) if task.arm_alias==NEW else 0,
                           auto_ct_ms=a["ct_offer_evidence"]["elapsed_s"]*1000 if task.arm_alias==NEW else None))
    if partial:
        check(not adapter.is_terminal(state) and ck._digest(state.events)==partial["events_hash"],"prefix drift")
    return result


def verify(slot,task,root,previous,ids,receipts,*,snapshot=False):
    m=read(root/"frozen_manifest.json")
    status=read(root/"progress.json")
    check(status["state"] in ("paused","completed","incomplete") and not status["active"],"not finished")
    check(m==read(root/"preview_manifest.json") and m["tasks"]==[task.manifest_entry()] and
          m["extra"]["slot"]==slot and m["extra"]["limits"]==LIMITS and m["extra"]["study"]=="ct_receivers_p51"
          and m["extra"]["order"]==json.loads(json.dumps(ORDER)) and all(
              m["budget"][k]==v for k,v in prior.fixed.STEPS.items()) and not m["transport_streaming"],"protocol drift")
    check(status["token_budget"]==LIMITS["max_tokens"] and status["balance"]["limit"]==LIMITS["max_balance_drop"]
          and read(root/"shared_balance.json")["path"]==str(STUDY/"balance.json"),"wrong balance owner")
    first=read(root/"opening.json")
    _,system,user,private=observe(task)
    check(first["user"]==user+private and first["system"].startswith(system) and
          m["extra"]["native_user_sha256"]==p._digest(user) and m["extra"]["opening_sha256"]==p._digest(first),
          "unverified input")
    if task.arm_alias==A:
        check(not first["tools"] and first["system"]==system,"text arm")
    else:
        check([t["name"] for t in first["tools"]]==["bash"] and
              m["shell_workspaces"][task.arm]["revision"]==(10 if task.arm_alias==NEW else 8),"workspace version")
    reqs=list(p.read_jsonl(root/"requests.jsonl"))
    usage,dispatch=journal(reqs,task,root,previous,ids)
    check(all(usage[k]==status["usage"][k] for k in (*USAGE,"uncached_input_tokens","unknown_usage",
           "requests","failed_requests","unpriced_requests","provider_reported_usd")),"cost drift")
    episodes=list(p.read_jsonl(root/"episodes.jsonl"))
    check(len(episodes)<=1 and all(e["record_key"]==task.record_key for e in episodes),"duplicate or mixed trials")
    block=None
    if episodes and not episodes[0].get("error"):
        check(status["completed"]==1,"invalid completion")
        # The native verifier expects the unaugmented user field. Its exact suffix was checked above.
        details=replay(task,root,episodes[0],m,reqs,dict(first,user=user))
        turns=read(root/episodes[0]["trace"])["turns"]
    else:
        check(not status["completed"],"missing terminal episode")
        checkpoint=ck.EpisodeCheckpoint(root,task)
        turns=[]
        if checkpoint.path.exists():
            doc=read(checkpoint.path)
            block=doc["data"]
            check(ck._digest(block)==doc["digest"] and block["identity"]==checkpoint._identity(),"invalid checkpoint")
            checkpoint._verify_requests(block)
            turns=block["turns"]
        details=dict(status="error" if episodes else "partial" if reqs else "unstarted",score=None,
                     termination=status["stop_reason"],deal=None,actions=None,decisions=None,tools=None,auto=None,
                     comparison_tables=None,matched=None,repairs=None,elapsed_s=None,
                     trace_sha256=sha256_file(checkpoint.path) if block else None)
    turns=turns_report(task,turns,slot,receipts,partial=block)
    row=dict(slot=slot,sample=1,item=task.item_id,arm=task.arm_alias,seat=task.evaluated_seat,other=task.other_roles,
             **details,verified_decisions=len(turns),**count(reqs),reported_usd=f'{usage["provider_reported_usd"]:.9f}',
             unknown_price=usage["unpriced_requests"])
    ledger=dict(slot=slot,folder=root.name,state=status["state"],stop=status["stop_reason"],started=status["started_at"],
                wall_s=status["elapsed_s"],hashes=sources(root,m,snapshot=snapshot),drawdown=status["balance"]["drawdown"],
                native_user_sha256=p._digest(user),opening_sha256=p._digest(first),manifest_sha256=sha256_file(root/"frozen_manifest.json"),
                requests_sha256=sha256_file(root/"requests.jsonl"),episodes_sha256=sha256_file(root/"episodes.jsonl") if episodes else None)
    return row,ledger,turns,dispatch,first,Decimal(str(usage["provider_reported_usd"]))


def main():
    check_rule()
    previous,ids,receipts=Decimal(0),set(),[]
    records,logs,steps,dispatch=[],[],[],[]
    openings,limits,native_hash={},{},{}
    balance=read(STUDY/"balance.json")
    check(balance["unit"].upper()=="USD" and balance["limit"]==LIMITS["max_balance_drop"],"account guard")
    for i,(task,root) in enumerate(jobs(),1):
        row,log,decisions,requests,first,cost=verify(i,task,root,previous,ids,receipts,snapshot=True)
        previous+=cost
        item=task.item_id
        check(native_hash.setdefault(item,log["native_user_sha256"])==log["native_user_sha256"],"changed native prompt")
        openings.setdefault(item,{})[task.arm_alias]=first
        if item not in limits:
            limits[item]=check_ceiling(task)
        if row["status"]=="complete":
            check(row["score"]<=limits[item]["maximum"] and decisions[-1]["score"]==row["score"]
                  and len(decisions)==row["decisions"],"invalid score or missing turn")
        records.append(row)
        logs.append(log)
        steps.extend(decisions)
        dispatch.extend(requests)
    check(all(a["started"]<b["started"] for a,b in zip(logs,logs[1:])),"dispatch order")
    check(all(set(group)=={A,V,NEW} for group in openings.values()),"missing condition")
    tables=dict(episodes=records,ledgers=logs,decisions=steps,dispatch=dispatch,pairs=pairs(records),
                limits=list(limits.values()),summary=summary(records))
    save(HERE,tables,openings,receipts)
    print([(r["item"],r["arm"],r["score"]) for r in records])
    print(len(dispatch),"requests",sum(r["tokens"] for r in dispatch),"tokens",round(previous,9),"USD")


if __name__=="__main__":
    main()
