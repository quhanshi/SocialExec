"""Offline audit of P55. Replay native actions and compare the two preview renderings."""
import argparse
import ast
from copy import deepcopy
from dataclasses import asdict
from decimal import Decimal
from itertools import product
import json
from math import isclose

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p46.audit import USAGE, count
from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p48.audit import compact
from reports.SocialExec_20261220.p50.audit import check_receipt
from socialrsi.runtime.accounting import _empty, _accumulate
from socialrsi.workspace import branches, domain, unified
from socialrsi.workspace.paths import digest
from . import preview, continuation, stats
from .run import (A, D, S, SD, GAMES, HERE, LIMITS, STEPS, b28, b32, check, ct_offers,
                  expected_first, folder, p, prefixes_for, read, rhs, sha, sources, task_list)

NAMES = {A:"Text",D:"Domain Tools",S:S,SD:"SocialExec + Domain"}


def cost(requests):
    paid = sum((Decimal(str(q["cost_usd"])) for q in requests if q["cost_origin"]=="provider_reported"),Decimal(0))
    return dict(reported_usd=str(paid),unknown_price=sum(q["cost_origin"]!="provider_reported" for q in requests),
                **count(requests))


def journal(root,tasks,manifest,ids,*,partial=False):
    game=tasks[0].benchmark
    status=read(root/"progress.json")
    check(partial or (not status["active"] and status["state"] in ("completed","paused","incomplete")),"still active")
    extra=root==continuation.FOLDER
    offset=3 if extra else 0
    limits=continuation.LIMITS if extra else LIMITS[game]
    check(limits==manifest["extra"]["limits"] and status["token_budget"]==limits["max_tokens"] and
          status["balance"]["limit"]==limits["max_balance_drop"],"run limits")
    reqs={t.record_key:[] for t in tasks}
    total=_empty()
    last=None
    events=[]
    for q in p.read_jsonl(root/"requests.jsonl"):
        slot=manifest["keys"].index(q["record_key"])+1
        task=tasks[slot-1]
        item=(slot,q["turn_idx"],q["round_no"])
        check(q["model"]==rhs.MODEL and q["attempt"]==1 and (not last or item>=last),"request order")
        if q.get("request_id"):
            check(q["request_id"] not in ids,"duplicate physical request")
            ids.add(q["request_id"])
        else:
            check(not q["ok"],"unknown successful request")
        if last!=item:
            start=total.copy()
            last=item
        check(not b32.stop(total,start,limits=limits),"request launched outside bounds")
        reqs[task.record_key].append(q)
        events.append(dict(game=game,slot=slot+offset,arm=NAMES[task.arm_alias],turn=item[1],round=item[2],
                           number=total["requests"]-start["requests"]+1,ok=int(q["ok"]),**cost([q])))
        _accumulate(total,q)
    if not partial:
        check(all(total[k]==status["usage"][k] for k in (*USAGE,"requests","failed_requests","unknown_usage",
                  "unpriced_requests","provider_reported_usd","uncached_input_tokens")),"billing drift")
    hashes=sources(root,manifest)
    bill=dict(game=game,batch=root.name,state=status["state"],stop=status["stop_reason"],source_hashes=hashes,
              elapsed_s=status["elapsed_s"],admission_tokens=limits["max_tokens"],admission_usd=limits["max_provider_usd"],
              completed=status["completed"],manifest_sha256=sha(root/"frozen_manifest.json"),
              requests_sha256=sha(root/"requests.jsonl"),episodes_sha256=sha(root/"episodes.jsonl")
              if (root/"episodes.jsonl").exists() else None,drawdown=status["balance"]["drawdown"],
              **cost([q for requests in reqs.values() for q in requests]))
    return reqs,events,bill


def scores_for(item):
    if item=="ct_b32":
        candidates=[r for r in rows(b32.old.HERE/"b32_options.csv") if r["decision"]=="2"]
    else:
        check(item=="ct_b28","unknown board")
        candidates=rows(b28.HERE/"actions.csv")
    check(all(e["score"] for e in candidates),"unresolved action in table")
    return {r["offer"]:int(r["score"]) for r in candidates}


