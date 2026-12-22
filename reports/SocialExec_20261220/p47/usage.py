"""Separate request budgets from tool activity observed on complete decision boundaries."""
from collections import Counter
from reports.SocialExec_20261220.audit import csv_report
from .audit import count, verify, USAGE
from .run import native, folder, p
from .select import HERE, A, V, frozen, check


def inspect():
    ids = set()
    attempts, tools = [], []
    for row in frozen():
        for task in native.planned(row):
            r,_,events,turns,_ = verify(row,task,ids)
            common = dict(slot=r["slot"], item=r["item"], arm=r["arm"], status=r["status"])
            requests = list(p.read_jsonl(folder(row,task)/"requests.jsonl"))
            successful = Counter()
            total = 0
            for i, q in enumerate(requests,1):
                t = q["turn_idx"]
                u = count([q])
                total += u["tokens"]
                stage = "failed" if not q["ok"] else "no_completed_decision"
                if q["ok"] and t <= len(turns):
                    call = turns[t-1]["call_records"][successful[t]]
                    check(all(u[k] == call[k] for k in USAGE[:3]), "per-call drift")
                    stage = call["stage"]
                if q["ok"]:
                    successful[t] += 1
                attempts.append(dict(**common, request=i, decision=t, global_step=q["round_no"], stage=stage,
                                     known_cumulative=total, **u))
            check(total==r["tokens"], "request cost")
            for turn in turns:
                audit = turn["audit"]
                entries = audit.get("bash_audit",[])
                labels = iter(audit.get("bash_summary",{}).get("classifications",[]))
                check(len(entries) == turn["budget"]["tool_calls"], "tool accounting")
                for e in entries:
                    label = "scheduled" if e.get("scheduled_check") else next(labels)
                    if e.get("comparison"):
                        for option in e["comparison"]["rows"]:
                            resp = option["responses"]
                            check(abs(sum(p0 for _,p0,_ in resp)-1)<1e-7 and
                                  abs(sum(p0*v for _,p0,v in resp)-option["expected"])<1e-6, "branch math")
                    tools.append(dict(**common, decision=turn["turn_idx"], call=e["call"],
                                      classification=label, code_exit=e["exit_code"],
                                      clipped=int(bool(e.get("preview_clipped"))),
                                      receipt_delivered=int(bool(e["result_delivered"])),
                                      valid_table=int("comparison" in e),
                                      choice_matched=int(e.get("comparison_committed") is not None),
                                      comparison_error=e.get("comparison_error",""),elapsed_s=e["elapsed_s"]))
                check(next(labels,None) is None,"unmatched tool report")
    summary = []
    for arm in (A,V):
        req = [x for x in attempts if x["arm"]==arm]
        entries = [x for x in tools if x["arm"]==arm]
        labels = Counter(x["classification"] for x in entries)
        counts = {k:sum(x[k] for x in req) for k in ("requests","failed","unknown_usage",*USAGE,
                                                        "uncached_input_tokens","tokens","latency_s")}
        summary.append(dict(arm=arm,**counts, verified_tools=len(entries), display=labels["print_history_only"],
                            calculation=labels["task_computation"], errors=labels["error_only"],
                            clipped=sum(x["clipped"] for x in entries), valid_tables=sum(x["valid_table"] for x in entries),
                            matched=sum(x["choice_matched"] for x in entries),
                            requests_outside_saved_turns=sum(x["stage"]=="no_completed_decision" for x in req)))
    return attempts,tools,summary


if __name__=="__main__":
    attempts,tools,summary = inspect()
    csv_report(HERE/"requests.csv",attempts)
    csv_report(HERE/"tools.csv",tools)
    csv_report(HERE/"usage.csv",summary)
    print(summary)
