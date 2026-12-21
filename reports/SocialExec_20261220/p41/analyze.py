"""Reconcile unfiltered usage, completion, workspace reuse and verified native results for P41."""
import argparse
from collections import Counter, defaultdict
import json

from reports.SocialExec_20261220.audit import csv_report
from .run import CASES, ARMS, TEXT, OLD, NEW, HERE, base, check, read, folder, p, sha
from .verify import sources

METRICS=("decisions","valid","invalid","model_calls","first_tokens","later_tokens","input_tokens","cached",
         "uncached","unknown_cache","output_tokens","reasoning_tokens","tool_reply_tokens","final_reply_tokens",
         "partial_tokens","tokens","unpriced","repair","length_stops","tool_calls","manual","automatic",
         "display","computation","script_execution","clipped","errors","tracebacks","registered","reused",
         "trial","feedback","resolved","correct","bash_s","latency_s")


def bill(t,requests):
    check(len(t["call_records"])==len(requests)==t["budget"]["model_calls"],"request count")
    out=Counter()
    for i,(req,c) in enumerate(zip(requests,t["call_records"],strict=True)):
        u=req["usage"]
        check(req["ok"] and req["turn_idx"]==t["turn_idx"] and req["round_no"]==t["round_no"],"decision scope")
        check(all(c[k]==u[k] for k in ("input_tokens","output_tokens","reasoning_tokens")),"request usage")
        cached=u.get("cached_input_tokens")
        if cached is None:
            out["unknown_cache"]+=u["input_tokens"]
        else:
            check(0<=cached<=u["input_tokens"],"cache")
            out.update(cached=cached,uncached=u["input_tokens"]-cached)
        end=c["finish_reason"]
        bucket={"tool_calls":"tool_reply_tokens","stop":"final_reply_tokens","length":"partial_tokens"}[end]
        out[bucket]+=u["output_tokens"]-u["reasoning_tokens"]
        total=u["input_tokens"]+u["output_tokens"]
        out["first_tokens" if not i else "later_tokens"]+=total
        out.update(tokens=total,model_calls=1,length_stops=int(end=="length"),
                   input_tokens=u["input_tokens"],output_tokens=u["output_tokens"],
                   reasoning_tokens=u["reasoning_tokens"],unpriced=int(req.get("cost_usd") is None),
                   latency_s=req.get("latency_s") or 0)
    check(all(out[k]==t["budget"][k] for k in ("input_tokens","output_tokens","reasoning_tokens","model_calls")),
          "budget totals")
    return out


def move(game,entry):
    if not entry:
        return None
    if game=="hanabi":
        return json.dumps(entry["move"],separators=(",",":"),sort_keys=True)
    return entry["outcome"]+" "+json.dumps(entry["offer_for_actor"],separators=(",",":"))


def record(name,trace,t,previous,requests):
    game=trace["benchmark"]
    result=t["outcome"] or {}
    action,reply=result.get("action"),result.get("reply")
    target=(reply["outcome"] if game=="ct" else reply["move"]["action_type"]) if reply else None
    usage=bill(t,requests)
    a=t["audit"]
    items=a.get("bash_audit",[])
    kinds=a.get("bash_summary",{})
    check(len(items)==t["budget"]["tool_calls"],"tool count")
    auto=[e for e in items if e.get("scheduled_check")]
    check(len(kinds.get("classifications",[]))==len(items)-len(auto),"manual classifications")
    f=a.get("forecast") or {}
    if f:
        check(f["cursor"]==t["round_no"]-1 and f["version"]==t["files"]["auto.py"]["sha256"]
              and f["value"]==f["candidates"][f["primary"]]["value"]
              and any(e.get("forecast_committed") and e["result_delivered"] and e["forecast"]==f
                      for e in items),"unverified forecast")
    prev=(previous["audit"].get("forecast") or {}) if previous else {}
    reused=any(e.get("result_delivered") and prev and
               (e.get("forecast") or {}).get("version")==prev["version"] for e in auto)
    feedback=a.get("forecast_feedback") or {}
    if feedback:
        prior=previous["outcome"]["reply"]
        check(feedback["version"]==prev["version"] and feedback["prediction"]==prev["value"]
              and feedback["turn"]==previous["turn_idx"] and
              feedback["observed"]==(prior["outcome"] if game=="ct" else prior["move"]["action_type"]),
              "feedback was not the revealed prior move")
    usage.update(decisions=1,valid=int(bool(action)),invalid=int(not action),repair=int(t["repair_attempted"]),
                 tool_calls=len(items),manual=len(items)-len(auto),automatic=len(auto),registered=int(bool(f)),
                 display=kinds.get("print_history_only_calls",0),computation=kinds.get("task_computation_calls",0),
                 script_execution=kinds.get("script_execution_calls",0),clipped=sum(bool(e.get("preview_clipped")) for e in items),
                 trial=int(bool(a.get("trial_forecast"))),reused=int(reused),feedback=int(bool(feedback)),
                 resolved=int(bool(f and target)),correct=int(bool(f and target and f["value"]==target)),
                 errors=sum(e["exit_code"]!=0 or bool(e["warning"]) or e["timed_out"] for e in items),
                 tracebacks=sum("Traceback (most recent call last)" in e["stderr"] for e in items),
                 bash_s=sum(e["elapsed_s"] for e in items))
    check(trace["arm_alias"]!=TEXT or not items,"text access")
    return dict(case=name,game=game,arm=trace["arm_alias"],turn=t["round_no"],decision=t["turn_idx"],
                view=t["visible_sha256"],error=t["error_category"],action=move(game,action),reply=move(game,reply),
                target=target,primary=f.get("primary"),prediction=f.get("value"),terminal=result.get("terminal"),
                score=result.get("terminal_score"),deal=result.get("deal_reached"),
                focal_points=result.get("focal_points"),partner_points=result.get("partner_points"),
                life_delta=result.get("life_delta"),critical=result.get("critical_discards"),
                info_delta=result.get("info_delta"),focal_miss=result.get("focal_miss"),
                partner_miss=result.get("partner_miss"),armed=t["armed"],
                **{k:usage[k] for k in METRICS})