def check_actions(prefix):
    """Evaluation only. Fork every legal native action at the observed prefix."""
    known=scores_for(prefix.source["item_id"])
    seat=prefix.source["evaluated_seat"]
    observed={}
    with p.replay(prefix.source,prefix.history) as (adapter,state):
        view=adapter.seat_view(state,seat).extra_visible
        for vec in product(*(range(n+1) for n in view["total_chip_pool"])):
            offer=list(vec)
            payload=dict(action="propose",offer=offer)
            if offer==view["incoming_offer_for_me"]:
                payload=dict(action="accept")
            elif offer==view["own_initial_chips"]:
                payload=dict(action="withdraw")
            copy=deepcopy(state)
            action,error,_=adapter.parse_action(copy,seat,json.dumps(payload))
            check(action and action.payload==payload,error or "illegal alternative")
            result=p.branch(adapter,copy,action)
            score=(result["focal_gain"] if result["deal_reached"] else 0)-copy.actions_count
            check(result["action"]["offer_for_actor"]==offer and result["terminal"] and
                  result["terminal_score"]==score,"counterfactual scoring")
            observed[compact(offer)]=score
    check(observed==known,"native action table changed")
    return dict(case=prefix.source["item_id"],seat=seat,visible=p._digest(asdict(prefix.visible.view)),
                actions=len(observed),positive=sum(v>0 for v in observed.values()),best=max(observed.values()),
                best_count=sum(v==max(observed.values()) for v in observed.values()),scores_sha256=p._digest(observed))


def coverage(turn, catalogue, scores, data, actions):
    """Literal rows and holdings are presentation diagnostics only. Never infer causal use."""
    audit=turn["audit"]
    top=max(scores.values())
    positive={key for key,v in scores.items() if v>0}
    highest={key for key,v in scores.items() if v==top}
    holdings={compact(r[0]):r for r in catalogue["proposals"]}
    check(len(scores)==len(holdings)+2 and positive<=holdings.keys(),"wrong CT table")
    offer=compact(turn["outcome"]["action"]["offer_for_actor"]) if turn["outcome"] else None
    in_preview={compact(x[0]) for x in audit.get("ct_offer_evidence",{}).get("shown",[])}
    in_domain=set()
    for result in audit.get("domain_audit",[]):
        if not (result["ok"] and result["result_delivered"]):
            continue
        e=result["evidence"]
        in_domain.update(compact(r[0]) for r in e.get("proposals",[]))
        in_domain.update(compact(r[0]) for r in e.get("holdings_and_utility",[]))
        in_domain.update(compact(r["holding"]) for r in e.get("rows",[]))
    seen={tag:set() for tag in ("raw","actual","default","table","holding_in_output","holding_in_default")}
    for e in audit.get("bash_audit",[]):
        if not e["result_delivered"]:
            continue
        if e.get("comparison"):
            for r in e["comparison"]["rows"]:
                if "offer" in r["action"]:
                    seen["table"].add(compact(r["action"]["offer"]))
        rendered=preview.ordinary(e)
        if rendered is None:
            continue
        for k,s in zip(("raw","actual","default"),(e["stdout"],rendered[0],rendered[1])):
            text="".join(s.split())
            seen[k].update(key for key,x in holdings.items() if compact(x) in text)
            if k!="raw":
                tag="holding_in_output" if k=="actual" else "holding_in_default"
                seen[tag].update(key for key in holdings if key in text)
    for k in sorted(positive | ({offer} - {None})):
        actions.append(dict(**data,offer=k,native_score=scores[k],best=int(k in highest),shown=int(k in in_preview),
                            domain=int(k in in_domain),**{tag:int(k in s) for tag,s in seen.items()},chosen=int(k==offer)))
    return dict(offer=offer,best=top,selected_best=int(offer in highest),positive_offers=len(positive),
                best_in_opening=int(bool(highest&in_preview)),best_in_domain=int(bool(highest&in_domain)),
                best_in_table=int(bool(highest&seen["table"])),best_in_stdout=int(bool(highest&seen["raw"])),
                best_in_output=int(bool(highest&seen["actual"])),best_by_default=int(bool(highest&seen["default"])),
                best_holding_in_output=int(bool(highest&seen["holding_in_output"])))


