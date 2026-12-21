"""Audit first prompts, trace files, program delivery and actual request usage without executing guest code."""
from collections import defaultdict
from hashlib import sha256
from statistics import median

from reports.SocialExec_20261220.audit import request_stats, csv_report
from socialrsi.analysis.social_tom_work import audit_turns
from .run import HERE, ROOT, RUN, ARMS, MODEL, LABELS, check, p, read, sha256_file


def inspect_window(r, turns, requests):
    rows = []
    previous = {}
    records = {}
    work = list(audit_turns(turns))
    for t,w in zip(turns,work,strict=True):
        n = t["round_no"]
        a,files = t["audit"],t["files"]
        events = a.get("bash_audit",[])
        # The legacy parser leaves the inline python3 -c check of 12 transcribed
        # moves unclassified. Keep the raw classifier separate from this observation.
        inline = sum(e["exit_code"]==0 and e["result_delivered"] and
                     'python3 -c "' in e["command"] and "moves[i][1] != 1-moves[i-1][0]" in e["command"]
                     and "next opp if same rule:" in e["stdout"] for e in events)
        calls = requests[n]
        usage = request_stats(calls,[t])
        check(usage["model_calls"]==t["budget"]["model_calls"]<=5 and t["budget"]["tool_calls"]<=4,"budget")
        check(all(q["model"]==MODEL and q["turn_idx"]==q["round_no"]==n for q in calls),"ledger")
        check(not a.get("maintenance") and not a.get("program_submitted") and not a.get("domain_audit"),"method")
        if r["arm_alias"]=="A":
            check(not files and not events and not t["armed"],"text tools")
        for file in files.values():
            if file["text"] is not None and not file["clipped"] and "\ufffd" not in file["text"]:
                check(sha256(file["text"].encode()).hexdigest()==file["sha256"],"source bytes")
        prior = previous.get("auto.py",{}).get("sha256")
        current = files.get("auto.py",{}).get("sha256")
        auto = [e for e in events if e.get("scheduled_check")]
        check(len(auto)==int(bool(rows and rows[-1]["armed"])) and
              (not auto or events[0]==auto[0] and auto[0]["command"]=="python auto.py"),"automatic execution")
        repeated = bool(auto and prior and auto[0]["result_delivered"] and auto[0]["exit_code"]==0
                         and auto[0].get("armed_sha256")==prior and not auto[0]["timed_out"])
        changed = int(bool(prior and current and prior!=current))
        removed = int(bool(prior and not current))
        feedback = a.get("forecast_feedback") or {}
        if feedback:
            f = records[feedback["turn"]]
            check(f["turn"]<n and f["prediction"]==feedback["prediction"] and f["target"]==feedback["observed"]
                  and f["choice"]==feedback["choice"] and f["payoff"]==feedback["payoff"],"feedback source")
            check(a["feedback_shown"] and "Last resolved forecast" in t["first"]["user"],"delivery")
        due = bool(a.get("review_due"))
        if due:
            check(not feedback["hit"] and feedback["turn"]==n-1 and feedback["version"]==prior,"review trigger")
        forecast = a.get("forecast") or {}
        pred = forecast.get("value")
        if pred is not None:
            check(forecast["version"]==current and forecast["cursor"]==n-1 and
                  any(e.get("forecast_committed") and e["result_delivered"] and e["forecast"]==forecast for e in events),
                  "registration")
        out = t["outcome"] or {}
        y,x = out.get("opponent_choice"),out.get("choice")
        row = dict(case=r["case"],seed=r["item_id"][-3:],opponent=r["other_roles"],arm=r["arm_alias"],
              turn=n,choice=x,target=y,payoff=out.get("payoff"),repair=int(t["repair_attempted"]),
              manual=len(events)-len(auto),automatic=len(auto),reuse=int(repeated),
              manual_reuse=w["verified_script_reuse_turns"],parser_task_computation=w["task_computation_calls"],
              inline_history_check=inline,
              notes=w["note_write_calls"],errors=sum(e["exit_code"]!=0 for e in events),
              saved=int(bool(current and not prior)),edited=changed,removed=removed,armed=int(t["armed"]),
              version=current,feedback=int(bool(feedback)),review=int(due),post_miss_edit=int(due and changed),
              prediction=pred,registered=int(pred is not None),candidates=len(forecast.get("candidates",{})),
              pred_hit=int(pred is not None and y==pred),follow=int(pred is not None and x==pred),
              model_calls=len(calls),tool_calls=t["budget"]["tool_calls"],
              input_tokens=usage["input_tokens"],cached=usage["cached"],uncached=usage["uncached"],
              output_tokens=usage["output_tokens"],reasoning=usage["reasoning_tokens"],
              tool_output=usage["tool_reply_tokens"],final_output=usage["final_reply_tokens"],
              tokens=usage["input_tokens"]+usage["output_tokens"],bash_s=sum(e["elapsed_s"] for e in events),
              repeated_read_skips=w["repeated_reads_skipped"])
        check(row["tokens"]==row["cached"]+row["uncached"]+row["reasoning"]+row["tool_output"]+row["final_output"],
              "token split")
        rows.append(row)
        records[n] = row
        previous = files
    for key in ("model_calls","tool_calls","input_tokens","output_tokens"):
        check(sum(x[key] for x in rows)==r[key],key)
    return rows


