"""Replay only the focal vote with two independent clarifications about information sources."""
import argparse
import csv
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from random import Random
from collections import Counter, defaultdict

from hb_cue import hb, MAIN, ROOT, ToolChat, design
from analyze_cue_comparison import index_clash, paired, OUT, records, REPORTS, read

DIR = ROOT/"hb_sources424_v1"
TABLE = REPORTS/"HiddenBench_sources424.csv"
ACCESS = "Different teammates may have received different information. A detail absent from your list may appear in a teammate's list."
INDEX = "Fact numbers are local to each person. The same number can refer to different statements for different people."
PROMPTS = {"original":"", "access":ACCESS, "index":INDEX, "both":ACCESS+" "+INDEX}


@dataclass(frozen=True)
class Vote:
    scenario: str
    context: str
    arm: str
    record_key: str
    model: str = hb.DEFAULT_MODEL


def plan():
    episodes,_,_ = design("main")
    done={r["record_key"]:r for r in records(MAIN/"episodes.jsonl") if not r.get("error")}
    assert len(done)==318
    contexts,tasks={},[]
    for task in episodes:
        if task.arm not in ("skill_plain","skill_cue"):
            continue
        r=done[task.record_key]
        adapter,state,digest=hb.opening(task)
        trace=json.loads((MAIN/r["trace"]).read_bytes())
        assert digest==r["opening_sha256"] and r["focus"]==task.focus
        for seat in state.seats:
            adapter.execute_action(state,adapter.parse_action(state,json.dumps(trace["initial_votes"][seat])))
        for m in trace["discussion"]:
            assert state.current_seat==m["seat"] and state.round_no==m["round"]
            adapter.execute_action(state,adapter.parse_action(state,m["text"]))
        assert state.phase=="final_vote"
        # Final ballots are private. Move only the voting cursor, never insert any other ballot into the prompt.
        state.final_votes = {name:state.initial_votes[name] for name in state.seats[:state.seats.index(task.focus)]}
        system,*history=adapter.messages(state,task.focus)
        assert state.histories[task.focus]==[system,*history[:-1]]
        contexts[task.record_key]=(task,adapter,state,system["content"],history,index_clash(trace))
        for a in PROMPTS:
            tasks.append(Vote(str(task.question.id),task.record_key,a,task.record_key+"::"+a))
    assert len(tasks)==424
    Random(1719).shuffle(tasks)
    return contexts,tasks


def run(cap):
    contexts,tasks=plan()
    print(len(tasks),"votes",len(contexts),"histories")
    if cap is None:
        return
    if not 0<cap<float("inf"):
        raise ValueError("Supply a positive balance drop in USD")
    default,creds=hb.resolve_role_credentials(hb.DEFAULT_MODEL,hb.ROOT)
    skill,_,skill_hash=hb.load_universal_skill()
    frozen=dict(experiment_id="workspace/hb_sources",episodes=len(tasks),model=hb.DEFAULT_MODEL,effort="low",
                primary="both minus original, focal accuracy averaged over both histories by question",
                task_keys=[t.record_key for t in tasks],prompts=PROMPTS,skill_hash=skill_hash,
                driver=hb.sha256_file(Path(__file__)),source=hb.sha256_file(MAIN/"frozen_manifest.json"),
                contexts={k:sha256(json.dumps([v[3],v[4]]).encode()).hexdigest() for k,v in contexts.items()})

    def worker(t,scheduler):
        task,adapter,state,system,messages,clash=contexts[t.context]
        extra=PROMPTS[t.arm]
        with ToolChat(creds) as chat:
            agent=hb.HiddenBenchAgent(arm="skill",focus_seat=task.focus,call_model=chat,model=t.model,
                        reasoning_effort="low",skill=skill.rstrip()+"\n\n"+extra if extra else skill,budget_policy=hb.POLICY)
            history=list(messages)
            for attempt in range(3):
                text=agent.respond(seat=task.focus,phase="final_vote",round_no=2,max_rounds=2,
                                   system=system,messages=history,retry=attempt>0)
                try:
                    vote=adapter.parse_action(state,text).payload
                    break
                except ValueError:
                    if attempt==2:
                        raise
                    history.extend([{"role":"assistant","content":text},{"role":"user","content":
                        "Return valid JSON with a non-empty rationale and a vote exactly matching one of "
                        f"{list(task.question.possible_answers)}."}])
        return dict(record_key=t.record_key,question=t.scenario,context=t.context,prior=task.arm,arm=t.arm,
                    correct=int(vote["vote"]==task.question.correct_answer),clash=clash,vote=vote,attempts=attempt+1,
                    history_sha256=frozen["contexts"][t.context])

    result=hb.execute_batch(tasks=tasks,run_dir=DIR,frozen=frozen,worker=worker,prepare=lambda _:None,
                            prices=hb.load_prices(hb.ROOT),billing_provider=hb.load_billing(hb.ROOT,default,evaluated_credentials=[creds]),
                            max_balance_drop=cap,initial_concurrency=28,max_concurrency=42,max_tokens=2100000,
                            secrets=(default.api_key,creds.api_key))
    print(result["state"],result["pending"])


def export():
    spec=json.loads((DIR/"frozen_manifest.json").read_bytes())
    assert spec["prompts"]==PROMPTS and spec["driver"]==hb.sha256_file(Path(__file__))
    keys=set(spec["task_keys"])
    rows=[]
    truth={str(q.id):q.correct_answer for q in hb.load_hiddenbench_tasks()}
    for r in records(DIR/"episodes.jsonl"):
        if r.get("error"):
            continue
        keys.remove(r["record_key"])
        assert spec["contexts"][r["context"]]==r["history_sha256"]
        assert r["correct"]==int(truth[r["question"]]==r["vote"]["vote"])
        rows.append({k:r[k] for k in ("question","prior","arm","history_sha256","clash","correct","attempts")})
    assert not keys
    with TABLE.open("w",newline="",encoding="utf8") as f:
        w=csv.DictWriter(f,list(rows[0]),lineterminator="\n")
        w.writeheader()
        w.writerows(sorted(rows,key=lambda r:(int(r["question"]),r["prior"],r["arm"])))


def summary():
    groups=defaultdict(dict)
    for r in read(TABLE):
        groups[r["question"],r["prior"]][r["arm"]]=r
    assert len(groups)==106 and all(set(v)==set(PROMPTS) and len({r["history_sha256"] for r in v.values()})==1 for v in groups.values())
    for part in ("all","skill_plain","skill_cue","0","1"):
        subset={k:g for k,g in groups.items() if part in ("all",k[1],g["original"]["clash"])}
        print(part,len(subset),{a:sum(int(g[a]["correct"]) for g in subset.values()) for a in PROMPTS})
        if part in ("0","1"):
            continue
        for a,b in (("both","original"),("access","original"),("index","original"),("both","access"),("both","index")):
            ds=Counter()
            flips=Counter()
            for (q,_),g in subset.items():
                d=int(g[a]["correct"])-int(g[b]["correct"])
                ds[q]+=d
                flips[d]+=1
            print(a,b,paired(list(ds.values()),2 if part=="all" else 1),flips)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=["preview","run","summary","export"])
    p.add_argument("--max-balance-drop",type=float)
    args=p.parse_args()
    if args.action in ("preview","run"):
        if args.action=="run" and args.max_balance_drop is None:
            p.error("Supply --max-balance-drop for paid calls")
        run(None if args.action=="preview" else args.max_balance_drop)
    else:
        if args.action=="export":
            export()
        summary()