def program_features(snapshot):
    """Describe the observed RHS sources. Parse only, never import or execute a guest script."""
    text=snapshot["text"]
    check(not snapshot["clipped"] and digest(text.encode())==snapshot["sha256"],"program snapshot mismatch")
    tree=ast.parse(text)
    names={n.attr for n in ast.walk(tree) if isinstance(n,ast.Attribute)
           and isinstance(n.value,ast.Name) and n.value.id=="w"}
    literal=[n.value.value for n in ast.walk(tree) if isinstance(n,ast.Assign) and
             any(isinstance(t,ast.Name) and t.id in ("p0","p1") for t in n.targets) and
             isinstance(n.value,ast.Constant) and isinstance(n.value.value,(int,float))]
    return dict(reads_moves=int("moves" in names),reads_context=int("c" in names),
                literal_probability=literal[0] if len(literal)==1 else None)


def feedback_shown(turn, previous, projection):
    entries=previous["audit"].get("bash_audit",[]) if previous else []
    receipts=[branches.resolve(e,"rhs","seeker",projection["public_moves"]) for e in entries
              if e.get("comparison_committed") is not None]
    check(len(receipts)<=1,"multiple prior comparisons")
    expected=receipts[0] if receipts else {}
    check(expected==turn["audit"].get("comparison_feedback",{}),"feedback mismatch")
    if expected:
        check(branches.reminder(expected) in turn["first"]["user"],"feedback omitted from prompt")
    return expected


