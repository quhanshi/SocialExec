"""P52. Preserve the original four attempts. Launch only the separate two-decision technical check. Only --live can make paid calls."""
import argparse
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

from reports.SocialExec_20261220.p51 import run as old
from reports.SocialExec_20261220.p47.select import ROOT, check, read, sha256_file
from socialrsi.workspace import ct_offers

p,prior,base=old.p,old.prior,old.base
HERE=Path(__file__).resolve().parent
STUDY=ROOT/"runs/prefix/ct_expand_p52"
LABEL="p51:ct_b32:P1:ToM0:SocialExecV4.6:4"
TRACE="6f349b18d483046809975104e8f37ee1abfc47bcf72873c4ef64de301506b5e8"
ORDER=("near","expanded","expanded","near")
LIMITS=dict(max_tokens=160_000,max_balance_drop="0.10",max_provider_usd="0.10",max_requests=24,
            per_decision=dict(max_tokens=80_000,max_provider_usd="0.04",max_requests=6))


RECHECK=ROOT/"runs/prefix/ct_expand_p52_technical"
RECHECK_LIMITS=dict(LIMITS,max_tokens=90_000,max_provider_usd="0.06",max_balance_drop="0.06",max_requests=10)


def restore():
    source_task,folder=old.jobs()[3]
    m=read(folder/"frozen_manifest.json")
    source,=m["tasks"]
    ep,=p.read_jsonl(folder/"episodes.jsonl")
    check(source==source_task.manifest_entry() and source_task.arm_alias==old.NEW and
          ep["record_key"]==source_task.record_key and sha256_file(folder/ep["trace"])==TRACE,"source changed")
    trace=read(folder/ep["trace"])
    history=trace["events"][:3]
    check(trace["turns"][0]["budget"]["tool_calls"]==0 and not trace["turns"][0]["audit"]["bash_audit"],
          "nonempty earlier workspace")
    prior_views=[]
    with p.replay(source,history,prior_views=prior_views) as (adapter,state):
        public=p._snapshot(adapter,state,"P1")
        check(public.decision==2 and public.view.round_no==4 and len(prior_views)==1 and
              p._trial_projection(adapter,state,"P1",2)==p._trial_projection(p.SEATS["ct"](),public,"P1",2),
              "wrong decision history")
    prefix=p.Prefix(LABEL,source,history,public,{},TRACE,prior_views=tuple(prior_views))
    return prefix,m


def tasks_for(prefix):
    units=[dict(prefix.source,repeat=i,payload=prefix.payload()) for i in range(4)]
    episodes=p.build_counterbalanced_episodes(benchmark="ct",protocol_version=p.ADAPTERS["ct"].protocol_version,
            split="screen",unit_specs=units,arms=(old.NEW,),model=base.MODEL,effort=base.EFFORT,
            run_mode="prefix_diagnostic")
    tasks=[replace(p.PrefixTask(**vars(e)),budget_policy=replace(e.budget_policy,**prior.fixed.STEPS))
           for e in sorted(episodes,key=lambda e:e.repeat)]
    check([t.repeat for t in tasks]==list(range(4)) and len({t.record_key for t in tasks})==4,"wrong order")
    return tasks


def previews(prefix):
    view=p._trial_projection(p.SEATS["ct"](),prefix.visible,"P1",2)
    data=ct_offers.catalogue(view["parameters"],view["public_moves"],"P1")
    near=ct_offers.preview(data)
    extra=ct_offers.preview(data,include_small=True)
    check(extra["text"].startswith(near["text"]+"\n") and len(near["shown"])==3 and
          len(extra["shown"])==6 and extra["shown"][:3]==near["shown"],"preview drift")
    return dict(near=near,expanded=extra)