def sum_fields(rows):
    return {k:round(sum(x[k] for x in rows),4) for k in METRICS}


def window(rows,seconds):
    first,last=rows[0],rows[-1]
    result=sum_fields(rows)
    result.update(case=first["case"],game=first["game"],arm=first["arm"],elapsed_s=seconds,
                  tokens_per_decision=round(result["tokens"]/len(rows),1),opening_cost=first["tokens"],
                  terminal=last["terminal"],score=last["score"],deal=last["deal"])
    if first["game"]=="hanabi":
        for key in ("focal_points","partner_points","focal_miss","partner_miss","life_delta","info_delta","critical"):
            result[key]=sum((x[key] or 0) for x in rows if x["valid"]) if result["valid"] else None
        result["points"]=(result["focal_points"]+result["partner_points"]) if result["valid"] else None
    return result


def inspect(name,*,root=None,dest=HERE):
    root=root or folder(name)
    m=read(root/"frozen_manifest.json")
    verified=read(root/"verified.json")
    for k,file in (("manifest","frozen_manifest.json"),("requests","requests.jsonl"),("episodes","episodes.jsonl")):
        check(verified[k+"_sha256"]==sha(root/file),"unverified "+file)
    check(sources(root,m)==verified["hashes"] and m==read(root/"preview_manifest.json"),"file integrity")
    hashes={x["key"]:x["trace_sha256"] for x in verified["runs"]}
    progress=read(root/"progress.json")
    usage=progress["usage"]
    check(progress["state"]=="completed" and not progress["retries"] and not usage["failed_requests"],
          "inspect retries separately")
    requests=defaultdict(list)
    ids=set()
    for q in p.read_jsonl(root/"requests.jsonl"):
        check(q["request_id"] not in ids and q["model"]==m["model"],"request identity")
        ids.add(q["request_id"])
        requests[q["record_key"],q["turn_idx"]].append(q)
    check(len(ids)==usage["requests"]<=base.MAX_REQUESTS,"physical requests")
    turns,windows,tools=[],[],[]
    for row in p.read_jsonl(root/"episodes.jsonl"):
        key=row["record_key"]
        f=root/row["trace"]
        check(sha(f)==hashes.pop(key),"transcript hash")
        trace=read(f)
        prev=None
        block=[]
        for t in trace["turns"]:
            block.append(record(name,trace,t,prev,requests.pop((key,t["turn_idx"]))))
            prev=t
            a=t["audit"]
            kinds=iter(a.get("bash_summary",{}).get("classifications",[]))
            for e in a.get("bash_audit",[]):
                tools.append(dict(case=name,arm=trace["arm_alias"],turn=t["round_no"],call=e["call"],
                                  kind="scheduled" if e.get("scheduled_check") else next(kinds),
                                  automatic=int(bool(e.get("scheduled_check"))),exit=e["exit_code"],
                                  warning=e["warning"],delivered=int(bool(e["result_delivered"])),
                                  changed=" ".join(e["changed"]),trial=e.get("trial_event"),
                                  forecast=(e.get("forecast") or e.get("trial_forecast") or {}).get("value"),
                                  clipped=e.get("preview_clipped"),stdout_chars=len(e["stdout"]),
                                  traceback="Traceback (most recent call last)" in e["stderr"],
                                  head=e["command"].replace("\n"," ")[:128]))
        w=window(block,row["elapsed_s"])
        check(all(w[k]==trace[k] for k in ("model_calls","tool_calls","input_tokens","output_tokens",
                                           "reasoning_tokens","decisions")),"window totals")
        turns.extend(block)
        windows.append(w)
    check(not hashes and not requests and len(windows)==3,"coverage")
    total=sum_fields(turns)
    check(total["model_calls"]==usage["requests"] and total["unpriced"]==usage["unpriced_requests"]
          and all(total[k]==usage[k] for k in ("input_tokens","output_tokens","reasoning_tokens"))
          and total["cached"]==usage["cached_input_tokens"],"ledger")
    check(len(tools)==total["tool_calls"],"missing executions")
    summary=dict(name=name,manifest_sha256=verified["manifest_sha256"],n_hashes=verified["hashes"],**total,
                 elapsed_s=round(sum(w["elapsed_s"] for w in windows),3),windows=windows)
    out=dest/name
    out.mkdir(exist_ok=True)
    csv_report(out/"turns.csv",turns)
    p.save_snapshot(out/"summary.json",summary)
    print(name,[(w["arm"],w["valid"],w.get("points",w["score"]),w["tokens"],w["model_calls"]) for w in windows])
    return summary,turns,tools,ids