def inspect_tools(turn, tag, projection, catalogue, submitted, files, out):
    game=tag["game"]
    audit=turn["audit"]
    ds=audit.get("domain_audit",[])
    bash=audit.get("bash_audit",[])
    arm=tag["arm"]
    check(not ds or arm in (NAMES[D],NAMES[SD]),"unauthorized domain")
    check(not bash or arm in (NAMES[S],NAMES[SD]),"unauthorized shell")
    check(not audit.get("program_submitted"),"automatic submission")
    if game=="ct" and arm in (NAMES[D],NAMES[SD]):
        check(all(audit["ct_offer_evidence"][k]==v for k,v in ct_offers.preview(catalogue).items()),
              "automatic CT receipt drift")
    else:
        check("ct_offer_evidence" not in audit,"unexpected evidence")
    for i,d in enumerate(ds,1):
        view=projection["parameters"]
        args=d["args"]
        try:
            result=ct_offers.domain_query(view,catalogue,args) if catalogue else domain.query(game,view,args)
        except ValueError as exc:
            check(not d["ok"] and d["error"]==str(exc),"erroneous tool rejection")
        else:
            check(d["ok"] and json.loads(json.dumps(result))==d["evidence"],"changed domain result")
        out["domain"].append(dict(**tag,query=i,ok=int(d["ok"]),delivered=int(d["result_delivered"]),
                                  elapsed_s=d["elapsed_s"],args=compact(args)))
    tables=[]
    logs=[]
    n_changes=0
    n_created=0
    n_removed=0
    summary=audit.get("bash_summary",{})
    for i,e in enumerate(bash):
        scheduled=bool(e.get("scheduled_check"))
        explicit=e.get("preview_chars")
        delivered=e["result_delivered"]
        check(explicit is None or (not scheduled and unified.valid_preview_chars(explicit)),"preview option")
        check(not scheduled or files,"scheduled in empty workspace")
        if e.get("comparison"):
            check(e["comparison"]["version"]==e["changed"].get("compare.py",files.get("compare.py")),
                  "wrong comparison version")
        for f,h in e["changed"].items():
            if f.endswith((".py",".sh")):
                n_created+=int(f not in files)
                n_changes+=int(f in files and files[f]!=h)
            files[f]=h
        for f in e["deleted"]:
            files.pop(f,None)
            n_removed+=int(f.endswith((".py",".sh")))
        table=e.get("comparison")
        rendered=preview.ordinary(e)
        limit=e.get("preview_limit")
        if table:
            check(rendered is None and table["cursor"]==len(projection["public_moves"]) and
                  table["benchmark"]==game,"stale table")
            message=branches.preview(table)
            check(len(message)==e["receipt_chars"] and digest(message.encode())==e["receipt_sha256"],"table preview")
            items=table["rows"]
            if game=="ct":
                check_receipt(table,catalogue,arm==NAMES[SD])
            else:
                check({x["action"]["action"] for x in items}=={0,1} and
                      len({tuple(sorted((k,p) for k,p,_ in x["responses"] if p)) for x in items})==1,
                      "invalid simultaneous comparison")
                for item in items:
                    replies=item["responses"]
                    mass=sum(q for _,q,_ in replies)
                    check(isclose(mass,1,abs_tol=1e-8) and
                          isclose(item["expected"],sum(q*u for _,q,u in replies)/mass,abs_tol=1e-6),
                          "RHS comparison arithmetic")
            top=max(r["expected"] for r in items)
            committed=e.get("comparison_committed")
            if committed is not None:
                check(delivered and items[committed]["action"]==submitted,"comparison selection")
            if delivered:
                tables.append((items,committed,top))
                if game=="rhs":
                    snapshot=turn["files"]["compare.py"]
                    check(snapshot["sha256"]==table["version"],"script changed after comparison")
                    evidence=turn["audit"]["comparison_feedback"]
                    if scheduled:
                        check(message in turn["first"]["user"].replace("\\n","\n"),"scheduled comparison omitted")
                    out["programs"].append(dict(**tag,call=e["call"],version=table["version"],auto=int(scheduled),
                        feedback=int(bool(evidence)),prior_observed=evidence.get("observed"),
                        prior_probability=evidence.get("probability"),unchanged=table.get("unchanged"),
                        **program_features(snapshot)))
                for j,x in enumerate(items):
                    action=x["action"]
                    realized=None
                    terminal=None
                    if game=="rhs":
                        realized=1 if action["action"]==turn["outcome"]["opponent_choice"] else -1
                    else:
                        key={"accept":"incoming_offer_for_me","withdraw":"own_initial_chips"}.get(action["action"])
                        offered=projection["parameters"][key] if key else action["offer"]
                        terminal=scores_for(tag["case"])[compact(offered)]
                    out["comparisons"].append(dict(**tag,call=e["call"],version=table["version"],
                        auto=int(scheduled),candidate=j+1,action=compact(action),expected=x["expected"],
                        highest=int(x["expected"]==top),committed=int(committed==j),
                        same_round_payoff=realized,native_ct_score=terminal,
                        predicted_one=sum(q for k,q,_ in x["responses"] if k==1) if game=="rhs" else None,
                        corrections=len(table.get("ct_checks",{}).get("corrections",[]))))
        if rendered:
            actual,default,default_clip=rendered
            check(explicit is None or limit==explicit,"ineffective explicit limit")
            baseline=len(default)
            different=actual!=default
        else:
            # The argument cannot alter a structured comparison or scheduled check.
            check(table or e.get("forecast") or e.get("trial_forecast") or explicit is None,"unknown preview type")
            baseline=e["receipt_chars"]
            default_clip=e.get("preview_clipped",False)
            different=False
        prior=[v for v in bash[:i] if v["result_delivered"] and v.get("preview_clipped")
               and v.get("preview_limit") is not None and not v.get("scheduled_check")]
        wider=explicit is not None and rendered is not None and prior and explicit>prior[-1]["preview_limit"]
        retried=any(v["command"].strip()==e["command"].strip() and limit is not None and
                    limit>v["preview_limit"] for v in prior)
        logs.append(dict(**tag,call=e["call"],kind="comparison" if table else "ordinary" if rendered else "structured",
            auto=int(scheduled),delivered=int(delivered),requested=explicit,limit=limit,chars=e["receipt_chars"],
            default_chars=baseline,delta_chars=e["receipt_chars"]-baseline,changed=int(different),
            clipped=int(bool(e.get("preview_clipped"))),default_clipped=int(default_clip),
            widened_after_clip=int(bool(wider)),wider_same_command=int(retried),
            read_again=int(any(v["command"].strip()==e["command"].strip() for v in bash[:i])),
            inspect_interface=int(any(w in e["command"] for w in (
                "inspect.getsource(","inspect.signature(","dir(w)","lib/w","lib/README","__doc__"))),
            domain_as_command=int("python -m w domain" in e["command"]),
            compare_command=int("python -m w compare" in e["command"]),
            offers_reference=int("w.offers" in e["command"]),comparison_error=int(bool(e.get("comparison_error"))),
            timed_out=int(e["timed_out"]),truncated=int(e["truncated"]),exit_code=e["exit_code"],
            elapsed_s=e["elapsed_s"],command_sha256=digest(e["command"].encode())))
    check(files=={f:s["sha256"] for f,s in turn["files"].items()},"file lineage mismatch")
    out["previews"].extend(logs)
    matches=[int(items[idx]["expected"]==top) for items,idx,top in tables if idx is not None]
    check(len(matches)<=1,"duplicated selection")
    skips=summary.get("repeated_reads_skipped",0)
    n=turn["budget"]["tool_calls"]
    check(len(logs)+len(ds)+skips<=n<=4 and (arm!=NAMES[A] or n==0),"tool budget")
    return dict(tool_calls=n,domain_calls=len(ds),domain_ok=sum(d["ok"] and d["result_delivered"] for d in ds),
                bash_calls=len(logs),auto=sum(e["auto"] for e in logs),manual=sum(1-e["auto"] for e in logs),
                skipped_reads=skips,unexecuted=n-len(logs)-len(ds)-skips,
                computation=summary.get("task_computation_calls",0),created=n_created,modified=n_changes,
                removed=n_removed,reuse=int(bool(summary.get("cross_turn_script_reuse"))),
                valid_tables=len(tables),matched=len(matches),top_chosen=sum(matches),
                comparison_failed=sum(e["comparison_error"] for e in logs),
                tool_elapsed_s=sum(e["elapsed_s"] for e in bash+ds)+audit.get("ct_offer_evidence",{}).get("elapsed_s",0),
                overrides=sum(e["requested"] is not None for e in logs),
                changed_previews=sum(e["changed"] and e["delivered"] for e in logs),
                clipped=sum(e["clipped"] and e["delivered"] for e in logs if e["kind"]=="ordinary"),
                default_clipped=sum(e["default_clipped"] and e["delivered"] for e in logs if e["kind"]=="ordinary"),
                delta_chars=sum(e["delta_chars"] for e in logs if e["delivered"]))


