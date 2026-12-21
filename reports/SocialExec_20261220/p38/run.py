"""P38. Repeat Text versus one fixed P37 display. Run without --live first."""
import argparse
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from time import monotonic

from reports.SocialExec_20261220.p37 import run as prev
from socialrsi.runtime.accounting import ACTIVE_REQUEST, decision_scope

HERE = Path(__file__).resolve().parent
p,ROOT,pilot = prev.p,prev.ROOT,prev.pilot
read,check,sha256_file = prev.read,prev.check,prev.sha256_file
RUN = ROOT/"runs/prefix/socialexec_evidence_p38"
DISPLAY = "fit1_swap0_reverse0"
ARMS = ("Text","Evidence")
REPEATS = 5
MAX_REQUESTS = 20
LIMITS = dict(max_tokens=40000,max_balance_drop="0.06")


def seat(arm,cards):
    check(arm in ARMS,"arm")
    return p.SEATS["rhs"]() if arm=="Text" else prev.Seat(prev.receipt(cards,DISPLAY))


def plan():
    probes,grid,m,all_inputs = prev.plan()
    check(m==read(prev.RUN/"frozen_manifest.json") and all_inputs==read(prev.HERE/"inputs.json"),"P37 drift")
    templates = sorted((u for u in grid if u.arm==DISPLAY),key=lambda u:u.other_roles)
    prompts = {}
    tasks = []
    for u in templates:
        k = u.item_payload["case"]
        view = probes[k][0]
        prompts[k] = {}
        for arm in ARMS:
            adapter = seat(arm,m["extra"]["probes"][k]["cards"])
            sys,msg = adapter.render_turn_prompt(view,prev.SEAT)
            prompts[k][arm] = dict(system=sys,user=msg[0]["content"])
        text,ev = [prompts[k][a] for a in ARMS]
        check(ev==all_inputs[k][DISPLAY] and text["system"]==ev["system"] and
              ev["user"].rsplit("\n\n",1)[0]==text["user"] and "Private program" not in text["user"],
              "analysis requires identical native prompt")
    for i in range(REPEATS):
        for j,u in enumerate(templates):
            for arm in (ARMS[::-1] if (i+j)%2 else ARMS):
                tasks.append(replace(u,arm=arm,arm_alias=arm,repeat=i,run_mode="p38_evidence"))
    m.update(experiment_id="workspace/p38_evidence",protocol_version="p38_evidence",run_mode="p38_evidence",
             arms=list(ARMS),paired_units=len(templates)*REPEATS,episodes=len(tasks),
             method_notes=dict(Text="Unmodified native prompt",Evidence="Native plus two fixed P37 forecasts"),
             tasks=[x.manifest_entry() for x in tasks],keys=[x.record_key for x in tasks])
    m["extra"].update(scope="Matched displays only, two selected P36 views, no tools or programs.",
                      prompts={k:{a:p._digest(v) for a,v in inputs.items()} for k,inputs in prompts.items()},
                      limits=dict(**LIMITS,max_requests=MAX_REQUESTS),repeats=REPEATS)
    for f in (Path(__file__),HERE/"PLAN.md",prev.RUN/"frozen_manifest.json",prev.HERE/"inputs.json"):
        m["hashes"][f.relative_to(ROOT).as_posix()]=sha256_file(f)
    check(len(set(m["keys"]))==len(tasks)==MAX_REQUESTS and
          len({t.pair_key for t in tasks})==m["paired_units"]==10 and
          all(x.pair_key==y.pair_key and x.arm!=y.arm for x,y in zip(tasks[::2],tasks[1::2])) and
          sum(x.arm=="Text" for x in tasks[::2])==5,"counterbalancing")
    return probes,tasks,json.loads(json.dumps(m,default=str)),prompts