def compare(game,windows,turns):
    labels={w["case"] for w in windows}
    out={}
    for arm in ARMS:
        rows=[w for w in windows if w["arm"]==arm]
        check(len(rows)==len(labels) and {x["case"] for x in rows}==labels,"unpaired window")
        r=out[arm]=sum_fields(rows)
        r.update(windows=len(rows),elapsed_s=round(sum(x["elapsed_s"] for x in rows),3),
                 opening_cost=sum(x["opening_cost"] for x in rows),
                 tokens_per_decision=round(r["tokens"]/r["decisions"],2),
                 complete=sum(not x["invalid"] and (x["terminal"] if game=="ct" else True) for x in rows))
        if game=="ct":
            r.update(settled=sum(x["score"] is not None for x in rows),
                     deals=sum(bool(x["deal"]) for x in rows),
                     net=sum(x["score"] for x in rows) if r["complete"]==len(rows) else None)
        else:
            for k in ("points","life_delta","critical","info_delta","focal_miss","partner_miss"):
                r[k]=sum(x[k] for x in rows) if r["complete"]==len(rows) else None
    both=out[OLD],out[NEW]
    done=all(w["complete"]==len(labels) for w in both)
    a,b=both
    valid=done and all(w["complete"]==len(labels) for w in out.values())
    outcome=None
    if done:
        outcome=(b["net"]>=a["net"] if game=="ct" else
                 b["points"]>=a["points"] and b["life_delta"]>=a["life_delta"] and b["critical"]<=a["critical"])
    paired={arm:{(x["case"],x["turn"]):x for x in turns if x["arm"]==arm} for arm in (OLD,NEW)}
    common=paired[OLD].keys() & paired[NEW].keys()
    same=[k for k in common if paired[OLD][k]["view"]==paired[NEW][k]["view"]]
    ok=[k for k in same if all(paired[arm][k]["valid"] for arm in (OLD,NEW))]
    delta=round((b["tokens"]/a["tokens"]-1)*100,2)
    return dict(totals=out,opening_pairs=len(labels),same_views=len(same),valid_same_views=len(ok),
                same_actions=sum(paired[OLD][k]["action"]==paired[NEW][k]["action"] for k in ok),
                token_change_pct=delta,complete_workspace_pair=done,complete_all=valid,
                quality_preserved=outcome,screen_pass=bool(outcome and delta<0) if valid else None)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case",choices=CASES)
    args=parser.parse_args()
    if args.case:
        inspect(args.case)
        return
    batches,windows,turns,tools,ids=[],[],[],[],set()
    for name in CASES:
        s,t,e,q=inspect(name)
        check(not ids&q,"duplicate request")
        ids.update(q)
        windows.extend(s.pop("windows"))
        batches.append(s)
        turns.extend(t)
        tools.extend(e)
    summary={g:compare(g,[w for w in windows if w["game"]==g],[r for r in turns if r["game"]==g])
             for g in ("ct","hanabi")}
    summary.update(batches=batches,total=sum_fields(turns))
    for filename,items in (("windows",windows),("turns",turns),("batches",batches),("tools",tools)):
        if items:
            fields=dict.fromkeys(k for x in items for k in x)
            csv_report(HERE/(filename+".csv"),[fields|x for x in items])
    p.save_snapshot(HERE/"summary.json",summary)
    print("all",len(ids),"requests",summary["total"]["tokens"],"tokens")


if __name__=="__main__":
    main()
