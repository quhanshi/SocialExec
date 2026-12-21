"""P41. One CT or Hanabi screen prefix with three fresh arms. Offline preview by default."""
import argparse
from copy import deepcopy
from dataclasses import asdict, replace
import json
from pathlib import Path
from time import monotonic

from reports.SocialExec_20261220.p35 import run as base
from reports.SocialExec_20261220.p35.regression import IMAGE
from reports.SocialExec_20261220.p40 import run as rhs
from socialrsi.workspace import unified

p,ROOT,check,read,sha=base.p,base.ROOT,base.check,base.read,base.sha256_file
HERE=Path(__file__).resolve().parent
CASES=dict(b32="p2:ct_b32:P1:ToM0:C1:4",b45="p2:ct_b45:P1:ToM0:F4:2",
           d06="p1:hanabi_d06:P0:hle_simple:C:11",d07="p2:hanabi_d07:P1:conservative_safe:A:6")
TEXT,OLD,NEW="A","SocialExecV4.3","SocialExecV4.4"
ARMS=(TEXT,OLD,NEW)
STEPS=2
ARCHIVE=ROOT/"runs/prefix/socialexec_controls_p23"


def folder(name):
    check(name in CASES,"unexpected case")
    return ROOT/"runs/prefix"/f"socialexec_cross_p41_{name}"


def plan(name):
    label=CASES[name]
    # Reverse the order of the two workspace arms on the second opening for each game.
    arms=(OLD,NEW,TEXT) if name in ("b32","d06") else (NEW,OLD,TEXT)
    args=p.parse_args(["--dry-run","--prior-views","--run-dir",str(folder(name)),"--case",label,
                       "--arms",*arms,"--model",base.MODEL,"--effort",base.EFFORT,
                       "--concurrency","1","--docker-concurrency","1"])
    prefixes,units,m=p.plan(args)
    prefix=prefixes[label]
    engine=prefix.source["benchmark"]
    control=read(ARCHIVE/"frozen_manifest.json")
    check(m["extra"]["cases"][label]==control["extra"]["cases"][label],"prefix changed since P23")
    ref=read(rhs.run_dir("s04")/"frozen_manifest.json")
    check(m["docker_image_id"]==ref["docker_image_id"]==IMAGE and not m.get("domain_tools"),"image/domain")
    check(m["model"]==ref["model"] and m["effort"]==ref["effort"],"model")
    check(m["shell_workspaces"]["socialexec_v44"]==ref["shell_workspaces"]["socialexec_v44"],"V4.4 changed")
    old=read(rhs.prior.run_dir("s04")/"frozen_manifest.json")
    check(m["shell_workspaces"]["socialexec_v43"]==old["shell_workspaces"]["socialexec_v43"],"V4.3 changed")
    caps={k:ref["budget"][k] for k in ("max_private_steps_per_turn","max_model_calls_per_turn",
                                      "max_tool_calls_per_turn","max_tokens_per_call")}
    m["budget"].update(caps)
    check(m["budget"]==ref["budget"]==old["budget"],"budget")
    tasks=[replace(t,run_mode="p41_cross",budget_policy=replace(t.budget_policy,**caps)) for t in units]
    check(tuple(t.arm_alias for t in tasks)==arms and len({t.record_key for t in tasks})==3 and
          len({t.pair_key for t in tasks})==1,"pair set")
    check(all(t.benchmark==engine and t.item_payload==prefix.payload() for t in tasks)
          and len(tasks)*STEPS*caps["max_model_calls_per_turn"]<=base.MAX_REQUESTS,"window bounds")
    m.update(experiment_id=f"workspace/p41_{name}",benchmark=engine,protocol_version="screen_cross_p41",
             run_mode="p41_cross",tasks=[t.manifest_entry() for t in tasks],keys=[t.record_key for t in tasks])
    m["extra"].update(batch=name,steps=STEPS,order=arms,concurrency=1,docker_concurrency=1,
                      limits=dict(**base.LIMITS,max_requests=base.MAX_REQUESTS),
                      scope="At most two seat decisions and their native responses. No continuation after terminal.",
                      reference_sha256=sha(ARCHIVE/"frozen_manifest.json"))
    for src in (Path(__file__), HERE/"PLAN.md", Path(base.__file__),Path(base.p34.__file__),
                *sorted((ROOT/"src/socialrsi/workspace").rglob("*.py"))):
        m["hashes"][src.relative_to(ROOT).as_posix()]=sha(src)
    return prefix,tasks,json.loads(json.dumps(m,default=str))