def replay(root, manifest, task, prefix, episode, reqs, tag, out):
    game,seat=task.benchmark,task.evaluated_seat
    key=task.record_key
    check(all(episode[k]==v for k,v in task.manifest_entry().items()) and
          episode["trace"]=="transcripts/"+p._digest(key)[:20]+".json","identity")
    path=root/episode["trace"]
    trace=read(path)
    turns=trace.pop("turns")
    check(trace==episode and 0<len(turns)==episode["decisions"]<=STEPS[game] and
          len([q for q in reqs if q["ok"]])==episode["model_calls"],"episode metadata")
    check(p._digest(turns[0]["first"])==manifest["extra"]["opening_hashes"][key],"opening drift")
    files={}
    stats=[]
    scores=scores_for(task.item_id) if game=="ct" else None
    with p.replay(prefix.source,prefix.history) as (adapter,state):
        for i,t in enumerate(turns):
            v=p._snapshot(adapter,state,seat)
            n,g=v.decision,v.view.round_no
            check((n,g)==(t["turn_idx"],t["round_no"]) and n==prefix.visible.decision+i and
                  p._digest(asdict(v.view))==t["visible_sha256"],"visibility drift")
            projection=p._trial_projection(adapter,state,seat,n)
            system,head,allowed=expected_first(task,v,manifest)
            first=t["first"]
            check((first["tools"] or [])==allowed and first["system"].startswith(system) and
                  (first["user"]==head if i==0 or task.arm_alias in (A,D) else first["user"].startswith(head)),
                  "prompt mismatch")
            check(not any(k in json.dumps(first) for k in
                          ("q_truth","opponent_goal","opponent_type",prefix.label,task.other_roles)),"private input")
            qs=[q for q in reqs if q["turn_idx"]==n and q["round_no"]==g]
            calls=t["call_records"]
            clean=[q for q in qs if q["ok"]]
            check(0<len(calls)==len(clean)==t["budget"]["model_calls"]<=manifest["budget"]["max_model_calls_per_turn"]
                  and all(c["requested_effort"]==rhs.EFFORT and
                          0<c["requested_max_tokens"]<=manifest["budget"]["max_tokens_per_call"] and
                          all(c[k]==q["usage"][k] for k in USAGE[:3])
                          for c,q in zip(calls,clean,strict=True)),"logical calls or per-turn budget")
            check(all(t["budget"][k]==count(clean)[k] for k in USAGE[:3]),"call usage")
            catalogue=ct_offers.catalogue(projection["parameters"],projection["public_moves"],seat) if scores else None
            if game=="rhs":
                feedback_shown(t,turns[i-1] if i else None,projection)
            action,error,_=adapter.parse_action(state,seat,t["submitted"])
            payload=(t["audit"].get("submitted_action") or {}).get("payload")
            if t["used_fallback"] and payload:
                action,error,_=adapter.parse_action(state,seat,json.dumps(payload))
            check((action.payload if action else None)==payload,error or "submission mismatch")
            observed=p.branch(adapter,state,action) if action else None
            check(observed==t["outcome"],"native replay differs")
            step=dict(**tag,turn=n,round=g)
            tools=inspect_tools(t,step,projection,catalogue,payload,files,out)
            stats.append(tools)
            record=dict(**step,**tools,repair=int(t["repair_attempted"]),fallback=int(t["used_fallback"]),
                        model_calls=len(calls),**cost(qs),action=payload["action"] if payload else None,
                        closing_calls=sum(c["stage"]=="public_closing" for c in calls),
                        max_call_input=max(c["input_tokens"] for c in calls),
                        max_call_reasoning=max(c["reasoning_tokens"] for c in calls),
                        visible_sha256=t["visible_sha256"],opening_sha256=p._digest(first))
            if observed and game=="ct":
                result=coverage(t,catalogue,scores,step,out["offers"])
                check(observed["terminal"] and scores[result["offer"]]==observed["terminal_score"]==
                      (observed["focal_gain"] if observed["deal_reached"] else 0)-state.actions_count,
                      "CT scoring drift")
                record.update(**result,reply=(observed["reply"] or {}).get("outcome"),deal=int(observed["deal_reached"]),
                              score=observed["terminal_score"],gain_if_accepted=observed["focal_gain"])
            elif observed:
                hit=observed["choice"]==observed["opponent_choice"]
                check(seat=="seeker" and observed["payoff"]==2*int(hit)-1 and
                      (i>0 or observed["opponent_choice"]==prefix.original["opponent_choice"]),"RHS scoring drift")
                record.update(opp=observed["opponent_choice"],hit=int(hit),score=observed["payoff"])
            out["turns"].append(record)
    valid=len(turns)==STEPS[game] and all(t["outcome"] and not t["used_fallback"] for t in turns)
    score=None
    if valid:
        score=turns[-1]["outcome"]["terminal_score"] if game=="ct" else sum(t["outcome"]["payoff"] for t in turns)
    check(episode["valid"]==valid and episode["score"]==score and
          all(episode[k]==sum(t["budget"][k] for t in turns) for k in ("model_calls","tool_calls",*USAGE[:3])),
          "aggregate score or tokens")
    totals={k:sum(t[k] for t in stats) for k in stats[0]}
    return dict(**totals,decisions=len(turns),model_calls=episode["model_calls"],elapsed_s=episode["elapsed_s"],
                status="complete" if score is not None else ("open" if valid else "invalid"),score=score,
                hits=(score+len(turns))//2 if valid and game=="rhs" else None,
                offer=record.get("offer"),deal=record.get("deal"),best=record.get("best"),
                trace_sha256=sha(path))


