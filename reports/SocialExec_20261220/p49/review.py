"""Audit CT choices after the same public counteroffer. No guest execution or new calls."""
import json

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p48 import run as fixed
from reports.SocialExec_20261220.p48.audit import compact
from reports.SocialExec_20261220.p48.candidates import analyze
from reports.SocialExec_20261220.p48.sensitivity import compare
from socialrsi.workspace.branches import render
from .run import HERE, jobs, p, check, read, sha256_file, V


def trace_tables(turns, slot, record):
    """Distinguish receipt delivery, code identity, and unchanged response assumptions."""
    first = None
    for turn in turns:
        audit = turn["audit"]
        for e in audit.get("bash_audit", []):
            table = e.get("comparison")
            if not table:
                continue
            check(e["result_delivered"] and table["cursor"] == turn["round_no"]-1, "receipt")
            if turn["turn_idx"] == 1:
                first = table
            after = first if turn["turn_idx"] == 2 else None
            same_version = int(after["version"] == table["version"]) if after else None
            same_rows = int(after["rows"] == table["rows"]) if after else None
            if e.get("scheduled_check"):
                feedback = audit["comparison_feedback"]
                check(same_version and feedback["version"] == after["version"] and
                      feedback["observed"] == "propose" and feedback["action"] == turns[0]["audit"]["submitted_action"]["payload"],
                      "automatic check not linked to initial counteroffer")
            yield dict(slot=slot, sample=record["sample"], decision=turn["turn_idx"], call=e["call"],
                       auto=int(bool(e.get("scheduled_check"))), version=table["version"],
                       cursor=table["cursor"], code_same_as_first=same_version, rows_same_as_first=same_rows,
                       rows=len(table["rows"]), unchanged_reported=table.get("unchanged"),
                       prior_counters=sum(h["counts"].get("propose",0) for h in table["history"]),
                       committed=int(e.get("comparison_committed") is not None), receipt=render(table))


def inspect():
    shared,_ = fixed.history()
    records = rows(HERE/"episodes.csv")
    options = {r["offer"]:r for r in rows(fixed.HERE/"actions.csv")}
    pending, receipts, choices = [], [], []
    for i,((_,task,root),record) in enumerate(zip(jobs(),records,strict=True),1):
        check(record["arm"] == task.arm_alias and record["status"] == "complete", "unresolved P49 decision")
        rec, = p.read_jsonl(root/"episodes.jsonl")
        check(sha256_file(root/rec["trace"]) == record["trace_sha256"], "unverified trace")
        tr = read(root/rec["trace"])
        first, second = tr["turns"]
        events = tr["events"]
        check(events[:2] == shared and second["turn_idx"] == 2, "cannot use P48 outcome table")
        offer = compact(events[2]["offer_for_actor"])
        option = options[offer]
        check(option["response"] == events[3]["outcome"] and option["score"] == record["score"] and
              option["deal"] == record["deal"] and option["action"] == events[2]["outcome"], "native reply changed")
        steps = list(trace_tables([first,second],i,record))
        check(len(steps) == int(record["comparison_tables"]) and
              sum(r["auto"] for r in steps) == int(record["auto"]) and
              sum(r["committed"] for r in steps) == int(record["matched"]), "receipt count")
        receipts.extend(steps)
        if task.arm_alias == V:
            pending.append((i,record,second))
        for t in tr["turns"]:
            idx = t["turn_idx"]
            move, response = events[2*idx-2:2*idx]
            check(move["player"] == task.evaluated_seat and response["player"] != move["player"], "wrong player")
            holding = compact(move["offer_for_actor"])
            entries = t["audit"].get("bash_audit",[])
            choices.append(dict(slot=i, sample=record["sample"], arm=task.arm_alias, decision=idx,
                                offer=holding, repeated=int(holding == record["first_offer"]) if idx==2 else None,
                                reply=response["outcome"], score=record["score"] if idx==2 else None,
                                calls=len(t["call_records"]), tools=len(entries),
                                previews_clipped=sum(bool(e.get("preview_clipped")) for e in entries),
                                auto=sum(bool(e.get("scheduled_check")) for e in entries),
                                comparisons=sum("comparison" in e for e in entries)))
    candidates,coverage,_ = analyze(pending)
    values,sensitivity = compare(candidates)
    return dict(choices=choices, coverage=coverage, valuations=values, sensitivity=sensitivity),receipts


if __name__ == "__main__":
    tables,receipts=inspect()
    for name,table in tables.items():
        csv_report(HERE/(name+".csv"),table)
    with (HERE/"receipts.json").open("w",encoding="utf8",newline="\n") as f:
        json.dump(receipts,f,ensure_ascii=False,indent=2)
        f.write("\n")
    print(tables["coverage"])
