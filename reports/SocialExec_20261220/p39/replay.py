"""Same-input, same-source Docker comparison using only the reviewed P36 programs. No model."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p36 import rollout as ref
from reports.SocialExec_20261220.p36.run import check, p

HERE = Path(__file__).resolve().parent
NEW = "socialexec_v43"
ARMS = (ref.ARM,NEW)


def submit(file):
    code = file["text"]
    check(not file["clipped"] and sha256(code.encode()).hexdigest()==file["sha256"],"code digest")
    check(code.endswith("\n") and "\nPY\n" not in code,"command framing")
    return "python -m w <<'PY'\n"+code+"PY"


def same_forecast(actual,expected):
    if not expected:
        check(not actual,"unexpected forecast")
        return
    check({k:v for k,v in actual.items() if k not in ("groups","reversed_args")}==expected,"prediction drift")
    if "groups" in actual:
        names = [n for g in actual["groups"] for n in g]
        check(sorted(names)==sorted(actual["candidates"]) and actual["groups"][0][0]==actual["primary"],"grouping")


def replay(key):
    seed,opp,arm = key
    source,history,turns,program,_,meta,guest = ref.load(seed,opp)
    prior,receipt_rows = [],[]
    def fake(model,system,messages,**opts):
        if not seen:
            check(system.startswith(native_system) and messages[0]["content"].startswith(native_body),"native prompt")
            seen.append((system,messages[0]["content"]))
        if commands:
            return dict(text="",tool_calls=[dict(name="bash",id="preflight",input=dict(command=commands.pop(0)))],
                        finish_reason="tool_calls",usage=dict(input_tokens=1,output_tokens=1))
        return dict(text=t["submitted"],tool_calls=[],finish_reason="stop",usage=dict(input_tokens=1,output_tokens=1))

    agent=p.build_social_tom_agent(method_id=arm,benchmark="rhs",episode_key="replay",seat_name=ref.SEAT,
                                    call_model=fake,model="offline",reasoning_effort="low",semaphore=None,
                                    docker_image=ref.IMAGE)
    if arm==ref.ARM:
        check(agent.workspace.manifest()==guest,"historical workspace")
    seat = p.SEATS["rhs"]()
    with p.replay(source,history,prior_views=prior) as (adapter,state):
        check(p._digest(prior)==meta["prior_views_sha256"],"prefix")
        for v in prior:
            agent.workspace.begin_turn(**deepcopy(v))
        for n,t in enumerate(turns,13):
            view=p._snapshot(adapter,state,ref.SEAT)
            check(t["visible_sha256"]==p._digest(asdict(view.view)),"visible input")
            native_system,messages=seat.render_turn_prompt(view,ref.SEAT)
            native_body=messages[0]["content"]
            # Only successful registrations. Do not replay arbitrary exploratory shell commands.
            commands,seen=[],[]
            if n==13:
                commands.append(submit(program))
            if any(e.get("trial_event")=="stage" for e in t["audit"]["bash_audit"]):
                commands.append(submit(t["files"]["trial.py"]))
            result=agent.decide_turn(adapter=seat,state=view,seat_name=ref.SEAT,turn_idx=n,tag_prefix="offline")
            check(not commands and result.action and not result.repair_attempted,"replay failed")
            audit=result.audit
            for field in ("forecast","trial_forecast"):
                same_forecast(audit[field],t["audit"][field])
            for field in ("forecast_feedback","paired_feedback","review_due"):
                check(audit[field]==t["audit"][field],"online drift")
            system,body=seen[0]
            check(all(bad not in system+body for bad in ("WSLS","ToM2","q_truth","b_truth",f"Round {n}: you=")),
                  "unexpected privileged information")
            entries=audit["bash_audit"]
            check(all(e["result_delivered"] and e["exit_code"]==0 for e in entries),"tool failure")
            fc=audit["forecast"]
            receipt_rows.append(dict(seed=seed,opponent=opp,turn=n,arm=arm,
                                    system_chars=len(system)-len(native_system),user_chars=len(body)-len(native_body),
                                    extra_chars=len(system)+len(body)-len(native_system)-len(native_body),
                                    active=fc["value"],trial=(audit["trial_forecast"] or {}).get("value"),
                                    warnings=" ".join(fc.get("reversed_args",[])),
                                    duplicates=len(fc["candidates"])-len(fc.get("groups",fc["candidates"])),
                                    review=int(audit["review_due"]),tool_calls=result.budget["tool_calls"]))
            check(p.branch(adapter,state,result.action)==t["outcome"],"native transition")
    print(*key,"matched",flush=True)
    return receipt_rows


def main():
    with ThreadPoolExecutor(max_workers=2) as pool:
        rows=[r for block in pool.map(replay,[(*k,a) for k in ref.PIN for a in ARMS]) for r in block]
    data={}
    for arm in ARMS:
        group=[r for r in rows if r["arm"]==arm]
        data[arm]={k:sum(x[k] for x in group) for k in ("system_chars","user_chars","extra_chars","tool_calls","duplicates")}
        data[arm].update(n=len(group),trials=sum(r["trial"] is not None for r in group),
                         alerts=sum(bool(r["warnings"]) for r in group))
        check(len(group)==24 and data[arm]["trials"]==15,"case coverage")
    check(data[NEW]["alerts"]==4 and data[NEW]["duplicates"]==4,"expected archived symptoms")
    check(data[NEW]["tool_calls"]==data[ref.ARM]["tool_calls"],"same execution budget")
    csv_report(HERE/"replay.csv",rows)
    (HERE/"replay.json").write_text(json.dumps(data,indent=2)+"\n",encoding="utf-8")
    print(data)


if __name__=="__main__":
    main()