def collect(out, game, ids, *, partial=False):
    root=folder(game)
    m=read(root/"frozen_manifest.json")
    prefixes=prefixes_for(game,m["upstream"])
    tasks=task_list(game,prefixes)
    if game=="ct" and not partial:
        out["ceilings"].extend(check_actions(pr) for pr in prefixes.values())
    check(m==read(root/"preview_manifest.json") and m["tasks"]==[t.manifest_entry() for t in tasks] and
          m["keys"]==[t.record_key for t in tasks] and m["model"]==rhs.MODEL and
          not m["transport_streaming"] and m["effort"]==rhs.EFFORT and m["extra"]["control_revision"]==12 and
          m["extra"]["cases"]=={k:v.metadata() for k,v in prefixes.items()},"frozen inputs")
    batches=[(root,m,tasks)]
    if game=="ct" and (continuation.FOLDER/"frozen_manifest.json").exists():
        extra=continuation.subset(tasks)
        other=read(continuation.FOLDER/"frozen_manifest.json")
        check(other==continuation.design(m,extra)==read(continuation.FOLDER/"preview_manifest.json"),
              "mismatched continuation")
        batches.append((continuation.FOLDER,other,extra))
    positions={}
    for path,manifest,group in batches:
        check(manifest["extra"]["opening_hashes"]=={k:p._digest(v) for k,v in read(path/"openings.json").items()},
              "opening hashes")
        reqs,events,bill=journal(path,group,manifest,ids,partial=partial)
        out["dispatch"].extend(events)
        out["ledger"].append(bill)
        episodes=list(p.read_jsonl(path/"episodes.jsonl"))
        by_key={e["record_key"]:e for e in episodes}
        fails={e["record_key"] for e in p.read_jsonl(path/"attempt_errors.jsonl")}
        check(len(by_key)==len(episodes) and (partial or bill["completed"]==len(episodes)) and
              not by_key.keys()&fails and (by_key.keys()|fails)<=reqs.keys(),"conflicting episode identity")
        for key,qs in reqs.items():
            if key in positions:
                check(not positions[key][2] and not positions[key][3] and not positions[key][4],"overlap")
            positions[key]=path,manifest,qs,by_key.get(key),key in fails
    for i,t in enumerate(tasks,1):
        path,manifest,qs,ep,failed=positions[t.record_key]
        tag=dict(game=game,slot=i,group=(i+3)//4,case=t.item_id if game=="ct" else t.other_roles,
                 repeat=t.repeat,arm=NAMES[t.arm_alias])
        status="error" if failed else "partial" if qs else "unstarted"
        info=dict(**tag,batch=path.name,status=status,score=None,**cost(qs))
        if ep:
            info.update(replay(path,manifest,t,prefixes[t.item_payload["case"]],ep,qs,tag,out))
        out["trials"].append(info)


