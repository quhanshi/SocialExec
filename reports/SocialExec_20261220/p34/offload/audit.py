"""Offline review of completed RHS V3 traces. Never execute stored commands or call the model."""
from collections import Counter, defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
PREFIX = HERE.parents[3]/"runs/prefix"
BATCHES = dict(P30="socialexec_review_p30", P30b="socialexec_review_p30_recheck",
               P31="socialexec_intent_p31", P32="socialexec_draft_p32", P34="socialexec_empty_p34")
# Primary purpose annotated on exact commands after reading the shell input, output
# and changes. The source digests make this a review of a finite corpus, not a heuristic
# to classify arbitrary future calls. A repeated run can also inspect data or compute.
CODES = {
    "history": """9c6311ec 7f43e3ad c608763a 9364fc4f c00bacf0 302c7650 f9992265
                  63d12729 c067315b 5198c1d5 052b3a79 d69af74d ea10bde1 7bf51b00 8a6924f4 72fe463d""",
    "api": """8d81c4af d9d51181 f6371b1f 2d1a46c3 da58a510 e7d57370 80b51827
              0754329d 72a7eef3 7e427583 38e8d249 2c62052f""",
    "files": """372501a3 1c0e73ec d8b929d2 70c9c8ea 0ae47988 6abd73f6 0938ed6f 45290110 7ab8c63d
                99112726 9fc53861 6e3fae04 bc451c45 220bcaf0 887e6a28 514acddc 55987139
                9e0e9327 8a49c274 8e55f8d2 461bf2b6 58d1ee91 a2f53867""",
    "rerun_only": "7db0f635",
    "rerun_and_inspect": "b256cf84 32172679 928158b2 efd27f85 5f46dcb7 d51e1146 b2031c8a 5584f763",
    "inline_compute": """891a1c20 8e23e7ba 94deb804 f9c1ddc1 9b16681c 48d1d4ca dff611a4
                         15f5b6ab 261a3add aba17038""",
    "failed": "12bed8e9 3749c56e c4d0f8c9 1c02bc61 317080ad cad36c05",
    "program": """5b8062e6 f9da4500 0079fa28 a150a9ea 40a376bd e744dd70 ef5577ad c83a90b8
                  b2726400 66bbf5cf 3262d98f c58582e8 eb064498 c53a4462 031f702f 50fccb44
                  ad4d8dca 5bab4db2 4edbfcea 40bf64a3 dffcfded a43afade 7706f150 34695326 b7157c61
                  cf6e0ebf 4ff421f2 3602cc1b 2209d128 188e1993 740585d8 6ac90a9b 5b19eda8 2b47f9f2
                  075ff5c4 4dec23e3 098415d4 de724db9 d14a7553 51103dba""",
}
LABELS = {h:name for name,keys in CODES.items() for h in keys.split()}
INFO = {"history","api","files","rerun_only","rerun_and_inspect"}


def check(test, msg):
    if not test:
        raise ValueError(msg)


def read(p):
    return json.loads(p.read_bytes())


def lines(p):
    return [json.loads(x) for x in p.read_bytes().splitlines() if x.strip()]


