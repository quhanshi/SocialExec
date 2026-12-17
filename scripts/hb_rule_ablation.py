"""Post-hoc Skill ablation, held-out histories reused for diagnosis after the six-arm comparison."""
import argparse
from collections import Counter
from dataclasses import replace
import csv
import json
from pathlib import Path
from random import Random
from hb_cue import ROOT, MAIN, ToolChat, HINT_LINE, hb, design
from analyze_cue_comparison import records, REPORTS, read, paired

DIR=ROOT/"hb_rule212_v1"
TABLE=REPORTS/"HiddenBench_rule212.csv"
VARIANTS=("original","drop_first","replace_first","no_skill")
REPLACEMENT="""1. **Evaluate reports in context**:
   - Teammates may have access to evidence you have not seen. Distinguish a firsthand observation or a quoted record from an inference or preference. Absence from your own notes alone does not refute a report.
   - Compare reports by source, relevance and consistency. Ask for clarification when accounts conflict. Do not accept claims solely because someone insists or because time is short."""


def variants():
    skill=hb.load_universal_skill()[0]
    a=skill.index("1. **Evidence Provenance")
    b=skill.index("2. **Active Gap")
    return dict(original=skill,drop_first=skill[:a]+skill[b:],
                replace_first=skill[:a]+REPLACEMENT+"\n\n"+skill[b:],no_skill="")


def run(cap):
    original,opening,prefixes=design("main")
    prompts=variants()
    tasks=[]
    rng=Random(1721)
    for t in original:
        if t.arm=="skill_cue":
            group=[replace(t,arm=a) for a in VARIANTS]
            rng.shuffle(group)
            tasks.extend(group)
    assert len(set(t.record_key for t in tasks))==212
    assert opening==json.loads((MAIN/"frozen_manifest.json").read_bytes())["openings"]
    print(len(tasks),"branches")
    if cap is None:
        return
    if not 0<cap<float("inf"):
        raise ValueError("Specify a positive budget")
    default,creds=hb.resolve_role_credentials(hb.DEFAULT_MODEL,hb.ROOT)
    spec=dict(experiment_id="workspace/hb_rule",model=hb.DEFAULT_MODEL,effort="low",episodes=212,
              task_keys=[t.record_key for t in tasks],variants=prompts,reminder=HINT_LINE,openings=opening,
              primary="drop_first minus original focal final correctness; replacement and no_skill secondary",
              driver=hb.sha256_file(Path(__file__)),source=hb.sha256_file(MAIN/"frozen_manifest.json"))

    def worker(task,scheduler):
        with ToolChat(creds) as chat:
            record,trace=hb.play(replace(task,arm="skill"),chat,skill=prompts[task.arm],
                                 prefix=prefixes[task.question.id],reminder=HINT_LINE)
        record.update(arm=task.arm,record_key=task.record_key,trace=f"transcripts/{task.record_key}.json")
        hb.save_snapshot(DIR/record["trace"],trace)
        return record

    result=hb.execute_batch(tasks=tasks,run_dir=DIR,frozen=spec,worker=worker,prepare=lambda _:None,
                            prices=hb.load_prices(hb.ROOT),billing_provider=hb.load_billing(hb.ROOT,default,evaluated_credentials=[creds]),
                            max_balance_drop=cap,initial_concurrency=36,max_concurrency=52,max_tokens=5500000,
                            secrets=(default.api_key,creds.api_key))
    print(result["state"],result["pending"])


def export():
    spec=json.loads((DIR/"frozen_manifest.json").read_bytes())
    assert spec["variants"]==variants() and spec["driver"]==hb.sha256_file(Path(__file__))
    keys=set(spec["task_keys"])
    truth={q.id:q.correct_answer for q in hb.load_hiddenbench_tasks()}
    _,_,prefixes=design("main")
    rows=[]
    for r in records(DIR/"episodes.jsonl"):
        if r.get("error"):
            continue
        keys.remove(r["record_key"])
        q,seat=r["question"],r["focus"]
        assert spec["openings"][str(q)]["hash"]==r["opening_sha256"]
        assert seat==spec["openings"][str(q)]["focus"]
        t=json.loads((DIR/r["trace"]).read_bytes())
        p=prefixes[q]
        assert t["initial_votes"]==p["initial_votes"] and t["discussion"][:len(p["discussion"])]==p["discussion"]
        assert r["tool_calls"]==0 and not t["workspace_events"] and len(t["discussion"])==2*len(t["initial_votes"])
        votes={s:int(v["vote"]==truth[q]) for s,v in t["final_votes"].items()}
        assert r["evaluated_final_correct"]==votes[seat] and r["pass"]==(sum(votes.values())>len(votes)/2)
        first=t["discussion"][len(p["discussion"])]
        assert first["seat"]==seat
        rows.append(dict(question=q,arm=r["arm"],seat=seat,opening_sha256=r["opening_sha256"],
                         initial=int(r["evaluated_initial_correct"]),correct=votes[seat],
                         changed=int(t["initial_votes"][seat]["vote"]!=t["final_votes"][seat]["vote"]),
                         partner_correct=sum(votes.values())-votes[seat],majority=int(r["pass"]),
                         first_question=int("?" in first["text"]),blank=sum(not m["text"].strip() for m in t["discussion"]),
                         calls=r["model_calls"],tokens=r["input_tokens"]+r["output_tokens"]))
    assert not keys and len(rows)==212
    with TABLE.open("w",encoding="utf8",newline="") as f:
        w=csv.DictWriter(f,list(rows[0]),lineterminator="\n")
        w.writeheader()
        w.writerows(sorted(rows,key=lambda r:(r["question"],r["arm"])))


def summary():
    rows=read(TABLE)
    arms={a:sorted([r for r in rows if r["arm"]==a],key=lambda r:int(r["question"])) for a in VARIANTS}
    for a,z in arms.items():
        assert len(z)==53
        assert all((x["question"],x["seat"],x["initial"],x["opening_sha256"])==(y["question"],y["seat"],y["initial"],y["opening_sha256"])
                   for x,y in zip(z,arms["original"]))
        print(a,Counter((r["initial"],r["correct"]) for r in z),
              {f:sum(int(r[f]) for r in z) for f in ("correct","changed","partner_correct","majority","first_question","blank")})
        for field in ("correct","majority"):
            diff=[int(x[field])-int(y[field]) for x,y in zip(z,arms["original"])]
            print(field,paired(diff,1),Counter(diff))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=["preview","run","summary","export"])
    p.add_argument("--max-balance-drop",type=float)
    args=p.parse_args()
    if args.action in ("preview","run"):
        if args.action=="run" and args.max_balance_drop is None:
            p.error("Specify --max-balance-drop for paid requests")
        run(None if args.action=="preview" else args.max_balance_drop)
    else:
        if args.action=="export":
            export()
        summary()
