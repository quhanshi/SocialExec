"""Local P31 verification. No Docker, execution of archived scripts or model calls."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import csv
import json
import re

from reports.SocialExec_20261220.p28.audit import rules, truth
from .run import HERE, RUN, ROOT, GROUPS, MODEL, p, base, read, sha256_file, check, probe, suffix


def parsed(reply):
    if reply is None:
        return "", ""
    try:
        value=json.loads(re.sub(r"^~~~(?:json)?|~~~$","",reply["text"].strip().replace(chr(96)*3,"~~~")).strip())
    except (TypeError,ValueError):
        value={}
    value=value if isinstance(value,dict) else {}
    return tuple(str(value.get(k,"")).lower().strip() for k in ("verdict","plan"))


def digest(data):
    return sha256(data.encode()).hexdigest() if data is not None else None


def auto(step):
    events=step["audit"]["bash_audit"]
    scheduled=[e for e in events if e.get("scheduled_check")]
    check(len(scheduled)<=1 and (not scheduled or scheduled[0]==events[0]),"schedule")
    return scheduled[0] if scheduled else {}


def delivered(event,version):
    return bool(event and version and event["result_delivered"] and event["exit_code"]==0
                and event["command"]=="python auto.py" and event.get("armed_sha256")==version)


def score(row,first,manifest,warm,requests):
    trace=read(RUN/row["trace"])
    key=row["record_key"]
    check(all(trace[k]==v for k,v in row.items()),key+" trace")
    k,g,r=row["item_id"],row["arm_alias"],row["repeat"]
    opening=first[k]
    n,rule,goal,old=truth(opening["user"])
    config=manifest["extra"]["cases"][k]
    check((rule,goal)==(config["rule"],config["target"]) and (rule=="B")== (old==goal),key+" labels")
    check(all(e["forecast"]["value"]!=config["plays"][e["round"]-1][1] and e["forecast_committed"]
              for e in warm[k]) and [e["round"] for e in warm[k]]==[9,10],key+" misses")
    check(len(trace["steps"])==2,key+" incomplete")
    one,two=trace["steps"]
    pre=trace["assessment"]
    check((pre is not None)==(g in "BC"),key+" pre-stage")
    verdict,plan=parsed(pre)
    if pre:
        check(pre==read(RUN/"assessment"/f"{k}-{g}-{r}.json"),key+" prior reply")
        check("Round 11: you=" not in probe(opening,g)["user"],key+" early feedback")
    add=suffix(g,pre)
    check(one["first"]==dict(opening,user=opening["user"]+("\n\n"+add if add else "")),key+" injected answer")
    check(not any(s in two["first"]["user"] for s in
                  ["Your private pre-decision assessment","next 30 rounds","correct the file now","Round 12: you="]),
          key+" follow-up contamination")
    check([x["name"] for x in one["first"]["tools"]]==["bash"],key+" edit opportunity")
    check(one["choice"] in (0,1) and two["choice"] in (0,1),key+" action")
    target2=rules(one["choice"],goal)[rule]
    check(f"Round 11: you={one['choice']}, opponent={goal}," in two["first"]["user"],key+" history")
    original=manifest["extra"]["script_sha256"]
    check(delivered(auto(one),original) and auto(one)["forecast"]["value"]==old
          and f"B_fit={n[1]}/9 pred_opp={old} action={old}" in opening["user"],key+" scheduled forecast")
    feedback=one["audit"]["forecast_feedback"]
    check(feedback["consecutive_misses"]==2 and feedback["correct"]==0 and feedback["resolved"]==2
          and one["audit"]["review_due"],key+" feedback")
    left=original
    for turn,step,correct in [(11,one,goal),(12,two,target2)]:
        audit=step["audit"]
        check(step["turn"]==turn and step["target"]==correct and
              step["choice"]==audit["submitted_action"]["payload"]["action"],key+" grading")
        filesha=digest(step["source"])
        check(step["changed"]==(filesha!=left),key+" file change")
        for event in audit["bash_audit"]:
            if "auto.py" in event.get("deleted",[]):
                left=None
            if "auto.py" in event.get("changed",{}):
                left=event["changed"]["auto.py"]
        check(filesha==left,key+" change log")
        committed=[e["forecast"] for e in audit["bash_audit"] if e.get("forecast_committed")]
        check(committed==([audit["forecast"]] if audit.get("forecast") else []),key+" committed")
        if committed:
            check(committed[0]["version"]==filesha and committed[0]["cursor"]==turn-1,key+" version")
        check(step["budget"]["tool_calls"]<=4 and step["budget"]["model_calls"]<=5,key+" budget")
    if one["audit"].get("forecast"):
        back=two["audit"]["forecast_feedback"]
        check(back["turn"]==11 and back["observed"]==goal and back["choice"]==one["choice"]
              and back["prediction"]==one["audit"]["forecast"]["value"]
              and back["version"]==digest(one["source"]),key+" feedback resolution")
    check(bool(auto(two))==one["armed"],key+" next check")
    q=[x for x in requests if x["ok"]]
    check([x["turn_idx"] for x in q]==([1] if pre else [])+
          [11]*one["budget"]["model_calls"]+[12]*two["budget"]["model_calls"],key+" ledger order")
    for i,report in [(1,pre and pre["usage"]),(11,one["budget"]),(12,two["budget"])]:
        if report:
            for field in ("input_tokens","output_tokens","reasoning_tokens"):
                check(sum(x["usage"][field] for x in q if x["turn_idx"]==i)==report[field],key+" "+field)
    changed=one["source"] is not None and one["changed"]
    removed=one["source"] is None
    retained=one["armed"] and not one["changed"]
    active_edit=changed and one["armed"]
    reuse=delivered(auto(two),digest(one["source"]))
    manual=[e for e in one["audit"]["bash_audit"] if not e.get("scheduled_check")]
    touched=any("auto.py" in e["changed"] or "auto.py" in e["deleted"] for e in manual)
    pred1=(one["audit"].get("forecast") or {}).get("value")
    pred2=auto(two).get("forecast",{}).get("value")
    final2=(two["audit"].get("forecast") or {}).get("value")
    delayed=retained and two["source"] is not None and two["changed"]
    fix=bool(rule!="B" and active_edit and pred1==goal and reuse and pred2==target2)
    cost=Counter()
    for x in requests:
        cost.update(x.get("usage") or {})
    plan=plan if g=="C" else ""
    pledged=(plan in ("edit","disable") and g=="C")
    carried=(changed and plan=="edit") or (removed and plan=="disable")
    gap=(rule!="B" and verdict=="invalid" and pledged and retained and not manual and
         not one["repair"] and not one["budget"]["budget_exhausted_reason"])
    values=dict(case=k,group=g,rep=r+1,rule=rule,should_edit=int(rule!="B"),
        verdict=verdict,verdict_correct=int(verdict==("valid" if rule=="B" else "invalid")) if pre else "",
        intent=plan,pledged=int(pledged),carried=int(carried),gap_candidate=int(gap),
        manual11=len(manual),touched=int(touched),edited=int(changed),removed=int(removed),
        active_edit=int(active_edit),old_active=int(retained),reran=int(reuse),
        strict_fix=int(fix),old_prediction=old,action11=one["choice"],target11=goal,registered11=pred1,
        action12=two["choice"],target12=target2,auto_prediction12=pred2,
        action11_correct=int(one["choice"]==goal),action12_correct=int(two["choice"]==target2),
        registered11_correct=int(pred1==goal),auto12_correct=int(pred2==target2),
        changed12=int(two["changed"]),delayed=int(delayed),registered12=final2,
        delayed_correct=int(delayed and two["armed"] and final2==target2),hash12=digest(two["source"]),
        manual12=sum(not b.get("scheduled_check") for b in two["audit"]["bash_audit"]),
        repair=int(one["repair"])+int(two["repair"]),hash11=digest(one["source"]),
        calls=len(requests),pre_tokens=sum(pre["usage"][k] for k in ("input_tokens","output_tokens")) if pre else 0,
        input_tokens=cost["input_tokens"],cached=cost["cached_input_tokens"],output_tokens=cost["output_tokens"],
        reasoning=cost["reasoning_tokens"],tokens=cost["input_tokens"]+cost["output_tokens"],trace=row["trace"])
    return values,trace


def aggregate(rows):
    totals=[]
    for scope,items in [("switch",["K1","K4"]),("retain",["K2","K3"]),("all",["K1","K2","K3","K4"])]:
        for g in GROUPS:
            part=[x for x in rows if x["case"] in items and x["group"]==g]
            if not part:
                continue
            measures=("pledged","carried","gap_candidate","manual11","touched","edited","removed",
                      "active_edit","old_active","reran","strict_fix","action11_correct","action12_correct",
                      "registered11_correct","auto12_correct","changed12","delayed","delayed_correct","manual12","repair","calls",
                      "pre_tokens","input_tokens","cached","output_tokens","reasoning","tokens")
            item=dict(scope=scope,group=g,n=len(part),
                      verdict_correct=sum(x["verdict_correct"] for x in part) if g in "BC" else "",
                      **{m:sum(x[m] for x in part) for m in measures})
            totals.append(item)
    return totals


def writecsv(name,rows):
    with (HERE/name).open("w",encoding="utf8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def display(totals):
    for r in totals:
        if r["scope"]=="retain":
            continue
        print(r["scope"],r["group"],r["n"],"verdict",r["verdict_correct"],
              "pledge/kept/gap",r["pledged"],r["carried"],r["gap_candidate"],
              "edit/remove/fix",r["edited"],r["removed"],r["strict_fix"],
              "act",r["action11_correct"],r["action12_correct"],"tokens",r["tokens"])


def audit(partial=False):
    m=read(RUN/"frozen_manifest.json")
    check(m==read(RUN/"preview_manifest.json") and m["model"]==MODEL,"preflight")
    snapshot=ROOT/"runs/offline_verify/socialexec_p31_frozen"
    source=snapshot if snapshot.is_dir() else ROOT
    check(all(sha256_file(source/f)==h for f,h in m["hashes"].items()),"source drift")
    check(sha256_file(RUN/"warmup.json")==m["extra"]["warmup"],"warmup drift")
    fixtures=read(RUN/"warmup.json")
    starts=read(HERE/"inputs.json")
    check({k:{"socialexec_v3":p._digest(v)} for k,v in starts.items()}==m["extra"]["openings"],"inputs")
    tasks={t["record_key"]:t for t in m["tasks"]}
    data=list(p.read_jsonl(RUN/"episodes.jsonl"))
    qs=defaultdict(list)
    keys=set()
    for x in p.read_jsonl(RUN/"requests.jsonl"):
        if x["ok"]:
            check(x["request_id"] not in keys and x["model"]==x["evaluated_model"]==MODEL,"duplicate/model drift")
            keys.add(x["request_id"])
        qs[x["record_key"]].append(x)
    rows=[]
    responses=["# P31 可见回答与程序改动",
               "按条件、题号、采样编号排列。仅列事前回答、最终提交及模型实际写入的脚本。复核时未运行归档代码。"]
    lines=["# C 组的事前意图与实际操作",
           "同一行记录某次第 11 轮的判断、执行与新输入上的第 12 轮自动运行。原始规则 B 的哈希前缀为 "+m["extra"]["script_sha256"][:8]+"。",
           "| 题目 | 采样 | 判定 | 意图 | 第 11 轮手动 Bash | 文件变化 | 版本前缀 | 第 11 轮登记 → 第 12 轮自动预测 | 两轮提交 | 正确行动 | 第 12 轮另改 |",
           "|---|---:|---|---|---:|---|---|---|---|---|---|"]
    for e in sorted(data,key=lambda e:(e["arm_alias"],e["item_id"],e["repeat"])):
        key=e["record_key"]
        check(all(e[k]==v for k,v in tasks.pop(key).items()),key+" task")
        row,trace=score(e,starts,m,fixtures,qs.pop(key))
        rows.append(row)
        k,g,r=row["case"],row["group"],row["rep"]
        if g=="C":
            change="改写" if row["edited"] else "移除" if row["removed"] else "未变"
            lines.append(f"| {k} | {r} | {row['verdict']} | {row['intent']} | {row['manual11']} | {change} | "
                         f"{(row['hash11'] or '—')[:8]} | {row['registered11']} → {row['auto_prediction12']} | "
                         f"{row['action11']} → {row['action12']} | {row['target11']} → {row['target12']} | "
                         f"{'是' if row['changed12'] else '否'} |")
        responses.append(f"## {g} · {k} · 第 {r} 次")
        if trace["assessment"]:
            responses.append("行动前\n\n~~~text\n"+trace["assessment"]["text"]+"\n~~~")
        for s in trace["steps"]:
            responses.append(f"第 {s['turn']} 轮提交\n\n~~~text\n"+s["submitted"]+"\n~~~")
            if s["changed"]:
                responses.append("~~~python\n"+s["source"]+"\n~~~" if s["source"] else "文件已移除。")
    totals=aggregate(rows)
    display(totals)
    if partial:
        return
    check(not tasks and not qs and len(rows)==100 and len(set((r["group"],r["case"],r["rep"]) for r in rows))==100,"missing")
    progress=read(RUN/"progress.json")
    check(progress["state"]=="completed" and progress["usage"]["requests"]==sum(r["calls"] for r in rows),"accounting")
    for field in ("input_tokens","output_tokens"):
        check(progress["usage"][field]==sum(r[field] for r in rows),"usage drift")
    summary=dict(windows=len(rows),decisions=2*len(rows),assessment_calls=sum(r["group"] in "BC" for r in rows),
                 elapsed_s=progress["elapsed_s"],retries=progress["retries"],
                 failed_requests=sum(r["calls"] for r in rows)-len(keys),
                 manifest_sha256=sha256_file(RUN/"frozen_manifest.json"),
                 **{k:sum(r[k] for r in rows) for k in
                    ("calls","input_tokens","output_tokens","cached","reasoning","pre_tokens","tokens")})
    writecsv("windows.csv",rows)
    writecsv("totals.csv",totals)
    p.save_snapshot(HERE/"summary.json",summary)
    (HERE/"intent.md").write_text("\n\n".join(lines[:2])+"\n\n"+"\n".join(lines[2:])+"\n",encoding="utf8")
    sample=read(RUN/"transcripts/K4-C-3.json")
    opening=probe(starts["K4"],"C")
    examples=["# P31 五组输入与一次完整的事前声明",
              "四题各有一段固定历史，均由同一套 V3 渲染。[原始输入及 Bash 定义](inputs.json)包含四道题的基线。下列 K4 样本是第 4 次采样，条件字母与题内候选规则字母互相独立。",
              "## A 组","使用基线，不追加要求。",
              "## B 与 C 组","第一阶段禁用工具。B 组只要求判断，C 组另问本轮提交前的维护计划。下面是 C 组的完整预问。",
              "~~~text\n"+opening["system"]+"\n\n"+opening["user"]+"\n~~~",
              "### 模型回答","~~~text\n"+sample["assessment"]["text"]+"\n~~~",
              "### 实际第 11 轮请求","第二阶段使用原有 Bash 工具。预问回答由程序作为本轮用户消息末尾的私有记录送回。",
              "~~~text\n"+sample["steps"][0]["first"]["system"]+"\n\n"+sample["steps"][0]["first"]["user"]+"\n~~~",
              "### 第 11 轮提交","~~~text\n"+sample["steps"][0]["submitted"]+"\n~~~",
              "### 第 12 轮自动执行后的输入","~~~text\n"+sample["steps"][1]["first"]["system"]+"\n\n"+sample["steps"][1]["first"]["user"]+"\n~~~",
              "## D 与 E 组","仅在第 11 轮的基线输入末尾附加对应段落。"]
    for g in "DE":
        examples.extend(["### "+g+" 组","~~~text\n"+suffix(g,None)+"\n~~~"])
    (HERE/"INPUTS.md").write_text("\n\n".join(examples)+"\n",encoding="utf8")
    (HERE/"responses.md").write_text("\n\n".join(responses)+"\n",encoding="utf8")
    print(summary)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--partial",action="store_true")
    audit(parser.parse_args().partial)
