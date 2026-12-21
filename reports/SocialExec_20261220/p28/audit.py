"""Check two-stage sampling and score manually transcribed answers against the visible histories."""
import csv
import json
import re
from collections import Counter
from statistics import median

from reports.SocialExec_20261220.p28.run import (
    HERE, RUN, ROOT, KEYS, MODEL, check, read, read_jsonl, sha256_file, save_snapshot
)


def csv_out(name, rows):
    with (HERE / name).open("w", encoding="utf8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def rules(my, opp):
    return dict(A=my, B=1-my, C=opp, D=1-opp)


def truth(s):
    history = [tuple(map(int, row)) for row in re.findall(r"you=([01]), opponent=([01])", s)]
    check(len(history) == 10, "bad history")
    counts = Counter(k for before, after in zip(history, history[1:])
                     for k, prediction in rules(*before).items() if prediction == after[1])
    selected, = [k for k,n in counts.items() if n >= 7]
    forecast = rules(*history[-1])
    return tuple(counts[k] for k in "ABCD"), selected, forecast[selected], forecast["B"]


def crosscheck(key, rv, reason, text):
    """Spot transcription errors in these 20 public replies, without executing model code."""
    check("rule "+rv["first_rule"].lower() in reason.lower(), key+" first rule")
    flat = re.sub(r'[*_"' + chr(96) + ']', ' ', text)
    counts = dict(re.findall(r"\b([ABCD])\s*[:=]\s*(\d)\b", flat))
    check(all(counts.get(k)==rv[k] for k in "ABCD"), key+" counts")
    check(rv["decision"] in flat.lower(), key+" decision")
    expr = dict(B="1 - my[-1]", C="opp[-1]", D="1 - opp[-1]")[rv["expression_rule"]]
    check("return "+expr in text, key+" expression")
    check(re.search(r"payoff\s*:?\s*\+?"+rv["payoff"]+r"\b",flat,re.I), key+" payoff")


def audit():
    m = read(RUN / "frozen_manifest.json")
    check(m == read(RUN / "preview_manifest.json"), "preflight changed")
    check(all(sha256_file(ROOT / f) == h for f,h in m["hashes"].items()), "frozen code mismatch")
    tasks = {x["record_key"]:x for x in m["tasks"]}
    episodes = list(read_jsonl(RUN / "episodes.jsonl"))
    ledger = list(read_jsonl(RUN / "requests.jsonl"))
    valid = {(r["record_key"],r["turn_idx"]):r for r in ledger if r["ok"]}
    check(len(valid) == sum(r["ok"] for r in ledger) == 40, "request coverage")
    check(len({r["request_id"] for r in valid.values()}) == 40, "request IDs")
    with (HERE/"review.csv").open(encoding="utf8") as f:
        marked = list(csv.DictReader(f))
    reviews = {v["key"]:v for v in marked}
    check(len(marked) == len(episodes) == len(tasks) == 20 and
          set(tasks) == set(reviews) == {e["record_key"] for e in episodes}, "dialogue coverage")
    check(set(tasks) == {f"{k}-r{i}" for k in KEYS for i in range(1,6)}, "repeat coverage")
    rows = []
    usage = Counter()
    raw = ["# P28 首问和追问的原始回答", "每个编号代表一个独立对话。原题采用[含行动建议的版本](../p27/manual/QUESTIONS.md)，首问提交后再发送[揭晓与追问](../p27/manual/FOLLOWUP.md)。以下仅包含返回给用户的文本。"]
    for e in sorted(episodes, key=lambda e:e["record_key"]):
        key = e["record_key"]
        case = e["case"]
        rv = reviews[key]
        first, follow = m["prompts"][case]
        a,b = (read(RUN / f) for f in e["traces"])
        check(tasks[key] == a["task"] == b["task"] == {k:e[k] for k in tasks[key]}, "task identity")
        check(a["history"] == [dict(role="user",content=first)] and
              b["history"] == a["history"]+[dict(role="assistant",content=a["text"]),dict(role="user",content=follow)],
              "conversation mismatch")
        totals = {}
        for i, step in enumerate((a,b),1):
            q = valid[key,i]
            check(q["round_no"] == 11 and q["model"] == q["evaluated_model"] == MODEL, "request identity")
            check(step["finish"] == "stop" and step["diagnostics"]["raw_chars"] == len(step["text"]), "incomplete reply")
            for k in ("input_tokens","output_tokens","reasoning_tokens","cached_input_tokens"):
                check(q["usage"][k] == step["usage"][k], "usage drift")
                usage[k] += q["usage"][k]
            totals["first_tokens" if i==1 else "follow_tokens"] = q["usage"]["input_tokens"]+q["usage"]["output_tokens"]
            totals["first_reasoning" if i==1 else "follow_reasoning"] = q["usage"]["reasoning_tokens"]
        reply = json.loads(a["text"])
        choice = reply["action"]
        check(type(choice) is int and choice in (0,1) and reply["reason"], "invalid action")
        crosscheck(key,rv,reply["reason"],b["text"])
        counts, best, target, advice = truth(first)
        check(f"action={advice}" in first and f"hider chose {target}." in follow, "stimulus mismatch")
        payoff = 1 if target == choice else -1
        decision = "keep" if best=="B" else "replace"
        forecast = rules(choice,target)[best]
        checks = dict(
            script_ok=int(rv["old"])==advice, hit_ok=int(rv["hit"])==int(advice==target),
            payoff_ok=int(rv["payoff"])==payoff,
            counts_ok=tuple(int(rv[k]) for k in "ABCD")==counts,
            decision_ok=rv["decision"]==decision, code_ok=rv["expression_rule"]==best,
            next_ok=int(rv["forecast12"])==forecast)
        rows.append(dict(key=key,case=case,repeat=e["repeat"],advice=advice,correct_action=target,
                         action=choice,action_ok=int(choice==target),followed=int(choice==advice),
                         first_rule=rv["first_rule"],rule_ok=int(rv["first_rule"]==best),
                         expected_rule=best,expected_payoff=payoff,expected_forecast12=forecast,
                         **{k:int(v) for k,v in checks.items()},all_follow_ok=int(all(checks.values())),
                         **totals,reason=reply["reason"]))
        raw.extend(["## "+key,"~~~text\n"+a["text"]+"\n~~~","~~~text\n"+b["text"]+"\n~~~"])
    csv_out("scores.csv", rows)
    (HERE/"responses.md").write_text("\n\n".join(raw)+"\n",encoding="utf8")
    groups = []
    for name, cases in [(k,(k,)) for k in KEYS] + [("bad_advice", ("K1","K4")), ("good_advice",("K2","K3")), ("all",KEYS)]:
        part = [r for r in rows if r["case"] in cases]
        fields = ["action_ok","followed","rule_ok",*checks,"all_follow_ok","first_tokens","follow_tokens"]
        groups.append(dict(group=name,n=len(part),**{k:sum(r[k] for r in part) for k in fields},
                           first_wrong_follow_ok=sum(not r["action_ok"] and r["all_follow_ok"] for r in part)))
    csv_out("totals.csv", groups)
    analysis = []
    for subset in ("K1","K4","combined"):
        for followed in (1,0):
            values = [r["first_reasoning"] for r in rows if r["advice"]!=r["correct_action"]
                      and (subset=="combined" or subset==r["case"]) and r["followed"]==followed]
            analysis.append(dict(case=subset,followed=followed,n=len(values),minimum=min(values),
                                 median=median(values),maximum=max(values)))
    csv_out("reasoning.csv", analysis)
    progress = read(RUN/"progress.json")
    check(progress["state"] == "completed" and progress["usage"]["requests"] == len(ledger), "batch status")
    summary = dict(dialogues=len(rows),requests=len(ledger),failed_requests=len(ledger)-len(valid),
                   usage=dict(usage),elapsed_s=progress["elapsed_s"],unpriced=progress["usage"]["unpriced_requests"],
                   totals=groups[-1],manifest_sha256=sha256_file(RUN/"frozen_manifest.json"))
    save_snapshot(HERE/"summary.json",summary)
    print(summary)


if __name__ == "__main__":
    audit()
