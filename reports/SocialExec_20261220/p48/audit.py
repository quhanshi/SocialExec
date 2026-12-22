"""Check P48 input equality, enumerate all possible CT outcomes and reconcile all four journals."""
from copy import deepcopy
from itertools import product
from collections import Counter
import json

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p41.verify import sources
from reports.SocialExec_20261220.p46.audit import count, USAGE
from reports.SocialExec_20261220.p47.reach import execute
from .run import HERE, ROOT, ORDER, A, V, LABEL, STEPS, CAP, base, check, read, sha256_file, history, p, folder


def compact(offer):
    return json.dumps(offer,separators=(",",":"))


def enumerate_moves(prefix):
    candidates = []
    with p.replay(prefix.source,prefix.history) as (adapter, state):
        view = adapter.seat_view(state,"P0")
        check(view==prefix.visible.view, "seat drift")
        c=view.extra_visible
        for h in product(*(range(x+1) for x in c["total_chip_pool"])):
            vec=list(h)
            if vec==c["incoming_offer_for_me"]:
                payload=dict(action="accept")
            elif vec==c["own_initial_chips"]:
                payload=dict(action="withdraw")
            else:
                payload=dict(action="propose",offer=vec)
            replica=deepcopy(state)
            branch=execute(adapter,replica,payload)
            check(branch["terminal"] and branch["action"]["offer_for_actor"]==vec, "nonterminal or wrong holding")
            gain=branch["focal_gain"] if branch["deal_reached"] else 0
            check(branch["terminal_score"]==gain-replica.actions_count,"incorrect native fees")
            candidates.append(dict(offer=compact(vec), action=payload["action"], response=(branch["reply"] or {}).get("outcome"),
                                   own_gain_if_deal=branch["focal_gain"], deal=int(branch["deal_reached"]),
                                   fees=replica.actions_count, score=int(branch["terminal_score"])))
    check(len({r["offer"] for r in candidates})==len(candidates)==108, "enumeration")
    return candidates


