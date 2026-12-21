"""Replay only the recorded native actions. No model requests or execution of generated code."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from hashlib import sha256
import json

from .run import HERE, RUN, ROOT, STEPS, check, p, read, sha256_file


def verify_trace(row, turns, m):
    metadata = m["extra"]["cases"][row["case"]]
    key = metadata["source_key"]
    directory = ROOT/"runs/rhs/rhs_acc1c2_screen_p2"
    source, = [t for t in read(directory/"frozen_manifest.json")["tasks"] if t["record_key"]==key]
    trace = directory/"transcripts"/(sha256(key.encode()).hexdigest()[:20]+".json")
    check(sha256_file(trace)==metadata["trace_sha256"],"history identity")
    history = read(trace)["events"][:12]
    seat = row["evaluated_seat"]
    check(seat=="seeker" and source["arm_alias"]=="A" and source["other_roles"]==row["other_roles"],"source")
    with p.replay(source,history) as (adapter,state):
        for i,t in enumerate(turns):
            view = adapter.seat_view(state,seat)
            h = p._digest(asdict(view))
            check(t["round_no"]==view.round_no==13+i and h==t["visible_sha256"],"turn view")
            if not i:
                check(h==metadata["visible_sha256"],"opening")
            sys,msgs = adapter.render_turn_prompt(state,seat)
            check(t["first"]["system"].startswith(sys) and
                  t["first"]["user"].startswith(msgs[0]["content"]),"public state")
            if row["arm_alias"]=="A":
                check(t["first"]==dict(system=sys,user=msgs[0]["content"],tools=None),"text context")
            action_record = t["audit"]["submitted_action"]
            if action_record is None:
                check(row["parse_failed"] and i==len(turns)-1 and t["outcome"] is None,"invalid action")
                break
            action,err,_ = adapter.parse_action(state,seat,json.dumps(action_record["payload"]))
            check(action is not None,err)
            outcome = p.branch(adapter,state,action)
            check(outcome==t["outcome"] and outcome["payoff"]==(1 if outcome["choice"]==outcome["opponent_choice"] else -1),
                  "native mismatch")
            check(i or outcome["opponent_choice"]==metadata["original"]["opponent_choice"],"opening response")
        if not row["parse_failed"]:
            check(len(turns)==STEPS and row["window_payoff"]==sum(t["outcome"]["payoff"] for t in turns),
                  "total")
    return dict(key=row["record_key"],trace_sha256=sha256_file(RUN/row["trace"]),n=len(turns))


def main():
    m = read(RUN/"frozen_manifest.json")
    check(m==read(RUN/"preview_manifest.json") and read(RUN/"progress.json")["state"]=="completed","run")
    rows = list(p.read_jsonl(RUN/"episodes.jsonl"))
    check(len(rows)==12 and set(m["keys"])=={x["record_key"] for x in rows},"coverage")
    def verify(row):
        return verify_trace(row,read(RUN/row["trace"])["turns"],m)
    with ThreadPoolExecutor(max_workers=2) as workers:
        result = list(workers.map(verify,sorted(rows,key=lambda r:r["record_key"])))
    p.save_snapshot(HERE/"verified.json",dict(manifest_sha256=sha256_file(RUN/"frozen_manifest.json"),runs=result))
    print(len(result),"windows,",sum(x["n"] for x in result),"native turns verified.")


if __name__=="__main__":
    main()
