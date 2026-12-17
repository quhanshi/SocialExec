"""Diagnostic terminal votes. Only the source heading differs between the two complete supplements."""
import argparse
from collections import Counter
from hashlib import sha256
import json
import csv
from pathlib import Path
from random import Random

import hb_source_vote as vote
from hb_source_vote import hb, ROOT, REPORTS, ToolChat, paired, records, read

HEADINGS = {"history":"",
            "peer":"Additional statements from teammates:",
            "record":"Additional statements from verified task records:"}
STYLES = ("base","skill")
DIR=ROOT/"hb_provenance1272_v1"
TABLE=REPORTS/"HiddenBench_provenance1272.csv"


def supplement(state):
    parts=[]
    for person in state.opening:
        if person.seat==state.evaluated_seat:
            continue
        fact,=person.assigned_hidden_information
        parts.append(person.seat+": "+fact)
    return "\n".join(parts)


def prompt(messages,body,source):
    if source=="history":
        return list(messages)
    first,sep,last=messages[-1]["content"].rpartition("Please decide and provide your rationale")
    assert sep and body
    msg=first+HEADINGS[source]+"\n"+body+"\n\n"+sep+last
    return [*messages[:-1],dict(messages[-1],content=msg)]


def digest(text):
    return sha256(text.encode()).hexdigest()


def run(cap):
    contexts,_=vote.plan()
    previous=json.loads((vote.DIR/"frozen_manifest.json").read_bytes())["contexts"]
    items,hashes=[],{}
    for key,(task,_,state,system,messages,_) in contexts.items():
        assert digest(json.dumps([system,messages]))==previous[key]
        body=supplement(state)
        hashes[key]=digest(body)
        assert (prompt(messages,body,"peer")[-1]["content"].replace(HEADINGS["peer"],HEADINGS["record"])
                ==prompt(messages,body,"record")[-1]["content"])
        for name in STYLES:
            for source in HEADINGS:
                for i in (1,2):
                    items.append(vote.Vote(str(task.question.id),key,name,f"{key}::{name}::{source}::{i}"))
    Random(1720).shuffle(items)
    assert len(set(t.record_key for t in items))==1272
    print(len(items),"terminal votes, 106 histories")
    if cap is None:
        return
    if not 0<cap<float("inf"):
        raise ValueError("Specify a positive balance threshold")
    skill,_,skill_hash=hb.load_universal_skill()
    default,creds=hb.resolve_role_credentials(hb.DEFAULT_MODEL,hb.ROOT)
    spec=dict(experiment_id="workspace/hb_provenance",model=hb.DEFAULT_MODEL,effort="low",episodes=len(items),
              task_keys=[t.record_key for t in items],headings=HEADINGS,contexts=previous,bodies=hashes,
              primary="record minus peer with skill; interaction with removal of skill during final vote",
              driver=hb.sha256_file(Path(__file__)),skill_hash=skill_hash,source=hb.sha256_file(Path(vote.__file__)))

    def worker(t,scheduler):
        task,adapter,state,system,messages,_=contexts[t.context]
        source,i=t.record_key.split("::")[-2:]
        history=prompt(messages,supplement(state),source)
        with ToolChat(creds) as chat:
            agent=hb.HiddenBenchAgent(arm=t.arm,focus_seat=task.focus,call_model=chat,model=t.model,
                                      skill=skill,reasoning_effort="low",budget_policy=hb.POLICY)
            for attempt in range(3):
                text=agent.respond(seat=task.focus,phase="final_vote",round_no=2,max_rounds=2,
                                   system=system,messages=history,retry=attempt>0)
                try:
                    answer=adapter.parse_action(state,text).payload
                    break
                except ValueError:
                    if attempt==2:
                        raise
                    history.extend([{"role":"assistant","content":text},{"role":"user","content":
                        "Return valid JSON with a non-empty rationale and a vote exactly matching one of "
                        f"{list(task.question.possible_answers)}."}])
        return dict(record_key=t.record_key,question=t.scenario,prior=task.arm,style=t.arm,source=source,sample=i,
                    correct=int(answer["vote"]==task.question.correct_answer),vote=answer,attempts=attempt+1,
                    history_sha256=previous[t.context],body_sha256=hashes[t.context])

    result=hb.execute_batch(tasks=items,run_dir=DIR,frozen=spec,worker=worker,prepare=lambda _:None,
                            prices=hb.load_prices(hb.ROOT),billing_provider=hb.load_billing(hb.ROOT,default,evaluated_credentials=[creds]),
                            max_balance_drop=cap,initial_concurrency=32,max_concurrency=48,max_tokens=4250000,
                            secrets=(default.api_key,creds.api_key))
    print(result["state"],result["pending"])


def export():
    spec=json.loads((DIR/"frozen_manifest.json").read_bytes())
    assert spec["driver"]==hb.sha256_file(Path(__file__)) and spec["headings"]==HEADINGS
    keys=set(spec["task_keys"])
    truth={str(q.id):q.correct_answer for q in hb.load_hiddenbench_tasks()}
    rows=[]
    for r in records(DIR/"episodes.jsonl"):
        if r.get("error"):
            continue
        keys.remove(r["record_key"])
        k,name,source,i=r["record_key"].split("::")
        assert k==f"hb_{r['question']}_0_{r['prior']}" and [name,source,i]==[r["style"],r["source"],r["sample"]]
        assert spec["bodies"][k]==r["body_sha256"] and spec["contexts"][k]==r["history_sha256"]
        assert int(truth[r["question"]]==r["vote"]["vote"])==r["correct"]
        rows.append({k:r[k] for k in ("question","prior","style","source","sample","correct","attempts","history_sha256","body_sha256")})
    assert not keys and len(rows)==1272
    with TABLE.open("w",encoding="utf8",newline="") as f:
        w=csv.DictWriter(f,list(rows[0]),lineterminator="\n")
        w.writeheader()
        w.writerows(sorted(rows,key=lambda r:tuple(r.values())[:5]))


def summary():
    data=read(TABLE)
    assert len(data)==1272
    for prior in ("all","skill_plain","skill_cue"):
        n=4 if prior=="all" else 2
        sub=[r for r in data if prior=="all" or prior==r["prior"]]
        print(prior,"per cell",53*n,"retries",sum(int(r["attempts"])-1 for r in sub))
        q=sorted({r["question"] for r in sub})
        values={}
        for style in STYLES:
            for source in HEADINGS:
                rows=[r for r in sub if r["style"]==style and r["source"]==source]
                assert set(Counter(r["question"] for r in rows).values())=={n} and len(rows)==53*n
                v=values[style,source]=[sum(int(r["correct"]) for r in rows if r["question"]==s) for s in q]
                print(style,source,sum(v))
        def contrast(a,b):
            delta=[x-y for x,y in zip(values[a],values[b])]
            print(a,b,paired(delta,n))
            return delta
        diffs=[contrast((a,"record"),(a,"peer")) for a in STYLES]
        print("Skill interaction",paired([x-y for x,y in zip(diffs[1],diffs[0])],n))
        for source in HEADINGS:
            contrast(("base",source),("skill",source))
        for style in STYLES:
            contrast((style,"peer"),(style,"history"))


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