def sample(t,probes,m,model):
    begin = monotonic()
    k,arm = t.item_payload["case"],t.arm
    visible,outcomes = probes[k]
    n = visible.decision
    h = m["extra"]["prompts"][k][arm]
    def checked(name,system,messages,**kw):
        check(len(messages)==1 and messages[0]["role"]=="user" and
              p._digest(dict(system=system,user=messages[0]["content"]))==h,"prompt drift")
        check(name==pilot.MODEL and kw["tools"] is None and kw["reasoning_effort"]==pilot.EFFORT
              and kw["max_tokens"]==6144,"settings")
        return model(name,system,messages,**kw)
    agent = p.build_social_tom_agent(method_id="A",benchmark="rhs",seat_name=prev.SEAT,episode_key="probe",
                                    call_model=checked,model=pilot.MODEL,reasoning_effort=pilot.EFFORT,
                                    budget_policy=t.budget_policy,semaphore=None)
    adapter = seat(arm,m["extra"]["probes"][k]["cards"])
    with decision_scope(n,n):
        res = agent.decide_turn(adapter=adapter,state=deepcopy(visible),seat_name=prev.SEAT,turn_idx=n,tag_prefix="probe")
    check(res.budget["model_calls"]==1 and not res.budget["tool_calls"] and not res.repair_attempted,"single shot")
    choice = res.action.payload["action"] if res.action and not res.used_fallback else None
    return {**t.manifest_entry(),"choice":choice,"payoff":outcomes.get(choice,{}).get("payoff"),
            "submitted":res.raw_text,"error_category":res.error_category,"finish_reason":res.call_records[0]["finish_reason"],
            "elapsed_s":round(monotonic()-begin,3),"prompt_sha256":h,
            **{v:res.budget[v] for v in ("model_calls","tool_calls","input_tokens","output_tokens","reasoning_tokens")}}


@contextmanager
def one_request():
    journal = ACTIVE_REQUEST.get().journal
    original = journal.admission
    limit = min(journal.snapshot()["requests"]+1,MAX_REQUESTS)
    journal.admission = lambda: original() or ("request_limit_reached" if journal.snapshot()["requests"]>=limit else None)
    try:
        yield
    finally:
        journal.admission = original


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true")
    args = parser.parse_args()
    if (RUN/"frozen_manifest.json").exists():
        print("Already frozen, no additional requests.")
        return
    probes,tasks,m,prompts = plan()
    preview = RUN/"preview_manifest.json"
    if not args.live:
        for t in tasks:
            for value in (0,1,None):
                def fake(*a,**kw):
                    return dict(text=json.dumps(dict(action=value)) if value is not None else "",
                                finish_reason="stop" if value is not None else "length",
                                usage=dict(input_tokens=1,output_tokens=1))
                row = sample(t,probes,m,fake)
                check(row["choice"]==value and row["payoff"]==probes[row["case"]][1].get(value,{}).get("payoff"),
                      "native score")
        p.save_snapshot(preview,m)
        p.save_snapshot(HERE/"inputs.json",prompts)
        print("Two cases, two frozen displays each, five repeats. 60 offline checks. No model calls.")
        return
    check(m==read(preview) and prompts==read(HERE/"inputs.json"),"preflight drift")
    credentials,profiles = p.load_gateway_credentials_checked(tasks)
    profile, = profiles
    billing = p.load_billing(ROOT,credentials,evaluated_credentials=tuple(profiles))
    def worker(t,scheduler):
        with one_request(),p.ToolChat(profile) as chat:
            return sample(t,probes,m,chat)
    status = p.execute_batch(tasks=tasks,run_dir=RUN,frozen=m,prepare=lambda _:None,worker=worker,
        prices=p.load_prices(ROOT),billing_provider=billing,initial_concurrency=1,max_concurrency=1,
        docker_concurrency=1,show_progress=False,secrets=(profile.api_key,),**LIMITS)
    print({k:status[k] for k in ("state","completed_now","pending","error_count","stop_reason")})
    return int(status["state"]!="completed")


if __name__=="__main__":
    raise SystemExit(main())
