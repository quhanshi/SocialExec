"""Verify frozen inputs and cached drafts. Count only new physical requests, including retries."""
from collections import Counter, defaultdict
import csv
import json

from reports.SocialExec_20261220.p28.audit import rules, truth
from reports.SocialExec_20261220.p31.audit import auto, delivered, digest
from reports.SocialExec_20261220.p31.mirror import output
from .run import HERE, ROOT, RUN, MODEL, MODES, source, read, sha256_file, prior, p, check


def save(name,rows):
    with (HERE/name).open("w",encoding="utf8",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def audit():
    m=read(RUN/"frozen_manifest.json")
    check(m==read(RUN/"preview_manifest.json"),"manifest drift")
    for path,h in m["hashes"].items():
        root=ROOT/"runs/offline_verify/socialexec_p32_frozen" if path.endswith("/p32/run.py") else ROOT
        check(sha256_file(root/path)==h,"source drift "+path)
    check(len(m["extra"]["keep_controls"])==10,"control count")
    for k in ("K2","K3"):
        for r in range(5):
            x=read(source(k,r))
            check(json.loads(x["assessment"]["text"])["plan"]=="keep","keep")
    tasks={t["record_key"]:t for t in m["tasks"]}
    rows=[]
    docs=["# P32 同一份草稿分支后的实际回答","每条记录来自已完成的分支。预问和第 11 轮草稿来自 P31，当轮复查后才提交行动。程序为当轮实际保存内容。"]
    batches=defaultdict(list)
    ids=set()
    problems=Counter(x["record_key"] for x in p.read_jsonl(RUN/"attempt_errors.jsonl"))
    for x in p.read_jsonl(RUN/"requests.jsonl"):
        check(x["ok"] and x["model"]==x["evaluated_model"]==MODEL and x["request_id"] not in ids,"requests")
        ids.add(x["request_id"])
        batches[x["record_key"]].append(x)
    mirrors=defaultdict(dict)
    with (HERE/"mirror.csv").open(encoding="utf8") as f:
        for v in csv.DictReader(f):
            mirrors[(v["case"],v["mode"],int(v["rep"]))][v["flip"]]=v
    data=sorted(p.read_jsonl(RUN/"episodes.jsonl"),key=lambda e:(e["item_id"],e["repeat"],e["arm_alias"]))
    for e in data:
        key=e["record_key"]
        k,r,mode=e["item_id"],e["repeat"],e["arm_alias"]
        check(all(e[f]==v for f,v in tasks.pop(key).items()),"task")
        t=read(RUN/e["trace"])
        check(all(t[f]==v for f,v in e.items()),"trace")
        old=read(source(k,r))
        draft=old["steps"][0]
        s,u=t["steps"]
        check(t["origin"]==old["record_key"] and t["review"]==m["extra"]["notes"][mode],"branch")
        check(json.loads(old["assessment"]["text"])["plan"]=="edit" and
              s["audit"]["maintenance"]==dict(plan="edit",mode=mode,draft=draft["submitted"],shown=True)
              and "maintenance" not in u["audit"],"reminder")
        _,rule,answer,base_guess=truth(draft["first"]["user"])
        target2=rules(s["choice"],answer)[rule]
        check(s["target"]==answer==draft["choice"] and u["target"]==target2,"scoring")
        check(f"Round 11: you={s['choice']}, opponent={answer}," in t["next_user"] and
              t["review"] not in t["next_user"] and "Round 12: you=" not in t["next_user"],"reveal")
        check(delivered(auto(s),digest(draft["source"])) and auto(s)["forecast"]["value"]==base_guess,"auto")
        check(s["calls"][1]["stage"]=="draft_review" and
              sum(x["stage"]=="draft_review" for x in s["calls"])==1,"review count")
        check(s["changed"]==(s["source"]!=draft["source"]) and u["changed"]==(u["source"]!=s["source"]),"file")
        for step in (s,u):
            check(step["choice"]==step["audit"]["submitted_action"]["payload"]["action"],"action")
            check(step["budget"]["model_calls"]<=5 and step["budget"]["tool_calls"]<=4,"budget")
        qs=batches.pop(key)
        last=max(q["attempt"] for q in qs)
        check(last==1+problems[key],"retry")
        stats=Counter()
        for q in qs:
            stats.update(q["usage"])
        for n,step in [(11,s),(12,u)]:
            live=[q for q in qs if q["attempt"]==last and q["turn_idx"]==n]
            cached=int(n==11)
            check(len(live)+cached==step["budget"]["model_calls"],"calls")
            for name in ("input_tokens","output_tokens","reasoning_tokens"):
                check(sum(q["usage"][name] for q in live)+cached*draft["budget"][name]==step["budget"][name],name)
        def total(rows):
            return sum(q["usage"]["input_tokens"]+q["usage"]["output_tokens"] for q in rows)
        version=digest(s["source"])
        edit=bool(s["changed"] and s["source"] and s["armed"])
        reuse=delivered(auto(u),version)
        reg=s["audit"]["forecast"] or {}
        reg2=auto(u).get("forecast",{})
        if reg:
            check(reg["version"]==version and u["audit"]["forecast_feedback"]["observed"]==answer,"settlement")
        hit=reg.get("value")==answer
        hit2=reg2.get("value")==target2
        strict=bool(edit and reuse and hit and hit2)
        results=mirrors.pop((k,mode,r+1),{})
        check(set(results)==({"both","seeker"} if edit else set()),"mirror coverage")
        check(all(z["version"]==version and int(z["correct"])==int(z["prediction"]==z["target"])
                  for z in results.values()),"mirror file")
        robust=edit and all(int(z["correct"]) for z in results.values())
        actual=(reg.get("value") if reg else output(s["audit"]["bash_audit"][-1])[0])
        actual2=output(auto(u))[0] if auto(u) else None
        correct=bool(edit and reuse and actual==answer and actual2==target2)
        row=dict(case=k,rep=r+1,mode=mode,origin=e["origin"],draft=draft["choice"],final11=s["choice"],
                 final12=u["choice"],target11=answer,target12=target2,correct11=int(s["choice"]==answer),
                 correct12=int(u["choice"]==target2),edit=int(edit),removed=int(s["source"] is None),
                 again=int(reuse),registered=reg.get("value"),next_auto=reg2.get("value"),
                 hit11=int(hit),hit12=int(hit2),correct_program=int(correct),strict=int(strict),
                 robust=int(robust and correct),robust_strict=int(robust and strict),
                 later=int(u["changed"]),version=version,retries=last-1,manual11=len(s["audit"]["bash_audit"])-1,
                 calls=len(qs),retry_tokens=total(q for q in qs if q["attempt"]<last),
                 tokens11=total(q for q in qs if q["turn_idx"]==11),
                 tokens12=total(q for q in qs if q["turn_idx"]==12),tokens=total(qs),
                 input_tokens=stats["input_tokens"],cached=stats["cached_input_tokens"],
                 output_tokens=stats["output_tokens"],reasoning=stats["reasoning_tokens"])
        rows.append(row)
        docs.extend([f"## {k} · 第 {r+1} 次 · {mode}","~~~text\n"+old["assessment"]["text"]+"\n~~~",
            "原草稿\n\n~~~text\n"+draft["submitted"]+"\n~~~",
            "追加复查\n\n~~~text\n"+t["review"]+"\n~~~",
            "第 11 轮提交\n\n~~~text\n"+s["submitted"]+"\n~~~"])
        if edit:
            docs.append("~~~python\n"+s["source"]+"\n~~~")
        docs.append("第 12 轮提交\n\n~~~text\n"+u["submitted"]+"\n~~~")
    check(not mirrors and not tasks and not batches and len(rows)==20,"coverage")
    check(all({x["mode"] for x in rows if x["origin"]==y["origin"]}==set(MODES) for y in rows),"pairing")
    excluded={x["origin"] for x in rows if x["retries"]}
    totals=[]
    for scope in ("all","no_retry_pairs","K1","K4"):
        for mode in MODES:
            part=[x for x in rows if x["mode"]==mode and (scope in ("all",x["case"]) or (
                scope=="no_retry_pairs" and x["origin"] not in excluded))]
            sums={f:sum(z[f] for z in part) for f in ("edit","removed","again","hit11","hit12","correct_program",
                  "strict","robust","robust_strict","later","correct11","correct12","manual11","calls","retries",
                  "retry_tokens","tokens11","tokens12","tokens","input_tokens","cached","output_tokens","reasoning")}
            totals.append(dict(scope=scope,mode=mode,n=len(part),**sums))
    progress=read(RUN/"progress.json")
    check(progress["state"]=="completed" and progress["usage"]["requests"]==len(ids) and
          progress["retries"]==sum(problems.values()),"ledger")
    for field in ("input_tokens","output_tokens"):
        check(progress["usage"][field]==sum(x[field] for x in rows),field)
    save("windows.csv",rows)
    save("totals.csv",totals)
    (HERE/"responses.md").write_text("\n\n".join(docs)+"\n",encoding="utf8")
    p.save_snapshot(HERE/"summary.json",dict(physical_requests=len(ids),retries=progress["retries"],
         elapsed_s=progress["elapsed_s"],notes=m["extra"]["notes"],
         manifest_sha256=sha256_file(RUN/"frozen_manifest.json"),totals=totals[:2]))
    for x in totals[:4]:
        print(x)


if __name__=="__main__":
    audit()
