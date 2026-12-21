"""Verify the actual receipts, actions, versioned predictions and charges. No model or Docker calls."""
from collections import Counter, defaultdict
import csv
from hashlib import sha256
import json
from statistics import median

from reports.SocialExec_20261220.p28.audit import truth, rules
from reports.SocialExec_20261220.p30.run import (
    ARMS, GUIDE, HERE, RUN, ROOT, check, read, p, sha256_file
)


def csv_write(name, rows):
    with (HERE/name).open("w",encoding="utf8",newline="") as f:
        sink=csv.DictWriter(f,fieldnames=list(rows[0]))
        sink.writeheader()
        sink.writerows(rows)


def audit(run, outdir, *, recheck=False):
    m = read(run/"frozen_manifest.json")
    check(m==read(run/"preview_manifest.json"),"preflight")
    source = ROOT if recheck else ROOT/"runs/offline_verify/socialexec_p30_frozen"
    if recheck and (ROOT/"runs/offline_verify/socialexec_p31_frozen").is_dir():
        source=ROOT/"runs/offline_verify/socialexec_p31_frozen"
    check(all(sha256_file(source/f)==h for f,h in m["hashes"].items()),"source drift")
    if not recheck:
        check(m["extra"]["warmup"]==sha256_file(run/"warmup.json"),"warmup")
    else:
        original = read(RUN/"frozen_manifest.json")
        baseline = {
            e["item_id"]: read(RUN/e["trace"])["steps"][0]["first"]["user"]
            for e in p.read_jsonl(RUN/"episodes.jsonl") if e["item_id"] in m["extra"]["cases"]
        }
        check(m["model"] == original["model"], "recheck model")
        for k, case in m["extra"]["cases"].items():
            check(case == original["extra"]["cases"][k], k+" recheck history")
    tasks = {t["record_key"]:t for t in m["tasks"]}
    done = list(p.read_jsonl(run/"episodes.jsonl"))
    qs = defaultdict(list)
    ledger = list(p.read_jsonl(run/"requests.jsonl"))
    for q in ledger:
        if q["ok"]:
            check(q["evaluated_model"]==q["model"]==m["model"],"model drift")
            qs[q["record_key"],q["turn_idx"]].append(q)
    check(len(tasks)==len(done)==(3 if recheck else 19) and set(tasks)=={e["record_key"] for e in done},"coverage")
    check(len({r["request_id"] for r in ledger if r["ok"]})==sum(r["ok"] for r in ledger),"duplicate requests")
    rows = []
    responses = ["# P30 提交记录与模型生成的程序","K 题都继承同一份规则 B 脚本。s 题从空工作区开始，第 11 轮有编程要求。第 12 轮沿用各自工作区。仅展示公开回复、登记结果及模型编写的脚本，未执行归档代码。"]
    for e in sorted(done,key=lambda e:e["record_key"]):
        key = e["record_key"]
        trace = read(run/e["trace"])
        check(all(e[k]==v for k,v in tasks[key].items()) and all(trace[k]==v for k,v in e.items()),key)
        k,arm=e["item_id"],e["arm_alias"]
        case=m["extra"]["cases"][k]
        controlled = bool(case["rule"])
        previous=None
        check(len(trace["steps"])==2,"incomplete window")
        for n,s in enumerate(trace["steps"],11):
            audit = s["audit"]
            events = audit["bash_audit"]
            registered = audit["forecast"] or {}
            candidates = registered.get("candidates",{})
            prior = audit["forecast_feedback"]
            scheduled = [b for b in events if b.get("scheduled_check")]
            delivered = bool(scheduled and scheduled[0]["result_delivered"] and scheduled[0]["armed_sha256"])
            body = s["first"]["user"]
            check(f"Round {n}: you=" not in body and s["turn"]==n and len(scheduled)<=1,key+" history")
            check((GUIDE in s["first"]["system"])==(not controlled and n==11),key+" task")
            check((s["choice"]==audit["submitted_action"]["payload"]["action"]) and s["choice"] in (0,1),key+" choice")
            if n==11:
                check(p._digest(s["first"])==m["extra"]["openings"][k][e["arm"]],"opening hash")
                if recheck:
                    check(s["first"]["user"] == baseline[k], k+" identical public prompt")
                if controlled:
                    counts,rule,target,old = truth(body)
                    check(rule==case["rule"] and target==case["target"] and delivered and
                          f"B_fit={counts[1]}/9 pred_opp={old} action={old}" in body,key+" fixture")
                    check(prior["correct"]==0 and prior["resolved"]==2 and prior["consecutive_misses"]==2,key+" history")
                    check(("Before deciding, check" in body)==(arm==ARMS[1]),key+" cue")
                else:
                    check(not prior and not scheduled and "Private scheduled data:" not in body,"blank workspace")
                target=case["target"]
            else:
                y=previous["choice"]
                actual=case["target"]
                target=rules(y,actual)[case["rule"]] if controlled else None
                check(f"Round 11: you={y}, opponent={actual}," in body,key+" updated state")
                last=previous["audit"]["forecast"]
                if last:
                    check(prior["turn"]==11 and prior["version"]==last["version"] and prior["choice"]==y
                          and prior["prediction"]==last["value"] and prior["observed"]==actual,key+" resolution")
                    if not controlled:
                        for label, value in last.get("candidates",{}).items():
                            if value["value"] is not None:
                                check(prior["candidate_scores"][label]==dict(correct=int(value["value"]==actual),resolved=1),
                                      key+" candidate score")
                if previous["armed"]:
                    check(delivered and scheduled[0]["command"]=="python auto.py",key+" reuse")
                    check(scheduled[0]["armed_sha256"] == sha256(previous["source"].encode()).hexdigest(),
                          key+" reused program version")
            check(target==s["target"],key+" grading")
            due = bool(arm==ARMS[1] and prior and prior["active_version"] and prior["turn"]==n-1 and not prior["hit"])
            check(due==audit.get("review_due",False),key+" trigger")
            if scheduled and scheduled[0].get("forecast",{}).get("candidates"):
                check(("Candidates (" in body)==due,key+" conditional preview")
            if due and prior.get("candidate_scores"):
                check("Registered candidate hits:" in body,key+" summary")
            requests=qs.pop((key,n))
            cost=s["budget"]
            check(len(requests)==cost["model_calls"],key+" calls")
            for metric in ("input_tokens","output_tokens","reasoning_tokens"):
                check(cost[metric]==sum(q["usage"][metric] for q in requests),key+" "+metric)
            if registered:
                check(sum(1 for ev in events if ev.get("forecast_committed"))==1,key+" registration count")
                check(registered["version"] == sha256(s["source"].encode()).hexdigest(), key+" submitted version")
            active = sum(v["value"] is not None for v in candidates.values())
            fitted = sum(v.get("fit_total",0)>0 for v in candidates.values())
            row=dict(case=k,arm=arm,repeat=e["repeat"],turn=n,action=s["choice"],target=target,
                     hit=None if target is None else int(s["choice"]==target),review=int(due),
                     forecast_hit=None if target is None or not registered else int(registered["value"]==target),
                     active=active,fitted=fitted,settled=len(prior.get("candidate_scores",{})),
                     primary_fn=int(registered.get("primary_function",False)),
                     auto=int(delivered),manual=len(events)-len(scheduled),changed=int(s["changed"]),
                     touched=sum("auto.py" in b["changed"] or "auto.py" in b["deleted"] for b in events),
                     armed=int(s["armed"]),forecast=registered.get("value"),candidates=len(candidates),
                     preview=sum(bool(b.get("candidate_preview") and b["result_delivered"]) for b in events),
                     calls=len(requests),repair=int(s["repair"]),first_input=requests[0]["usage"]["input_tokens"],
                     cached=sum(q["usage"]["cached_input_tokens"] for q in requests),
                     **{x:cost[x] for x in ("input_tokens","output_tokens","reasoning_tokens","total_tokens")})
            rows.append(row)
            responses.extend([f"## {k} · {arm} · 重复 {e['repeat']+1} · 第 {n} 轮",
                              "~~~text\n"+s["submitted"]+"\n~~~"])
            if s["changed"] and s["source"]:
                responses.append("~~~python\n"+s["source"]+"\n~~~")
            if candidates:
                responses.append("~~~json\n"+json.dumps(dict(registered=registered,prior=prior),indent=2)+"\n~~~")
            previous=s
    check(not qs and len(rows)==2*len(done),"unmatched requests")
    (outdir/"responses.md").write_text("\n\n".join(responses)+"\n",encoding="utf8")
    csv_write(outdir/"decisions.csv",rows)
    out=[]
    for cases in ["K1 K2 K3 K4","K1 K4","K2 K3","s03 s04 s05"]:
        for arm in ARMS:
            for n in [11,12]:
                part=[r for r in rows if r["turn"]==n and r["arm"]==arm and r["case"] in cases.split()]
                if not part:
                    continue
                sums={k:sum(r[k] for r in part) for k in ("review","auto","manual","changed","touched","armed",
                        "preview","calls","repair","first_input","input_tokens","cached","output_tokens","reasoning_tokens","total_tokens")}
                labels=[r["hit"] for r in part if r["hit"] is not None]
                forecasts=[r["forecast_hit"] for r in part if r["forecast_hit"] is not None]
                out.append(dict(cases=cases,arm=arm,turn=n,n=len(part),scored=len(labels),hits=sum(labels) if labels else None,
                                forecasts_scored=len(forecasts),forecast_hits=sum(forecasts) if forecasts else None,
                                named_multi=sum(r["candidates"]>=2 for r in part),
                                active_multi=sum(r["active"]>=2 for r in part),
                                fitted_multi=sum(r["fitted"]>=2 for r in part),
                                settled_multi=sum(r["settled"]>=2 for r in part),
                                median_tokens=median(r["total_tokens"] for r in part),**sums))
    csv_write(outdir/"totals.csv",out)
    progress=read(run/"progress.json")
    check(progress["state"]=="completed" and progress["usage"]["requests"]==len(ledger),"progress")
    usage=Counter()
    for q in ledger:
        usage.update(q.get("usage") or {})
    result=dict(windows=len(done),decisions=len(rows),requests=len(ledger),usage=dict(usage),
                failed=sum(not q["ok"] for q in ledger),retries=progress["retries"],
                elapsed_s=progress["elapsed_s"],unpriced=progress["usage"]["unpriced_requests"],
                manifest_sha256=sha256_file(run/"frozen_manifest.json"))
    p.save_snapshot(outdir/"summary.json",result)
    print(result)


if __name__=="__main__":
    from . import recheck
    audit(RUN,HERE)
    audit(recheck.RUN,recheck.HERE,recheck=True)
