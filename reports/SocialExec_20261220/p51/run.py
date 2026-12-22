"""P51. Independent game journals, shared account backstop. Only --live accesses the gateway."""
import argparse
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
import json
import os
from pathlib import Path
from threading import BoundedSemaphore, Event
from types import SimpleNamespace

from reports.SocialExec_20261220.p46 import run as native
from reports.SocialExec_20261220.p47.select import ROOT, check, read, sha256_file
from reports.SocialExec_20261220.p50 import run as prior
from socialrsi.runtime.billing import BalanceBudget
from socialrsi.runtime.controller import SHARED_BATCH, SharedBatchResources
from socialrsi.runtime.storage import run_lock
from socialrsi.workspace import ct_offers

HERE=Path(__file__).resolve().parent
STUDY=ROOT/"runs/ct/ct_receivers_p51"
p,base=prior.p,prior.base
A,V,NEW=prior.A,prior.V,prior.NEW
ORDER=(("ct_b28",(A,V,NEW)),("ct_b32",(NEW,V,A)))
LIMITS=dict(prior.LIMITS,max_requests=12,max_balance_drop="0.18",batch_reported_usd="0.18")


def jobs():
    output=[]
    for item,order in ORDER:
        episodes=native.ct.plan(SimpleNamespace(split="screen",items=[item],seats=["P1"],opponents=["ToM0"],
                                                arms=list(order),model=base.MODEL,effort=base.EFFORT))
        check(len(episodes)==3 and len({t.pair_key for t in episodes})==1,"pairing error")
        for arm in order:
            t,=[r for r in episodes if r.arm_alias==arm]
            task=replace(t,budget_policy=replace(t.budget_policy,**prior.fixed.STEPS))
            root=STUDY/f"{len(output)+1:02d}_{item}_{prior.CODES[arm]}"
            output.append((task,root))
    check(len({t.record_key for t,_ in output})==6,"duplicate episode")
    return output


def manifest(task,index):
    m=native.ct.build_manifest([task])
    ref=read(native.REFERENCE)
    check(all(m[k]==ref[k] for k in ("model","effort","upstream","protocol_version","split","run_mode")) and
          m["keys"]==[task.record_key] and all(m["budget"][k]==v for k,v in prior.fixed.STEPS.items()),
          "inconsistent game or protocol")
    if task.arm_alias==A:
        check(not m["shell_workspaces"],"text arm")
    else:
        ws=m["shell_workspaces"][task.arm]
        check(m["docker_image_id"]==read(prior.directory(2)/"frozen_manifest.json")["docker_image_id"] and
              ws["revision"]==(10 if task.arm_alias==NEW else 8),"wrong workspace")
    m["transport_streaming"]=False
    m["extra"].update(study="ct_receivers_p51",slot=index,limits=LIMITS,order=ORDER)
    for file in (Path(__file__),HERE/"PLAN.md",Path(prior.__file__),Path(prior.price.__file__),
                 Path(native.__file__),Path(base.__file__),*sorted((ROOT/"src/socialrsi/workspace").rglob("*.py"))):
        m["hashes"][file.resolve().relative_to(ROOT).as_posix()]=sha256_file(file)
    return json.loads(json.dumps(m,default=str))


def observe(task):
    adapter,state=native.initialize(task)
    adapter.advance_non_evaluated(state,None)
    check(adapter.current_actor(state)=="P1","unexpected actor")
    proj=p._trial_projection(adapter,state,"P1",1)
    view=adapter.seat_view(state,"P1")
    system,messages=adapter.render_turn_prompt(state,"P1")
    check(len(messages)==1 and proj["parameters"]["can_accept"],"missing opener")
    private=""
    if task.arm_alias==NEW:
        data=ct_offers.catalogue(proj["parameters"],proj["public_moves"],"P1")
        private="\n\n"+ct_offers.preview(data)["text"]
    return view.extra_visible,system,messages[0]["content"],private


def episode(task,m,*,chat=None,root=None,semaphore=None):
    first={}
    _,native_system,user,evidence=observe(task)
    model=chat if chat is not None else prior.probe(task.arm_alias)
    def call(name,system,messages,tools=None,**kw):
        check(name==base.MODEL and kw["reasoning_effort"]==base.EFFORT and
              0<kw["max_tokens"]<=prior.fixed.STEPS["max_tokens_per_call"],"model settings")
        check(not tools or (task.arm_alias!=A and [x["name"] for x in tools]==["bash"]),"wrong tool list")
        if not first:
            check(messages==[dict(role="user",content=user+evidence)] and system.startswith(native_system)
                  and (bool(tools)==(task.arm_alias!=A)) and (task.arm_alias!=A or system==native_system),
                  "non-native opening")
            check(not any(x in system+user+evidence for x in
                          (task.other_roles,"env_seed","opponent_goal","terminal_score","offline_truth",task.item_id)),
                  "hidden opening field")
            first.update(system=system,user=user+evidence,tools=deepcopy(tools))
            if chat is not None:
                check(p._digest(first)==m["extra"]["opening_sha256"],"opening drift")
        return model(name,system,messages,tools=tools,**kw)

    record,trace=native.suite.play_social_tom_episode(
        episode=task,adapter_factory=lambda _:native.ct.ColoredTrailsAdapter(),partner_controller_factory=lambda *_:None,
        call_model=call,semaphore=semaphore,docker_image=m["docker_image_id"] or "unused",run_dir=root,
        resume_on_budget_stop=chat is not None)
    check(first,"no initial decision")
    return record,trace,first