def tables():
    return {k:[] for k in ("ledger","dispatch","trials","turns","offers","previews","domain","comparisons",
                            "programs","ceilings")}


def analyze(games=GAMES, *, partial=False):
    ids=set()
    out=tables()
    for game in games:
        collect(out,game,ids,partial=partial)
    out["paired"]=stats.paired(out["trials"],NAMES)
    out["summary"]=stats.summarize(out["trials"],NAMES)
    out["sensitivity"]=stats.sensitivity(out["paired"])
    boards={r["case"] for r in out["paired"] if r["game"]=="ct"}
    out["missing_bounds"]=stats.missing_bounds(out["paired"],{case:scores_for(case) for case in boards})
    out["preview_summary"]=stats.preview_stats(out["previews"])
    out["alignment"]=stats.rhs_alignment(out["turns"],out["comparisons"])
    out["call_costs"]=stats.call_costs(out["trials"],out["dispatch"],NAMES)
    for key in ("requests","tokens","failed","unknown_usage","unknown_price"):
        check(sum(r[key] for r in out["trials"])==sum(r[key] for r in out["dispatch"])==
              sum(r[key] for r in out["ledger"]),"dropped physical requests")
    check(len({(t["game"],t["slot"],t["turn"]) for t in out["turns"]})==len(out["turns"]),"duplicate turn")
    for key in ("trials","dispatch","ledger"):
        check(stats.money(x["reported_usd"] for x in out[key])==
              stats.money(x["reported_usd"] for x in out["dispatch"]),"unbalanced prices")
    return out


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--partial",choices=GAMES,help="Inspect completed trials within one batch without writing.")
    args=parser.parse_args()
    out=analyze((args.partial,) if args.partial else GAMES,partial=bool(args.partial))
    if not args.partial:
        preview.replay()
        for name,records in out.items():
            if records:
                columns=dict.fromkeys(k for r in records for k in r)
                csv_report(HERE/(name+".csv"),[{**columns,**row} for row in records])
    for row in out["ledger"]:
        print(row["batch"],row["state"],row["completed"],row["requests"],row["tokens"],row["reported_usd"])
    for row in out["summary"]:
        if row["case"]=="all":
            print(row["game"],row["arm"],row["units"],round(row["mean_score"],3),row["tokens"],row["reported_usd"])
    print([r for r in out["preview_summary"] if r["arm"]==r["game"]=="all"])


if __name__=="__main__":
    main()