def manifest(tasks,prefix,source):
    ref=old.native.ct.build_manifest([])
    check(ref["upstream"]==source["upstream"],"changed CT version")
    files=[ROOT/f for f in ref["hashes"]]
    files.extend([Path(__file__),HERE/"PLAN.md",HERE/"TECHNICAL.md",Path(p.__file__),Path(old.__file__),Path(prior.__file__),
                  Path(base.__file__),*sorted((ROOT/"src/socialrsi/workspace").rglob("*.py"))])
    m=p.build_frozen_manifest(experiment_id="workspace/ct_expand_p52_technical",benchmark="prefix",
        protocol_version="screen_prefix_prior_views_v1",upstream_meta={"ct":ref["upstream"]},episodes=tasks,
        source_files=files,h_prediction_schema={"ct":ref["h_prediction_schema"]},
        extra_meta=dict(scope=p.SCOPE,cases={LABEL:prefix.metadata()},limits=RECHECK_LIMITS,order=list(ORDER[:len(tasks)])))
    m=p.frozen_with_transport(m)
    check(not m["transport_streaming"] and m["shell_workspaces"]==source["shell_workspaces"] and
          m["docker_image_id"]==source["docker_image_id"] and m["model"]==base.MODEL and m["effort"]==base.EFFORT
          and all(m["budget"][k]==v for k,v in prior.fixed.STEPS.items()),"protocol drift")
    return json.loads(json.dumps(m,default=str))


def inject(messages,near_user,extra):
    # A forced final call folds tool records into the same user message.
    # Preserve everything after the immutable original prompt, byte for byte.
    check(messages and messages[0]["role"]=="user","missing native user")
    head=messages[0]["content"]
    check(head==near_user or head.startswith(near_user+"\n\n"),"changed opening")
    tail=head[len(near_user):]
    check(not extra or extra not in tail,"duplicate expansion")
    return [dict(messages[0],content=near_user+extra+tail),*messages[1:]]


def closing_probe():
    calls=0
    def fake(name,system,messages,tools=None,**kw):
        nonlocal calls
        calls+=1
        if calls<=4:
            check(tools and tools[0]["name"]=="bash","tools closed early")
            batch=[dict(name="bash",id="check"+str(calls),
                        input=dict(command="python -c 'import w; print(len(w.offers),"+str(calls)+")'"))]
        else:
            check(calls==5 and not tools and "Private tool history" in messages[0]["content"] and
                  "No more tools" in messages[0]["content"],"expected text-only closing")
            batch=[]
        return dict(text="" if batch else json.dumps(dict(action="withdraw")),tool_calls=batch,
                    finish_reason="tool_calls" if batch else "stop",usage=dict(input_tokens=1,output_tokens=1))
    return fake


def sample(task,prefix,m,root,model,semaphore,*,live):
    # Keep the workspace itself unchanged. Overlay the visible-only suffix on copies
    # of the first user message each time it is sent in this single decision.
    mode=ORDER[task.repeat]
    views=previews(prefix)
    suffix=views[mode]["text"][len(views["near"]["text"]):]
    near_user=read(STUDY/"inputs.json")["near"]["user"]
    check(near_user.endswith(views["near"]["text"]),"unverified public suffix")
    first={}
    def send(name,system,messages,tools=None,**kw):
        check(name==base.MODEL and kw["reasoning_effort"]==base.EFFORT and
              0<kw["max_tokens"]<=prior.fixed.STEPS["max_tokens_per_call"],"model settings")
        outgoing=inject(messages,near_user,suffix)
        if not first:
            check(len(messages)==1,"private carry-over")
            prior.check_input(dict(system=system,user=messages[0]["content"],tools=tools),old.NEW,prefix)
            first.update(system=system,user=outgoing[0]["content"],tools=deepcopy(tools))
            if live:
                check(p._digest(first)==m["extra"]["inputs"][mode],"opening drift")
        check(outgoing[0]["content"].startswith(first["user"]),"changed context")
        return model(name,system,outgoing,tools=tools,**kw)
    with base.decision_scope(2,4):
        row=p.sample(task,prefix,send,root,semaphore,docker_image=m["docker_image_id"])
    check(first and (row["parse_failed"] or row["outcome"]["terminal"]),"unresolved decision")
    return row,first