def safe_view(adapter,state,seat,expected):
    """The exact native seat prompt and guest projection are recoverable from a seat-only snapshot."""
    v=p._snapshot(adapter,state,seat)
    check(v.decision==expected and v.view.round_no==len(state.events)+1,"turn index")
    seat_only=p.SEATS[adapter.name]()
    check(adapter.render_turn_prompt(state,seat)==seat_only.render_turn_prompt(v,seat),"native prompt")
    projection=p._trial_projection(adapter,state,seat,v.decision)
    check(projection==p._trial_projection(seat_only,v,seat,v.decision) and
          len(projection["public_moves"])==len(state.events),"seat projection")
    private=("offline_truth","true_hands","hand_entity_ids","deck_order","partner_name","other_roles",
             "opponent_type","opponent_goal","opponent_agent","board_spec","deck_spec","env_seed")
    check(not any(k in json.dumps([asdict(v.view),projection]) for k in private),"privileged fields")
    return v


def play(task,prefix,m,model,*,semaphore=None,live=False):
    start=monotonic()
    seat,game=task.evaluated_seat,task.benchmark
    native=p.SEATS[game]()
    turns,initial=[],[]
    using=task.arm_alias!=TEXT

    def send(name,system,messages,tools=None,**opts):
        check(name==base.MODEL and opts["reasoning_effort"]==base.EFFORT
              and 0<opts["max_tokens"]<=m["budget"]["max_tokens_per_call"],"model budget")
        if len(initial)==len(turns):
            check(messages[0]["role"]=="user" and system.startswith(native_system)
                  and messages[0]["content"].startswith(native_msgs[0]["content"]),"native view")
            if using:
                check([tool["name"] for tool in tools or []]==["bash"],"unexpected tool")
            else:
                check(not tools and system==native_system and messages==native_msgs,"text drift")
            first=dict(system=system,user=messages[0]["content"],tools=tools)
            if not turns:
                check(first["user"]==native_msgs[0]["content"] and len(messages)==1,"unclean opening")
                if live:
                    check(p._digest(first)==m["extra"]["opening_hashes"][task.record_key],"preview drift")
            check(not any(k in first["user"]+system for k in
                          ("true_hands","offline_truth","opponent_goal",task.other_roles,prefix.label)),
                  "privileged context")
            initial.append(deepcopy(first))
        return model(name,system,messages,tools=tools,**opts)

    agent=p.build_social_tom_agent(method_id=task.arm,benchmark=game,episode_key="window",seat_name=seat,
                call_model=send,model=base.MODEL,reasoning_effort=base.EFFORT,budget_policy=task.budget_policy,
                docker_image=m["docker_image_id"],semaphore=semaphore)
    ws=getattr(agent,"workspace",None)
    check((ws is not None)==using,"capability")
    if ws:
        check(ws.manifest()==m["shell_workspaces"][task.arm] and ws.bind_rules,"workspace")
        for view in prefix.prior_views:
            ws.begin_turn(**deepcopy(view))
        check(not ws.files and not ws.audit,"private carryover")
    limit=m["extra"]["steps"]
    check(limit==(1 if task.run_mode=="p42_cap" else STEPS),"decision cap")
    with p.replay(prefix.source,prefix.history) as (adapter,state):
        check(adapter.seat_view(state,seat)==prefix.visible.view,"initial state")
        for offset in range(limit):
            check(adapter.current_actor(state)==seat,"agent seat")
            v=safe_view(adapter,state,seat,prefix.visible.decision+offset)
            n,g=v.decision,v.view.round_no
            native_system,native_msgs=native.render_turn_prompt(v,seat)
            with base.decision_scope(n,g):
                r=agent.decide_turn(adapter=native,state=v,seat_name=seat,turn_idx=n,tag_prefix="window")
            check(len(initial)==len(turns)+1 and not r.audit.get("domain_audit")
                  and not r.audit.get("program_submitted") and not r.used_fallback,"unexpected assistance")
            out=p.branch(adapter,state,r.action) if r.action else None
            turns.append(dict(turn_idx=n,round_no=g,visible_sha256=p._digest(asdict(v.view)),first=initial[-1],
                              submitted=r.raw_text,call_records=r.call_records,budget=r.budget,audit=r.audit,
                              repair_attempted=r.repair_attempted,used_fallback=r.used_fallback,
                              error_category=r.error_category,files=base.p34.snapshot(ws),outcome=out,
                              armed=bool(ws and unified.check_ready(ws.files,ws.audit))))
            if out is None or out["terminal"]:
                break
    trace="transcripts/"+p._digest(task.record_key)[:20]+".json"
    row=dict(**task.manifest_entry(),trace=trace,elapsed_s=round(monotonic()-start,3),
             decisions=len(turns),parse_failed=turns[-1]["outcome"] is None)
    row.update(p.workspace_episode_metrics(turns))
    row.update({k:sum(t["budget"][k] for t in turns) for k in
                ("model_calls","tool_calls","input_tokens","output_tokens","reasoning_tokens")})
    return row,turns


