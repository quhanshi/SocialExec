"""P34: natural use of the stock V3 workspace vs native text. Only --live calls the gateway."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import asdict, replace
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic

from socialrsi.experiments import social_tom_prefix as p
from socialrsi.experiments.resources import ROOT, sha256_file
from socialrsi.runtime.accounting import decision_scope
from socialrsi.workspace.unified import check_ready

HERE = Path(__file__).resolve().parent
RUN = ROOT/"runs/prefix/socialexec_empty_p34"
ARMS = ("A","SocialExecV3")
MODEL, EFFORT = "deepseek-v4.1-flash-1214","low"
STEPS = 4
LABELS = [f"p2:rhs_{s}:seeker:{opp}:A:13" for i,s in enumerate(("s03","s04","s05"))
          for opp in (("WSLS","ToM2") if i%2==0 else ("ToM2","WSLS"))]
LIMITS = dict(max_tokens=260000,max_balance_drop="0.38")


def check(condition, msg):
    if not condition:
        raise ValueError(msg)


def read(path):
    return json.loads(path.read_bytes())


def plan():
    args = p.parse_args(["--dry-run","--prior-views","--run-dir",str(RUN),"--arms",*ARMS,
                         "--model",MODEL,"--effort",EFFORT,"--concurrency","3","--docker-concurrency","2",
                         *[x for name in LABELS for x in ("--case",name)]])
    prefixes, units, m = p.plan(args)
    caps = dict(max_private_steps_per_turn=4,max_tool_calls_per_turn=4,
                max_model_calls_per_turn=5,max_tokens_per_call=6144)
    tasks = [replace(t,run_mode="p34_empty",budget_policy=replace(t.budget_policy,**caps)) for t in units]
    check(m["docker_image_id"] and not m.get("domain_tools"),"pinned image and no domain tools required")
    check(len(tasks)==len({t.record_key for t in tasks})==12 and m["paired_units"]==6,"pairs")
    check(len({p._digest(pr.visible.history) for pr in prefixes.values()})==6,"duplicate visible history")
    check(all(len(pr.prior_views)==len(pr.history)==12 for pr in prefixes.values()),"prefix")
    m.update(experiment_id="workspace/empty_p34",protocol_version="screen_empty_p34",
             benchmark="rhs",run_mode="p34_empty",tasks=[t.manifest_entry() for t in tasks],
             keys=[t.record_key for t in tasks])
    m["budget"].update(caps)
    m["extra"].update(steps=STEPS,scope="Four new simultaneous decisions from an empty private workspace",
                      limits=LIMITS,concurrency=3,docker_concurrency=2)
    for f in (HERE/"PLAN.md",HERE/"run.py",ROOT/"src/socialrsi/workspace/shell_lib/w/candidates.py"):
        m["hashes"][f.relative_to(ROOT).as_posix()] = sha256_file(f)
    return prefixes, tasks, json.loads(json.dumps(m,default=str))


def snapshot(ws):
    if ws is None:
        return {}
    return {str(k):dict(sha256=sha256(v).hexdigest(),
                        text=v[:16384].decode("utf-8","replace") if str(k).endswith((".py",".sh",".json",".txt")) else None,
                        clipped=len(v)>16384) for k,v in ws.files.items()}


def play(t,pr,m,model,*,semaphore=None,live=False):
    start = monotonic()
    seat, native = t.evaluated_seat,p.SEATS["rhs"]()
    check(pr.payload()==t.item_payload and seat=="seeker","pair key")
    turns, initial = [],[]
    using = t.arm_alias=="SocialExecV3"

    def send(name,system,messages,tools=None,**opts):
        if len(initial)==len(turns):
            check(name==MODEL and opts["reasoning_effort"]==EFFORT,"model")
            check(messages[0]["role"]=="user" and system.startswith(game_system)
                  and messages[0]["content"].startswith(game_user),"seat view changed")
            if using:
                check([tool["name"] for tool in tools or []]==["bash"],"expected Bash")
            else:
                check(not tools and system==game_system and messages==game_messages,"text prompt")
            body = messages[0]["content"]
            if not turns:
                check(body==game_user and len(messages)==1 and not any(term in system+body for term in
                      ("WSLS","ToM2","q_truth","b_truth","Rule B","Rule D","K1","K4","Round 13: you=")),
                      "opening contamination")
            first = dict(system=system,user=body,tools=tools)
            initial.append(deepcopy(first))
            if live and not turns:
                check(p._digest(first)==m["extra"]["opening_hashes"][t.record_key],"opening drift")
        return model(name,system,messages,tools=tools,**opts)

    agent = p.build_social_tom_agent(method_id=t.arm,benchmark="rhs",episode_key="window",seat_name=seat,
             call_model=send,model=MODEL,reasoning_effort=EFFORT,budget_policy=t.budget_policy,
             docker_image=m["docker_image_id"],semaphore=semaphore)
    ws = getattr(agent,"workspace",None)
    check((ws is not None)==using,"capability mismatch")
    if ws is not None:
        check(ws.manifest()==m["shell_workspaces"][t.arm] and ws.compare_forecasts,"unexpected workspace")
        for view in pr.prior_views:
            ws.begin_turn(**deepcopy(view))
        check(not ws.files and not ws.audit,"expected clean start")
    with p.replay(pr.source,pr.history) as (adapter,state):
        check(adapter.seat_view(state,seat)==pr.visible.view,"opening drift")
        for n in range(13,13+STEPS):
            visible = p._snapshot(adapter,state,seat)
            check(visible.decision==n and len(visible.history)==n-1,"cursor")
            game_system,game_messages = native.render_turn_prompt(visible,seat)
            game_user = game_messages[0]["content"]
            with decision_scope(n,n):
                result = agent.decide_turn(adapter=native,state=visible,seat_name=seat,turn_idx=n,tag_prefix="window")
            outcome = p.branch(adapter,state,result.action) if result.action else None
            if not turns and outcome:
                check(outcome["opponent_choice"]==pr.original["opponent_choice"],"opening response")
            audit = result.audit
            check(not audit.get("domain_audit") and not audit.get("maintenance")
                  and not audit.get("program_submitted"),"unexpected support")
            turns.append(dict(turn_idx=n,round_no=n,visible_sha256=p._digest(asdict(visible.view)),
                first=initial[-1],submitted=result.raw_text,call_records=result.call_records,
                budget=result.budget,audit=audit,repair_attempted=result.repair_attempted,
                used_fallback=result.used_fallback,error_category=result.error_category,
                files=snapshot(ws),armed=bool(ws is not None and check_ready(ws.files,ws.audit)),outcome=outcome))
            if outcome is None:
                break
    failed = turns[-1]["outcome"] is None
    trace = "transcripts/"+p._digest(t.record_key)[:20]+".json"
    score = None if failed else sum(s["outcome"]["payoff"] for s in turns)
    row = dict(**t.manifest_entry(),trace=trace,elapsed_s=round(monotonic()-start,3),
               window_payoff=score,parse_failed=failed,decisions=len(turns))
    row.update(p.workspace_episode_metrics(turns))
    row.update({k:sum(s["budget"][k] for s in turns) for k in
                ("input_tokens","output_tokens","reasoning_tokens","model_calls","tool_calls")})
    if live:
        p.save_snapshot(RUN/trace,dict(**row,turns=turns))
    return row,turns


def preview(prefixes,tasks,m):
    check(not (RUN/"frozen_manifest.json").exists(),"already frozen")
    def simulate(t):
        # A separate throwaway workspace checks the tool path without choosing a hypothesis.
        smoke = t.arm_alias==ARMS[1] and t.item_payload["case"]==LABELS[0]
        first = True
        def fake(*args,**kwargs):
            nonlocal first
            calls = []
            if first and smoke:
                cmd = "printf '%s\\n' 'import w' 'print(len(w.moves))' > auto.py && python auto.py"
                calls = [dict(name="bash",id="preflight",input={"command":cmd})]
            first = False
            return dict(text="" if calls else '{"action":0}',tool_calls=calls,
                        finish_reason="tool_calls" if calls else "stop",usage=dict(input_tokens=1,output_tokens=1))
        row,turns = play(t,prefixes[t.item_payload["case"]],m,fake)
        if smoke:
            for i,s in enumerate(turns):
                e, = s["audit"]["bash_audit"]
                check(bool(e.get("scheduled_check"))==bool(i) and e["result_delivered"]
                      and e["stdout"].strip()==str(i+12) and s["armed"],"automatic delivery")
        return row,turns
    with ThreadPoolExecutor(max_workers=2) as pool:
        sims = list(pool.map(simulate,tasks))
    for k in LABELS:
        a,b = [steps for row,steps in sims if row["case"]==k]
        check(len(a)==len(b)==STEPS and all(x["outcome"]==y["outcome"] and x["outcome"]
              and x["visible_sha256"]==y["visible_sha256"] for x,y in zip(a,b)),"control parity")
    openings = {r["record_key"]:turns[0]["first"] for r,turns in sims}
    m["extra"]["opening_hashes"] = {k:p._digest(v) for k,v in openings.items()}
    p.save_snapshot(HERE/"openings.json",openings)
    p.save_snapshot(RUN/"preview_manifest.json",m)
    print("12 clean windows, 48 simulated choices, 3 verified reuses, 0 model requests.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true")
    args = parser.parse_args()
    if (RUN/"progress.json").exists() and read(RUN/"progress.json")["state"]=="completed":
        print("Already complete.")
        return
    prefixes,tasks,m = plan()
    if not args.live:
        return preview(prefixes,tasks,m)
    openings = read(HERE/"openings.json")
    m["extra"]["opening_hashes"] = {k:p._digest(v) for k,v in openings.items()}
    check(m==read(RUN/"preview_manifest.json"),"preflight drift")
    credentials,profiles = p.load_gateway_credentials_checked(tasks)
    profile, = profiles
    billing = p.load_billing(ROOT,credentials,evaluated_credentials=tuple(profiles))
    def worker(t,scheduler):
        with p.ToolChat(profile) as chat:
            row,_ = play(t,prefixes[t.item_payload["case"]],m,chat,
                         semaphore=scheduler.docker_semaphore,live=True)
        print(t.item_id,t.other_roles,t.arm_alias,row["decisions"],row["model_calls"],flush=True)
        return row
    status = p.execute_batch(tasks=tasks,run_dir=RUN,frozen=m,prepare=lambda _:None,worker=worker,
            prices=p.load_prices(ROOT),billing_provider=billing,initial_concurrency=3,max_concurrency=3,
            docker_concurrency=2,show_progress=False,secrets=(profile.api_key,),**LIMITS)
    print({k:status[k] for k in ("state","completed_now","pending","error_count","stop_reason")})
    return int(status["state"]!="completed")


if __name__=="__main__":
    raise SystemExit(main())