def prepare(live):
    queue,openings=[],{}
    for i,(task,root) in enumerate(jobs(),1):
        m=manifest(task,i)
        view,system,user,private=observe(task)
        check(openings.setdefault(task.item_id,(view,system,user))==(view,system,user),"unequal seat inputs")
        if not live:
            check(not (root/"frozen_manifest.json").exists(),"keep original preflight")
            rec,trace,start=episode(task,m)
            check(rec["termination_reason"]=="withdrawn" and rec["tool_calls"]==int(task.arm_alias!=A),"probe action")
            if task.arm_alias!=A:
                event,=trace["turns"][0]["audit"]["bash_audit"]
                check(event.get("comparison_committed")==1 and
                      ("ct_checks" in event["comparison"])==(task.arm_alias==NEW),"incorrect comparison")
        else:
            start=read(root/"opening.json")
        m["extra"].update(opening_sha256=p._digest(start),native_user_sha256=p._digest(user))
        check(start["user"]==user+private,"changed evidence")
        if live:
            check(m==read(root/"preview_manifest.json"),"preflight mismatch")
        else:
            p.save_snapshot(root/"opening.json",start)
            p.save_snapshot(root/"preview_manifest.json",m)
        queue.append((task,root,m))
    return queue


def local_stop(usage,previous):
    if usage["requests"]>=LIMITS["max_requests"]:
        return "request_limit_reached"
    current=Decimal(str(usage["provider_reported_usd"]))
    if previous+current>=Decimal(LIMITS["batch_reported_usd"]):
        return "batch_price_reached"
    return prior.price.stop(usage)


@contextmanager
def admission(journal,previous):
    original=journal.admission
    journal.admission=lambda: original() or local_stop(journal.snapshot(),previous)
    try:
        yield
    finally:
        journal.admission=original


def run_task(task,root,m,previous,profile,provider):
    def worker(t,scheduler):
        with admission(base.ACTIVE_REQUEST.get().journal,previous),p.ToolChat(profile) as chat:
            row,_,_=episode(t,m,chat=chat,root=root,semaphore=scheduler.docker_semaphore)
        print(root.name,row["primary_score"],row["model_calls"],row["input_tokens"]+row["output_tokens"],flush=True)
        return row
    return p.execute_batch(tasks=[task],run_dir=root,frozen=m,prepare=lambda _:None,worker=worker,
        prices=p.load_prices(ROOT),billing_provider=provider,initial_concurrency=1,max_concurrency=1,
        docker_concurrency=1,show_progress=False,secrets=(profile.api_key,),
        max_tokens=LIMITS["max_tokens"],max_balance_drop=LIMITS["max_balance_drop"])


def submit(queue):
    creds,profiles=p.load_gateway_credentials_checked([t for t,_,_ in queue])
    profile,=profiles
    provider=p.load_billing(ROOT,creds,evaluated_credentials=tuple(profiles))
    with run_lock(STUDY), BalanceBudget(STUDY,provider,LIMITS["max_balance_drop"]) as balance:
        balance.require()
        check(balance.unit.upper()=="USD","unexpected billing units")
        resources=SharedBatchResources(balance=balance,slots=BoundedSemaphore(1),docker=BoundedSemaphore(1),
            interrupted=Event(),manifests={root.resolve():m for _,root,m in queue},slot_target=lambda _,n:min(1,n))
        token=SHARED_BATCH.set(resources)
        try:
            errors,spent=0,Decimal("0")
            for t,root,m in queue:
                if balance.stop_reason() or spent>=Decimal(LIMITS["batch_reported_usd"]):
                    break
                if (root/"frozen_manifest.json").exists():
                    check(read(root/"frozen_manifest.json")==m and (root/"progress.json").exists(),"incomplete journal")
                    status=read(root/"progress.json")
                    check(status["state"] in ("completed","paused","incomplete"),"cannot account for active task")
                else:
                    check(not any((root/f).exists() for f in ("requests.jsonl","episodes.jsonl")),"unattributed attempt")
                    status=run_task(t,root,m,spent,profile,provider)
                r=read(root/"progress.json")
                spent+=Decimal(str(r["usage"]["provider_reported_usd"]))
                reason=r["stop_reason"]
                print(root.name,r["state"],reason,r["usage"]["requests"],flush=True)
                errors=errors+1 if status.get("error_count",r.get("errors")) or reason=="missing_price_or_usage" else 0
                if errors>=2 or reason not in (None,"request_limit_reached","token_budget_reached",
                                               "provider_price_reached","missing_price_or_usage"):
                    break
        finally:
            SHARED_BATCH.reset(token)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true")
    live=parser.parse_args().live
    os.environ["SOCIALEXEC_STREAM"]="0"
    queue=prepare(live)
    if live:
        submit(queue)
    else:
        print("6 CT full-game openings, two matched trios, no paid requests")


if __name__=="__main__":
    main()