def verify(i, history_ref, digests, ids, known):
    root=folder(i)
    m=read(root/"frozen_manifest.json")
    status=read(root/"progress.json")
    check(status["state"] in ("completed","paused","incomplete") and not status["active"],"running")
    check(m==read(root/"preview_manifest.json") and not m["transport_streaming"]
          and m["model"]==base.MODEL and m["effort"]==base.EFFORT and m["extra"]["p48_slot"]==i and
          m["extra"]["p47_digests"]==digests and all(m["budget"][k]==v for k,v in STEPS.items()), "manifest")
    task,=m["tasks"]
    arm=ORDER[i-1]
    check(task["arm_alias"]==arm and task["case"]==LABEL and task["repeat"]==(i-1)//2 and
          task["evaluated_seat"]=="P0" and task["other_roles"]=="ToM0" and task["env_seed"]==28,"condition")
    check(m["extra"]["limits"]==dict(**base.LIMITS,max_requests=CAP)
          and status["token_budget"]==base.LIMITS["max_tokens"] and
          float(status["balance"]["limit"])==float(base.LIMITS["max_balance_drop"]),"per-decision caps")
    prefix=p.load_prefix(LABEL,ROOT/"runs",m["upstream"],prior_views=True)
    check(prefix.metadata()==m["extra"]["cases"][LABEL] and prefix.history==history_ref,"wrong prefix")
    opening=read(root/"opening.json")
    system, messages = p.SEATS["ct"]().render_turn_prompt(prefix.visible,"P0")
    check(opening["user"]==messages[0]["content"] and p._digest(opening)==m["extra"]["opening_sha256"], "user input")
    if arm==A:
        check(opening["system"]==system and not opening["tools"],"text start")
    else:
        check(opening["system"].startswith(system) and [t["name"] for t in opening["tools"]]==["bash"]
              and m["shell_workspaces"][task["arm"]]["revision"]==8,"workspace start")
    reqs=list(p.read_jsonl(root/"requests.jsonl"))
    for q in reqs:
        check(q["record_key"]==task["record_key"] and q["turn_idx"]==2 and q["round_no"]==3
              and q["model"]==base.MODEL,"misassigned request")
        if q.get("request_id"):
            check(q["request_id"] not in ids,"reused request")
            ids.add(q["request_id"])
        else:
            check(not q["ok"],"unknown ID")
    totals=count(reqs)
    check(all(totals[k]==status["usage"][k] for k in (*USAGE,"requests","uncached_input_tokens","unknown_usage")) and
          totals["failed"]==status["usage"]["failed_requests"] and len(reqs)<=CAP and
          count(reqs[:-1])["tokens"]<base.LIMITS["max_tokens"],"physical usage")
    ledger=dict(slot=i,arm=arm,run_state=status["state"],start=status["started_at"],stop=status["stop_reason"],
                source_count=sources(root,m,snapshot=True),manifest_sha256=sha256_file(root/"frozen_manifest.json"),
                requests_sha256=sha256_file(root/"requests.jsonl"),**totals)
    record=dict(slot=i,sample=task["repeat"]+1,arm=arm,status=status["state"],score=None,offer=None,
                action=None,response=None,deal=None,tools=None,tables=None,matched=None,elapsed_s=None,
                trace_sha256=None,**totals)
    episodes=list(p.read_jsonl(root/"episodes.jsonl"))
    if status["state"]=="completed":
        rec,=episodes
        check(all(rec[k]==v for k,v in task.items()) and rec["trace"]=="transcripts/"+p._digest(rec["record_key"])[:20]+".json",
              "trace path")
        tr=read(root/rec["trace"])
        t,=tr["turns"]
        check(all(tr[k]==v for k,v in task.items()) and tr["outcome"]==rec["outcome"]
              and not t["used_fallback"] and not t["audit"].get("program_submitted"),"native submission")
        clean=count([q for q in reqs if q["ok"]])
        check(all(clean[k]==rec[k]==t["budget"][k] for k in USAGE[:3]) and
              clean["requests"]==rec["model_calls"]==len(t["call_records"])<=5 and
              rec["tool_calls"]<= (4 if arm==V else 0) and all(c["requested_effort"]==base.EFFORT and
              0<c["requested_max_tokens"]<=32768 for c in t["call_records"]), "logical accounting")
        tools=t["audit"].get("bash_audit",[])
        check(len(tools)==rec["tool_calls"] and not any(e.get("scheduled_check") for e in tools),
              "no private history")
        record.update(tools=len(tools),tables=sum("comparison" in e for e in tools),
                      matched=sum(e.get("comparison_committed") is not None for e in tools),
                      elapsed_s=rec["elapsed_s"],trace_sha256=sha256_file(root/rec["trace"]))
        if rec["parse_failed"]:
            check(rec["outcome"] is None,"invalid outside primary")
            record.update(status="invalid")
        else:
            with p.replay(prefix.source,prefix.history) as (adapter,state):
                out=execute(adapter,state,t["audit"]["submitted_action"]["payload"])
            key=compact(out["action"]["offer_for_actor"])
            check(out==rec["outcome"] and out["terminal"] and out["terminal_score"]==known[key]["score"],
                  "replay mismatch")
            option=known[key]
            record.update(status="complete",score=option["score"],offer=key,action=option["action"],
                          response=option["response"],deal=option["deal"])
    return opening,record,ledger


def main():
    shared,digests=history()
    m=read(folder(1)/"frozen_manifest.json")
    prefix=p.load_prefix(LABEL,ROOT/"runs",m["upstream"],prior_views=True)
    moves=enumerate_moves(prefix)
    known={r["offer"]:r for r in moves}
    ledger,decisions,ids,openings=[],[],set(),{}
    for i,arm in enumerate(ORDER,1):
        opening,rec,log=verify(i,shared,digests,ids,known)
        check(openings.setdefault(arm,opening)==opening, "repeat drift")
        ledger.append(log)
        decisions.append(rec)
    check(openings[A]["user"]==openings[V]["user"] and all(x["start"]<y["start"] for x,y in zip(ledger,ledger[1:])),
          "unequal views or dispatch order")
    pairs=[]
    for j in (1,2):
        arms={r["arm"]:r for r in decisions if r["sample"]==j}
        a,v=arms[A],arms[V]
        complete=a["status"]==v["status"]=="complete"
        pairs.append(dict(sample=j,base=a["score"],v45=v["score"],paired=int(complete),
                          delta=v["score"]-a["score"] if complete else None,
                          base_tokens=a["tokens"],v45_tokens=v["tokens"]))
    csv_report(HERE/"actions.csv",moves)
    csv_report(HERE/"decisions.csv",decisions)
    csv_report(HERE/"ledgers.csv",ledger)
    csv_report(HERE/"pairs.csv",pairs)
    with (HERE/"inputs.json").open("w",encoding="utf8",newline="\n") as f:
        json.dump(dict(shared_user=openings[A]["user"],systems={a:o["system"] for a,o in openings.items()},
                       tools={a:o["tools"] for a,o in openings.items()}),f,ensure_ascii=False,indent=2)
        f.write("\n")
    print(Counter(r["score"] for r in moves))
    print(pairs)


if __name__=="__main__":
    main()