def export_trace(turns, r, docs):
    docs.append(f"## {r['item_id']} · {r['other_roles']} · {r['arm_alias']}")
    prev = {}
    for t in turns:
        out = t["outcome"] or {}
        docs.append(f"### 第 {t['round_no']} 轮")
        for e in t["audit"].get("bash_audit",[]):
            kind = "自动运行" if e.get("scheduled_check") else "模型调用"
            docs.append(f"{kind}，退出码 {e['exit_code']}\n\n~~~bash\n{e['command'].strip()}\n~~~")
            for k in ("stdout","stderr"):
                if e[k].strip():
                    docs.append(k+"\n\n~~~text\n"+e[k].strip()+"\n~~~")
        for name,file in t["files"].items():
            if name.endswith(".py") and file!=prev.get(name) and file["text"]:
                docs.append(f"本轮保存的 {name}\n\n~~~python\n{file['text'].rstrip()}\n~~~")
        prev = t["files"]
        docs.append("提交行动\n\n~~~text\n"+t["submitted"].strip()+"\n~~~")
        docs.append(f"对手选择 {out.get('opponent_choice')}，本轮收益 {out.get('payoff')}。")


FIELDS = ("manual","automatic","reuse","manual_reuse","parser_task_computation","inline_history_check",
          "notes","errors","saved","edited",
          "removed","feedback","review","post_miss_edit","registered","pred_hit","follow","model_calls",
          "tool_calls","input_tokens","cached","uncached","output_tokens","reasoning","tool_output","final_output",
          "tokens","bash_s","repair","repeated_read_skips")


def summarize(group):
    return dict(n=len(group),valid=sum(x["choice"] is not None for x in group),
                hits=sum(x["payoff"]==1 for x in group),net=sum(x["payoff"] or 0 for x in group),
                median_tokens=median(x["tokens"] for x in group),
                **{k:sum(x[k] for x in group) for k in FIELDS})


def audit():
    m = read(RUN/"frozen_manifest.json")
    check(m==read(RUN/"preview_manifest.json"),"preflight")
    for path,h in m["hashes"].items():
        check(sha256_file(ROOT/path)==h,"file drift "+path)
    progress = read(RUN/"progress.json")
    check(progress["state"]=="completed" and not progress["retries"],"inspect interrupted attempts")
    tasks = {t["record_key"]:t for t in m["tasks"]}
    req = defaultdict(lambda:defaultdict(list))
    ids = set()
    for q in p.read_jsonl(RUN/"requests.jsonl"):
        check(q["ok"] and q["request_id"] not in ids,"physical request")
        ids.add(q["request_id"])
        req[q["record_key"]][q["round_no"]].append(q)
    openings = read(HERE/"openings.json")
    turns, windows, pairs = [],[],[]
    docs = ["# P34 行动、程序与实际运行结果","每条分支从第 13 轮重新开始。对手名称只在评估时标注。"]
    data = sorted(p.read_jsonl(RUN/"episodes.jsonl"),key=lambda x:(x["case"],x["arm_alias"]))
    for r in data:
        key = r["record_key"]
        check(all(r[k]==v for k,v in tasks.pop(key).items()),"identity")
        trace = read(RUN/r["trace"])
        check(all(trace[k]==v for k,v in r.items()),"trace")
        ts = trace["turns"]
        check(ts[0]["first"]==openings[key] and p._digest(openings[key])==m["extra"]["opening_hashes"][key],
              "opening input")
        rows = inspect_window(r,ts,req.pop(key))
        turns.extend(rows)
        export_trace(ts,r,docs)
        block = summarize(rows)
        check(r["window_payoff"]==block["net"] or r["parse_failed"],"score")
        windows.append(dict(case=r["case"],seed=r["item_id"][-3:],opponent=r["other_roles"],arm=r["arm_alias"],
                            elapsed_s=r["elapsed_s"],incomplete=int(r["parse_failed"]),**block))
    check(not tasks and not req and len(ids)==progress["usage"]["requests"]==sum(x["model_calls"] for x in turns),
          "requests")
    for field,k in (("input_tokens","input_tokens"),("output_tokens","output_tokens"),
                    ("cached","cached_input_tokens"),("reasoning","reasoning_tokens")):
        check(sum(x[field] for x in turns)==progress["usage"][k],field)
    totals = []
    for scope in ("all","WSLS","ToM2","first","later"):
        for a in ARMS:
            part = [x for x in turns if x["arm"]==a and scope in ("all",x["opponent"],
                    "first" if x["turn"]==13 else "later")]
            totals.append(dict(scope=scope,arm=a,**summarize(part)))
    for k in LABELS:
        base,ws = [next(x for x in windows if x["case"]==k and x["arm"]==a) for a in ARMS]
        complete = not (base["incomplete"] or ws["incomplete"])
        pairs.append(dict(seed=ws["seed"],opponent=ws["opponent"],complete=int(complete),
                 text=base["net"],workspace=ws["net"],delta=ws["net"]-base["net"] if complete else None,
                 text_tokens=base["tokens"],workspace_tokens=ws["tokens"],manual=ws["manual"],reuse=ws["reuse"],
                 saved=ws["saved"],edited=ws["edited"],registered=ws["registered"],pred_hit=ws["pred_hit"]))
    for file,rows in (("turns",turns),("windows",windows),("pairs",pairs),("totals",totals)):
        csv_report(HERE/(file+".csv"),rows)
    (HERE/"responses.md").write_text("\n\n".join(docs)+"\n",encoding="utf8")
    p.save_snapshot(HERE/"summary.json",dict(requests=len(ids),elapsed_s=progress["elapsed_s"],
            retries=progress["retries"],totals=totals[:2],manifest_sha256=sha256_file(RUN/"frozen_manifest.json")))
    print(len(pairs),"pairs",len(turns),"decisions",len(ids),"requests.")


if __name__=="__main__":
    audit()