def probe(game,task,prefix):
    """Only the disposable preflight uses this constant rule and legal test move."""
    value="propose" if game=="ct" else "DISCARD"
    code="python -m w <<'PY'\nimport w\nw.test({'probe':lambda view:"+repr(value)+"},use='probe')\nPY"
    first=True

    def fake(name,system,messages,**kwargs):
        nonlocal first
        calls=[]
        if first and task.arm_alias!=TEXT:
            calls=[dict(name="bash",id="preflight",input=dict(command=code))]
        first=False
        if game=="ct":
            move={"action":"accept"} if prefix.visible.view.extra_visible["can_accept"] else {"action":"withdraw"}
        else:
            user=messages[0]["content"]
            legal=json.loads(user.partition("LEGAL MOVES (pick exact JSON object matching one entry):\n")[2].splitlines()[0])
            move=next((x for x in legal if x["action_type"]=="DISCARD"),legal[0])
        return dict(text="" if calls else json.dumps(move),tool_calls=calls,
                    finish_reason="tool_calls" if calls else "stop",usage=dict(input_tokens=1,output_tokens=1))
    return fake


def preview(root,prefix,tasks,m):
    openings={}
    expected=None
    for task in tasks:
        row,turns=play(task,prefix,m,probe(task.benchmark,task,prefix))
        check(not row["parse_failed"] and not any(t["repair_attempted"] for t in turns),"invalid preview")
        if task.arm_alias!=TEXT:
            for i,t in enumerate(turns):
                e,=t["audit"]["bash_audit"]
                check(bool(e.get("scheduled_check"))==bool(i) and e["result_delivered"] and t["armed"]
                      and t["audit"]["forecast"]["primary"]=="probe","probe failed")
                if i:
                    check(t["audit"]["forecast_feedback"]["turn"]==t["turn_idx"]-1,"feedback missing")
        else:
            check(not any(t["files"] or t["budget"]["tool_calls"] for t in turns),"text contamination")
        branch=[(t["visible_sha256"],t["outcome"]) for t in turns]
        if expected is None:
            expected=branch
        check(branch==expected,"native parity")
        openings[task.record_key]=turns[0]["first"]
    check(len({x["user"] for x in openings.values()})==1,"opening view")
    m["extra"]["opening_hashes"]={k:p._digest(v) for k,v in openings.items()}
    p.save_snapshot(root/"openings.json",openings)
    p.save_snapshot(root/"preview_manifest.json",m)
    print(m["extra"]["batch"],"three aligned starts,",len(expected),"test move(s) per arm. No model calls.")


def live(root,prefix,tasks,m):
    openings=read(root/"openings.json")
    m["extra"]["opening_hashes"]={k:p._digest(v) for k,v in openings.items()}
    check(set(openings)==set(m["keys"]) and m==read(root/"preview_manifest.json"),"refuse preflight drift")
    credentials,profiles=p.load_gateway_credentials_checked(tasks)
    profile,=profiles
    billing=p.load_billing(ROOT,credentials,evaluated_credentials=tuple(profiles))

    def worker(task,scheduler):
        with base.request_cap(),p.ToolChat(profile) as chat:
            row,turns=play(task,prefix,m,chat,semaphore=scheduler.docker_semaphore,live=True)
        p.save_snapshot(root/row["trace"],dict(**row,turns=turns))
        print(task.item_id,task.arm_alias,row["decisions"],row["model_calls"],
              row["input_tokens"]+row["output_tokens"],"invalid",row["parse_failed"],flush=True)
        return row

    status=p.execute_batch(tasks=tasks,run_dir=root,frozen=m,prepare=lambda _:None,worker=worker,
                           prices=p.load_prices(ROOT),billing_provider=billing,initial_concurrency=1,
                           max_concurrency=1,docker_concurrency=1,show_progress=False,
                           secrets=(profile.api_key,),**base.LIMITS)
    print({k:status[k] for k in ("state","completed_now","pending","error_count","stop_reason")})
    return int(status["state"]!="completed")


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case",choices=CASES,required=True)
    parser.add_argument("--live",action="store_true")
    args=parser.parse_args(argv)
    root=folder(args.case)
    if (root/"frozen_manifest.json").exists():
        print("Frozen batch, no more requests.")
        return
    if args.live:
        check((root/"preview_manifest.json").exists(),"offline preview required")
    return (live if args.live else preview)(root,*plan(args.case))


if __name__=="__main__":
    raise SystemExit(main())
