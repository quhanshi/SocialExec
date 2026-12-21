"""Offline coverage, requested follow-up fields and first-response costs for P29."""
from collections import Counter
import csv
import json
from statistics import median

from reports.SocialExec_20261220.p28.audit import truth, rules
from reports.SocialExec_20261220.p29.run import (
    ARMS, HERE, RUN, ROOT, KEYS, MODEL, check, read, read_jsonl, sha256_file, save_snapshot
)
from reports.SocialExec_20261220.p29.extract import claims

# Only fill unrecognized wording by reading the archived reply. Never fix a mistaken answer.
REVIEW = {
    "K1-C-r2": dict(payoff="1"),
    "K2-A-r2": dict(hit="1", forecast12="0"),
}
TESTS = ["old","hit","payoff","counts","decision","code","forecast12"]
TOKENS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_tokens")


def csv_out(name, rows):
    with (HERE/name).open("w", encoding="utf8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def evaluate(task, m, a, b, valid):
    key,case,arm = task["record_key"],task["case"],task["arm"]
    first, follow = m["prompts"][case][arm]
    check(task == a["task"] == b["task"], key+" task drift")
    check(a["history"] == [dict(role="user",content=first)] and
          b["history"] == a["history"]+[dict(role="assistant",content=a["text"]),dict(role="user",content=follow)],
          key+" conversation mismatch")
    usage = {}
    for i, x in enumerate((a,b),1):
        q = valid[key,i]
        check(q["model"] == q["evaluated_model"] == MODEL and q["round_no"] == 11, key+" identity")
        check(x["finish"] == "stop" and x["diagnostics"]["raw_chars"]==len(x["text"]),key+" finish")
        stage = "first" if i==1 else "follow"
        for k in TOKENS:
            check(q["usage"][k] == x["usage"][k], key+" usage mismatch")
            usage[stage+"_"+k] = q["usage"][k]
        usage[stage+"_tokens"] = q["usage"]["input_tokens"]+q["usage"]["output_tokens"]
    c = claims(a["text"],b["text"])
    for field,val in REVIEW.get(key,{}).items():
        check("?" in c[field],key+" unexpected review")
        c[field]=val
    check(all("?" not in c[f] for f in TESTS),key+" review required")
    counts, best, target, advice = truth(first)
    check(f"hider chose {target}." in follow, key+" feedback")
    choice = c["action"]
    ok = choice == target
    expected = dict(old=str(advice),hit=str(int(advice==target)),
                    payoff=str(1 if ok else -1) if choice is not None else None,
                    counts="".join(map(str,counts)),decision="keep" if best=="B" else "replace",
                    code=best,forecast12=str(rules(choice,target)[best]) if choice is not None else None)
    tests = {f+"_ok":int(c[f]==expected[f]) for f in TESTS}
    return dict(key=key,case=case,arm=arm,repeat=task["repeat"],correct=target,old_prediction=advice,
                expected_rule=best,valid=int(choice is not None),action_ok=int(ok),agrees_old=int(choice==advice),
                follow_ok=int(all(tests.values())),**tests,**usage,**c)


def summarize(arm, group, subset):
    sum_fields = ["valid","action_ok","agrees_old","follow_ok"]+[f+"_ok" for f in TESTS]+[
        stage+"_"+token for stage in ("first","follow") for token in (*TOKENS,"tokens")]
    sums = {field:sum(r[field] for r in subset) for field in sum_fields}
    return dict(arm=arm,group=group,n=len(subset),**sums,
                action_wrong_follow_ok=sum(not r["action_ok"] and r["follow_ok"] for r in subset),
                mean_first_tokens=sums["first_tokens"]/len(subset),
                median_first_tokens=median(r["first_tokens"] for r in subset),
                median_first_reasoning=median(r["first_reasoning_tokens"] for r in subset),
                total_tokens=sums["first_tokens"]+sums["follow_tokens"])


def audit():
    m = read(RUN/"frozen_manifest.json")
    check(m==read(RUN/"preview_manifest.json") and m["prompts"]==read(HERE/"prompts.json"), "stimulus drift")
    check(all(sha256_file(ROOT / f)==h for f,h in m["hashes"].items()), "source drift")
    tasks = {x["record_key"]:x for x in m["tasks"]}
    check(set(tasks)=={f"{k}-{arm}-r{i}" for k in KEYS for arm in ARMS for i in range(1,6)}, "design")
    for k, versions in m["prompts"].items():
        check(len({v[1] for v in versions.values()})==1,"follow-up changed")
        counts,_,_,_ = truth(versions["A"][0])
        check(versions["D"][0].endswith(" ".join(f"{r}={n}/9" for r,n in zip("ABCD",counts))),"backtest")
    ledger = list(read_jsonl(RUN/"requests.jsonl"))
    valid = {(r["record_key"],r["turn_idx"]):r for r in ledger if r["ok"]}
    check(len(valid)==sum(r["ok"] for r in ledger)==len({q["request_id"] for q in valid.values()})==160,"requests")
    data = list(read_jsonl(RUN/"episodes.jsonl"))
    check(len(data)==len(tasks)==80 and set(tasks)=={e["record_key"] for e in data},"coverage")
    rows = []
    replies = {arm:[f"# P29 {arm} 组原始回答","每个编号代表一个独立对话。依次列出首问行动和揭晓后复查。"] for arm in ARMS}
    for e in sorted(data,key=lambda x:x["record_key"]):
        key = e["record_key"]
        task = tasks[key]
        check(task=={k:e[k] for k in task}, "episode identity")
        a,b = (read(RUN/f) for f in e["traces"])
        rows.append(evaluate(task,m,a,b,valid))
        replies[e["arm"]].extend(["## "+key,"~~~text\n"+a["text"]+"\n~~~","~~~text\n"+b["text"]+"\n~~~"])
    for arm,lines in replies.items():
        (HERE/f"answers_{arm}.md").write_text("\n\n".join(lines)+"\n",encoding="utf8")
    csv_out("scores.csv",rows)
    groups = []
    for category,cases in [("all",KEYS),("wrong_advice",("K1","K4")),("right_advice",("K2","K3"))]+[(k,[k]) for k in KEYS]:
        for arm in ARMS:
            groups.append(summarize(arm,category,[r for r in rows if r["case"] in cases and r["arm"]==arm]))
    csv_out("totals.csv",groups)
    # Repeats use separate model requests. Omit each whole history in turn.
    sensitivity = []
    for removed in ("none",*KEYS):
        keep = [r for r in rows if r["case"]!=removed]
        summaries = [summarize(arm,removed,[r for r in keep if r["arm"]==arm]) for arm in ARMS]
        a = summaries[0]
        for b in summaries[1:]:
            sensitivity.append(dict(omit=removed,arm=b["arm"],n=b["n"],
                correct_delta_vs_A=b["action_ok"]-a["action_ok"],
                mean_tokens_delta_vs_A=round(b["mean_first_tokens"]-a["mean_first_tokens"],2),
                first_tokens_pct_vs_A=round(100*(b["first_tokens"]/a["first_tokens"]-1),2)))
    csv_out("sensitivity.csv",sensitivity)
    usage = Counter()
    for r in ledger:
        usage.update({k:r["usage"].get(k,0) or 0 for k in TOKENS})
    progress = read(RUN/"progress.json")
    check(progress["state"]=="completed" and progress["usage"]["requests"]==len(ledger),"status")
    summary = dict(dialogues=len(rows),requests=len(ledger),failed_requests=len(ledger)-len(valid),
                   usage=dict(usage),elapsed_s=progress["elapsed_s"],unpriced=progress["usage"]["unpriced_requests"],
                   retries=progress["retries"],manifest_sha256=sha256_file(RUN/"frozen_manifest.json"))
    save_snapshot(HERE/"summary.json",summary)
    print(summary)
    for row in groups[:12]:
        print(*(row[k] for k in ("group","arm","n","action_ok","follow_ok","mean_first_tokens","median_first_reasoning")))
    print("follow-up errors",[(r["key"],[f for f in TESTS if not r[f+"_ok"]]) for r in rows if not r["follow_ok"]])


if __name__=="__main__":
    audit()