def preflight(tasks,prefix,m,live):
    check(not any((RECHECK/f).exists() for f in ("frozen_manifest.json","episodes.jsonl","requests.jsonl")),
          "preserve original samples")
    frozen=read(STUDY/"inputs.json")
    if not live:
        inputs={}
        for task in tasks:
            with TemporaryDirectory() as tmp:
                row,opening=sample(task,prefix,m,Path(tmp),closing_probe(),BoundedSemaphore(1),live=False)
                check(row["outcome"]["terminal_score"]==-4 and row["tool_calls"]==4 and row["model_calls"]==5,
                      "unexpected probe result")
                audit=read(Path(tmp)/row["trace"])["turns"][0]["audit"]["bash_audit"]
                check(all(e["exit_code"]==0 and e["result_delivered"] for e in audit),"lost output")
                inputs[ORDER[task.repeat]]=opening
    else:
        inputs=read(RECHECK/"inputs.json")
    check(inputs==frozen,"different initial prompts")
    m["extra"]["inputs"]={k:p._digest(v) for k,v in inputs.items()}
    if live:
        check(m==read(RECHECK/"preview_manifest.json"),"changed protocol")
    else:
        p.save_snapshot(RECHECK/"preview_manifest.json",m)
        p.save_snapshot(RECHECK/"inputs.json",inputs)


def stop(usage,start,*,limits=LIMITS):
    if usage["requests"] and (usage["unpriced_requests"] or usage["rejected_unreported"] or
                              usage["estimated_usd"] or usage["cost_usd"] is None or usage["unknown_usage"]):
        return "missing_price_or_usage"
    for limits,before in ((limits,{}),(limits["per_decision"],start)):
        if usage["requests"]-before.get("requests",0)>=limits["max_requests"]:
            return "request_limit_reached"
        if sum(usage[k]-before.get(k,0) for k in ("input_tokens","output_tokens"))>=limits["max_tokens"]:
            return "token_budget_reached"
        if Decimal(str(usage["provider_reported_usd"]))-Decimal(str(before.get("provider_reported_usd",0)))>=Decimal(limits["max_provider_usd"]):
            return "provider_price_reached"
    return None


@contextmanager
def caps(journal):
    before,original=journal.snapshot(),journal.admission
    journal.admission=lambda:original() or stop(journal.snapshot(),before,limits=RECHECK_LIMITS)
    try:
        yield
    finally:
        journal.admission=original


def submit(tasks,prefix,m):
    creds,profiles=p.load_gateway_credentials_checked(tasks)
    profile,=profiles
    provider=p.load_billing(ROOT,creds,evaluated_credentials=tuple(profiles))
    from functools import partial
    from socialrsi.runtime.scheduler import AdaptivePoolScheduler
    started=set()
    def worker(t,scheduler):
        # Enforce once per record even if the scheduler retries a rate limit.
        check(t.record_key not in started,"refuse whole-task retry")
        started.add(t.record_key)
        with caps(base.ACTIVE_REQUEST.get().journal),p.ToolChat(profile) as chat:
            row,_=sample(t,prefix,m,RECHECK,chat,scheduler.docker_semaphore,live=True)
        print(t.repeat+1,ORDER[t.repeat],(row["outcome"] or {}).get("terminal_score"),
              row["model_calls"],row["input_tokens"]+row["output_tokens"],flush=True)
        return row
    status=p.execute_batch(tasks=tasks,run_dir=RECHECK,frozen=m,prepare=lambda _:None,worker=worker,
        prices=p.load_prices(ROOT),billing_provider=provider,initial_concurrency=1,max_concurrency=1,
        docker_concurrency=1,show_progress=False,secrets=(profile.api_key,),
        scheduler_factory=partial(AdaptivePoolScheduler,max_task_retries=0),
        max_tokens=RECHECK_LIMITS["max_tokens"],max_balance_drop=RECHECK_LIMITS["max_balance_drop"])
    print(status["state"],status["stop_reason"],status["usage"]["requests"])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true")
    live=parser.parse_args().live
    os.environ["SOCIALEXEC_STREAM"]="0"
    prefix,src=restore()
    tasks=tasks_for(prefix)[:2]
    m=manifest(tasks,prefix,src)
    preflight(tasks,prefix,m,live)
    if live:
        submit(tasks,prefix,m)
    else:
        print("Two forced closings completed with 4 tool calls each. No paid calls.")


if __name__=="__main__":
    main()