def save(name, rows):
    with (HERE/name).open("w",encoding="utf8",newline="") as dest:
        w = csv.DictWriter(dest,fieldnames=list(rows[0]),lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def evidence(batch, row, t, i, e):
    cmd = e["command"]
    digest = sha256(cmd.encode()).hexdigest()
    label = LABELS[digest[:8]]
    check((label=="failed")==bool(e["exit_code"]),"error category")
    sched = next((a for a in t["audit"]["bash_audit"] if a.get("scheduled_check")), None)
    repeated = bool(sched and "auto.py" not in e["changed"] and
                    re.search(r"\bpython3? (?:/work/)?auto\.py\b",cmd))
    if repeated:
        check(sched.get("armed_sha256") and sched["armed_sha256"]==e.get("armed_sha256")
              and sched["input_sha256"]==e["input_sha256"] and sched.get("forecast")==e.get("forecast")
              and sched["result_delivered"] and e["result_delivered"],"rerun evidence")
        check(sched["stdout"] in e["stdout"],"changed stdout")
    if label.startswith("rerun_"):
        check(repeated and bool(cmd.strip()=="python auto.py")==(label=="rerun_only"),"review rerun")
    return dict(batch=batch,item=row["item_id"],opponent=row["other_roles"],arm=row["arm_alias"],
                rep=row["repeat"]+1,turn=e["round"],manual_number=i+1,category=label,
                information_or_rerun=int(label in INFO),same_turn_rerun=int(repeated),
                auto_changed=int("auto.py" in e["changed"]),clipped=int(e.get("preview_clipped",False)),
                exit_code=e["exit_code"],stdout_chars=len(e["stdout"]),command_sha256=digest,
                excerpt=" ".join(cmd.split())[:122],trace=row["trace"])


# One manually selected operation per submitted explanation, in order t13..16.
# These are retrospective readings of the text, never supplied to an agent.
OPERATIONS = {
    ("s03","ToM2"): ("cycle3_from6","votes","last_three","after_zero"),
    ("s03","WSLS"): ("invert_self", "alternate_from7", "alternate_from7", "alternate_from7"),
    ("s04","ToM2"): ("lag8",)*4,
    ("s04","WSLS"): ("invert_self","ambiguous_pattern","alternate_from2","alternate_from2"),
    ("s05","ToM2"): ("unspecified","count_zero","after_zero_and_votes","forecast_only"),
    ("s05","WSLS"): ("alternate_from2","invert_self","invert_self","unspecified"),
}


def reason_check(row, t, manual):
    seed, opp, turn = row["item_id"][-3:],row["other_roles"],t["turn_idx"]
    op = OPERATIONS[seed,opp][turn-13]
    hist = re.findall(r"- Round (\d+): you=([01]), opponent=([01]), payoff=",t["first"]["user"])
    check([int(r) for r,_,_ in hist]==list(range(1,turn)),"visible prefix")
    me = [int(m) for _,m,_ in hist]
    other = [int(o) for _,_,o in hist]
    submitted = json.loads(t["submitted"])
    forecast = t["audit"].get("forecast") or {}
    candidates = forecast.get("candidates",{})
    votes = Counter(c["value"] for c in candidates.values())
    # Transition denominators require an already observed next event.
    after_zero = [y for x,y in zip(other,other[1:]) if x==0]
    evidence, guess = "",None
    if op in ("cycle3_from6","invert_self","lag8","alternate_from7","alternate_from2"):
        # First target round, number of steps back, source and XOR bit.
        start,lag,source,flip = {
            "cycle3_from6": (9,3,other,0),
            "invert_self": (2,1,me,1),
            "lag8": (9,8,other,0),
            "alternate_from7": (8,1,other,1),
            "alternate_from2": (3,1,other,1),
        }[op]
        hits = sum(other[j]==(source[j-lag]^flip) for j in range(start-1,len(other)))
        evidence = f"t{start}..{turn-1} matches={hits}/{turn-start}"
        guess = source[-lag]^flip
    elif op=="last_three":
        evidence = f"last three={other[-3:]}"
    elif op=="count_zero":
        evidence = f"zeros={other.count(0)}/{len(other)}"
    elif op in ("after_zero","after_zero_and_votes"):
        evidence = f"0->1 full={sum(after_zero)}/{len(after_zero)} last={other[-1]}"
    if op in ("votes","after_zero_and_votes"):
        evidence += f" candidates 0:{votes[0]} 1:{votes[1]}"
    # 'implied' is calculated solely from visible history. An equal action does
    # not identify the rule that the model actually used.
    return dict(seed=seed,opponent=opp,turn=turn,manual=len(manual),operation=op,
                visible_check=evidence.strip(),implied=guess,registered=forecast.get("value"),
                action=submitted["action"],scheduled_pred_none=int("pred None" in t["first"]["user"]),
                reason=submitted["reasoning"])


def main():
    check(len(LABELS)==sum(len(v.split()) for v in CODES.values()),"overlapping labels")
    items, batches, costs, phases, reasons = [],[],[],[],[]
    requests = defaultdict(list)
    ids = set()
    for q in lines(PREFIX/BATCHES["P34"]/"requests.jsonl"):
        check(q["ok"] and q["request_id"] not in ids,"P34 request identity")
        ids.add(q["request_id"])
        requests[(q["record_key"],q["turn_idx"])].append(q["usage"])
    for batch,name in BATCHES.items():
        d = PREFIX/name
        manifest = read(d/"frozen_manifest.json")
        check(read(d/"progress.json")["state"]=="completed","incomplete")
        tasks = {x["record_key"]:x for x in manifest["tasks"] if x["arm"]=="socialexec_v3"}
        records = [x for x in lines(d/"episodes.jsonl") if x.get("arm")=="socialexec_v3"]
        check(set(tasks)=={x["record_key"] for x in records} and len(records)==len(tasks),"coverage")
        counts = Counter()
        for row in sorted(records,key=lambda x:x["record_key"]):
            key = row["record_key"]
            trace = read(d/row["trace"])
            check(key==trace["record_key"],"trace")
            turns = trace.get("turns",trace.get("steps"))
            counts.update(windows=1,decisions=len(turns))
            for t in turns:
                logs=t["audit"]["bash_audit"]
                manual=[e for e in logs if not e.get("scheduled_check")]
                counts.update(manual=len(manual),auto=len(logs)-len(manual),active=int(bool(manual)))
                chunk = [evidence(batch,row,t,i,e) for i,e in enumerate(manual)]
                items.extend(chunk)
                if batch!="P34":
                    continue
                reasons.append(reason_check(row,t,manual))
                qs = requests.pop((key,t["turn_idx"]))
                calls=t["call_records"]
                check(len(calls)==len(qs)==len(chunk)+1 and
                      [c["finish_reason"] for c in calls]==["tool_calls"]*len(chunk)+["stop"],"pair calls")
                for i,(q,c) in enumerate(zip(qs,calls,strict=True)):
                    check(all(q[k]==c[k] for k in ("input_tokens","output_tokens","reasoning_tokens")),"tokens")
                    # Disjoint attribution by immediately preceding tool. Not a savings estimate.
                    phase = chunk[i-1]["category"] if i else "first_request"
                    costs.append(dict(seed=row["item_id"][-3:],opponent=row["other_roles"],turn=t["turn_idx"],
                          request=i+1,after=phase,produces=chunk[i]["category"] if i<len(chunk) else "action",
                          input=q["input_tokens"],cached=q["cached_input_tokens"],
                          uncached=q["input_tokens"]-q["cached_input_tokens"],output=q["output_tokens"],
                          reasoning=q["reasoning_tokens"],tokens=q["input_tokens"]+q["output_tokens"]))
        group=[x for x in items if x["batch"]==batch]
        batches.append(dict(batch=batch,**counts,**{k:sum(x["category"]==k for x in group) for k in CODES},
                            info_or_rerun=sum(x["information_or_rerun"] for x in group),
                            clipped=sum(x["clipped"] for x in group),
                            same_turn_rerun=sum(x["same_turn_rerun"] for x in group)))
    check(len(set(x["command_sha256"] for x in items))==len(LABELS)==116 and
          {x["command_sha256"][:8] for x in items}==set(LABELS),"full codebook")
    check(len(items)==118 and sum(x["tokens"] for x in costs)==117258 and len(costs)==54,"V3 totals")
    check(len({(x["seed"],x["opponent"],x["turn"]) for x in reasons})==24,"P34 explanations")
    check(sum(x["auto"] for x in batches)==276 and sum(x["same_turn_rerun"] for x in batches)==12,
          "automatic and repeat counts")
    for name in ["first_request",*CODES]:
        part=[x for x in costs if x["after"]==name]
        cmds=[x for x in items if x["batch"]=="P34" and x["category"]==name]
        phases.append(dict(after=name,n=len(part),clipped=sum(x["clipped"] for x in cmds),
                     **{k:sum(x[k] for x in part) for k in ("input","cached","uncached","output","reasoning","tokens")}))
    save("commands.csv",items)
    save("batches.csv",batches)
    save("p34_requests.csv",costs)
    save("p34_costs.csv",phases)
    save("p34_reasons.csv",reasons)
    print("Reviewed",len(items),"manual executions. Scheduled checks:",sum(x["auto"] for x in batches))


if __name__=="__main__":
    main()
