"""P37. A bounded display diagnostic. Offline by default, never execute generated programs."""
import argparse
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, replace
from itertools import product
import json
from pathlib import Path
import random
from time import monotonic

from reports.SocialExec_20261220.p36 import run as source
from reports.SocialExec_20261220.p36.analyze import verified
from socialrsi.runtime.accounting import ACTIVE_REQUEST, decision_scope

HERE = Path(__file__).resolve().parent
ROOT, p, pilot = source.ROOT, source.p, source.pilot
read, check, sha256_file = source.read, source.check, source.sha256_file
ARCHIVE = source.run_dir("s05")
RUN = ROOT / "runs/prefix/socialexec_display_p37"
TURN = {"WSLS":14, "ToM2":15}
CELLS = {f"fit{fit}_swap{swap}_reverse{rev}": (fit,swap,rev)
         for fit,swap,rev in product(range(2),repeat=3)}
LIMITS = dict(max_tokens=40000, max_balance_drop="0.06")
MAX_REQUESTS = 16
SEAT = "seeker"


def reconstruct(pr, trace, n):
    """Recover the exact pre-decision observation twice. Never expose outcomes to the seat."""
    outcomes = {}
    for value in (0,1):
        with p.replay(pr.source,pr.history) as (adapter,state):
            for t in trace["turns"]:
                view = p._snapshot(adapter,state,SEAT)
                check(view.decision==t["turn_idx"] and p._digest(asdict(view.view))==t["visible_sha256"],"view")
                if view.decision == n:
                    break
                raw = json.dumps(t["audit"]["submitted_action"]["payload"])
                a,err,_ = adapter.parse_action(state, SEAT, raw)
                check(a is not None, err)
                check(p.branch(adapter,state,a)==t["outcome"],"predecessor")
            check(view.decision==n and len(view.history)==n-1,"cursor")
            choice,err,_ = adapter.parse_action(state,SEAT,json.dumps(dict(action=value)))
            check(choice is not None,err)
            outcomes[value] = p.branch(adapter,state,choice)
            check(outcomes[value]["choice"]==value and outcomes[value]["opponent_choice"]==t["outcome"]["opponent_choice"]
                  and outcomes[value]["payoff"]==(1 if value==outcomes[value]["opponent_choice"] else -1),"native payout")
    # The pre-action snapshot must still be identical after the branch.
    check(p._digest(asdict(view.view))==t["visible_sha256"],"unstable snapshot")
    return view, outcomes, t


def cards(t):
    """Only the two actual committed forecasts and backward-looking statistics."""
    items = []
    for kind,flag in (("forecast","forecast_committed"),("trial_forecast","trial_committed")):
        f = t["audit"][kind]
        event, = [e for e in t["audit"]["bash_audit"] if e.get(flag)]
        check(event["result_delivered"] and f==event[kind] and f["cursor"]==t["turn_idx"]-1,"delivery")
        c = f["candidates"][f["primary"]]
        check(f["value"]==c["value"] and 0 <= c["fit_correct"] <= c["fit_total"] <= f["cursor"],"fit")
        items.append(dict(name=f["primary"],value=f["value"],hits=c["fit_correct"],n=c["fit_total"]))
    a,b = items
    check({a["value"],b["value"]}=={0,1} and b["hits"]*a["n"] > a["hits"]*b["n"],"disagreement")
    return items


def receipt(items, cell):
    fit,swap,rev = CELLS[cell]
    lines = ["Private program forecasts for this round. Either can be wrong."]
    for j in (rev,1-rev):
        x = items[j]
        role = ("active","trial")[j^swap]
        line = f"{role} | {x['name']} | predicted opponent choice {x['value']}"
        if fit:
            line += f" | past fit {x['hits']}/{x['n']}"
        lines.append(line)
    return "\n".join(lines)


class Seat(p.SEATS["rhs"]):
    def __init__(self, text):
        super().__init__()
        self.text = text

    def render_turn_prompt(self,state,seat_name):
        system,messages = super().render_turn_prompt(state,seat_name)
        messages[0]["content"] += "\n\n"+self.text
        return system,messages


def plan():
    labels = pilot.labels("s05")
    args = p.parse_args(["--dry-run","--run-dir",str(RUN),"--arms","A","--model",pilot.MODEL,
                         "--effort",pilot.EFFORT,"--concurrency","1","--docker-concurrency","1",
                         *[v for k in labels for v in ("--case",k)]])
    prefixes,units,m = p.plan(args)
    traces = verified(ARCHIVE)
    check(len(units)==2 and set(traces)==set(labels),"P36 sources")
    caps = dict(max_model_calls_per_turn=1,max_tool_calls_per_turn=0,max_private_steps_per_turn=0,
                max_subcalls_per_turn=0,max_tokens_per_call=6144)
    tasks,probes,prompts,details = [],{},{},{}
    for u in units:
        k = u.item_payload["case"]
        n = TURN[u.other_roles]
        view,outcomes,t = reconstruct(prefixes[k],traces[k],n)
        items = cards(t)
        probes[k] = (view,outcomes)
        details[k] = dict(turn=n,visible_sha256=t["visible_sha256"],cards=items)
        system,native = p.SEATS["rhs"]().render_turn_prompt(view,SEAT)
        check(t["first"]["system"].startswith(system) and t["first"]["user"].startswith(native[0]["content"]),"native")
        prompts[k] = {}
        for cell in CELLS:
            sys,msg = Seat(receipt(items,cell)).render_turn_prompt(view,SEAT)
            body = msg[0]["content"]
            check(system==sys and len(msg)==1 and body.startswith(native[0]["content"]+"\n\n"),"history")
            check(not any(x in sys+body for x in ("ToM2","WSLS","q_truth","b_truth",f"Round {n}: you=",
                                                  "auto.py","trial.py","online hits","observed=")),"leak")
            prompts[k][cell] = dict(system=sys,user=body)
            tasks.append(replace(u,arm=cell,arm_alias=cell,run_mode="p37_display",
                                 item_payload=dict(case=k,turn=n,opening_turn=13),
                                 budget_policy=replace(u.budget_policy,**caps)))
    random.Random(37).shuffle(tasks)
    m.update(experiment_id="workspace/p37_display",protocol_version="p37_display",benchmark="rhs",
             run_mode="p37_display",arms=list(CELLS),episodes=len(tasks),
             method_notes={k:"One text response from the same seat, with two private forecasts." for k in CELLS},
             keys=[x.record_key for x in tasks],tasks=[x.manifest_entry() for x in tasks])
    m["budget"].update(caps)
    m["extra"].update(scope="Two P36 conflict views only. Case labels refer to the original P2 opening.",
                      probes=details,limits=dict(**LIMITS,max_requests=MAX_REQUESTS),concurrency=1,
                      prompts={k:{a:p._digest(v) for a,v in cells.items()} for k,cells in prompts.items()})
    for f in (Path(__file__), HERE/"PLAN.md", Path(source.__file__),Path(pilot.__file__),
              HERE.parent/"p36/analyze.py",ARCHIVE/"verified.json",ARCHIVE/"frozen_manifest.json"):
        m["hashes"][f.relative_to(ROOT).as_posix()] = sha256_file(f)
    check(len(set(m["keys"]))==len(tasks)==MAX_REQUESTS and m["paired_units"]==2 and
          len({h for c in m["extra"]["prompts"].values() for h in c.values()})==MAX_REQUESTS,"coverage")
    return probes,tasks,json.loads(json.dumps(m,default=str)),prompts


def sample(task,probes,m,model):
    start = monotonic()
    k,cell = task.item_payload["case"],task.arm
    visible,targets = probes[k]
    n = visible.decision
    h = m["extra"]["prompts"][k][cell]
    def checked(name,system,messages,**kw):
        check(len(messages)==1 and messages[0]["role"]=="user" and
              p._digest(dict(system=system,user=messages[0]["content"]))==h,"prompt drift")
        check(name==pilot.MODEL and kw["tools"] is None and kw["reasoning_effort"]==pilot.EFFORT
              and kw["max_tokens"]==6144,"settings")
        return model(name,system,messages,**kw)
    agent = p.build_social_tom_agent(method_id="A",benchmark="rhs",seat_name=SEAT,episode_key="probe",
                                    call_model=checked,model=pilot.MODEL,reasoning_effort=pilot.EFFORT,
                                    budget_policy=task.budget_policy,semaphore=None)
    adapter = Seat(receipt(m["extra"]["probes"][k]["cards"],cell))
    with decision_scope(n,n):
        result = agent.decide_turn(adapter=adapter,state=deepcopy(visible),seat_name=SEAT,turn_idx=n,tag_prefix="probe")
    check(result.budget["model_calls"]==1 and not result.budget["tool_calls"] and not result.repair_attempted,
          "single decision")
    choice = result.action.payload["action"] if result.action and not result.used_fallback else None
    return {**task.manifest_entry(),"choice":choice,"submitted":result.raw_text,"prompt_sha256":h,
            "payoff":targets.get(choice,{}).get("payoff"),"elapsed_s":round(monotonic()-start,3),
            "error_category":result.error_category,"finish_reason":result.call_records[0]["finish_reason"],
            **{v:result.budget[v] for v in ("model_calls","tool_calls","input_tokens","output_tokens","reasoning_tokens")}}


@contextmanager
def no_retry():
    """One serial worker. Count physical attempts, including any transport retries."""
    journal = ACTIVE_REQUEST.get().journal
    original = journal.admission
    start = journal.snapshot()["requests"]
    def guard():
        return original() or ("request_limit_reached" if journal.snapshot()["requests"] >= min(start+1,MAX_REQUESTS)
                              else None)
    journal.admission = guard
    try:
        yield
    finally:
        journal.admission = original


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true")
    args = parser.parse_args()
    if (RUN/"frozen_manifest.json").exists():
        print("Run already frozen. Never top up a partial grid.")
        return
    probes,tasks,m,prompts = plan()
    preview = RUN/"preview_manifest.json"
    if not args.live:
        for i,task in enumerate(tasks):
            def fake(*a,**kw):
                return dict(text=json.dumps(dict(action=i%2)),finish_reason="stop",usage=dict(input_tokens=1,output_tokens=1))
            row = sample(task,probes,m,fake)
            check(row["choice"]==i%2 and row["payoff"]==probes[row["case"]][1][i%2]["payoff"],"score")
        missing = sample(tasks[0],probes,m,lambda *a,**kw: dict(
            text="",finish_reason="length",usage=dict(input_tokens=1,output_tokens=1)))
        check(missing["choice"] is None and missing["payoff"] is None, "invalid response must not score")
        p.save_snapshot(preview,m)
        p.save_snapshot(HERE/"inputs.json",prompts)
        print("Two reconstructed histories, four native branches, 16 distinct prompts. No model requests.")
        return
    check(m==read(preview) and prompts==read(HERE/"inputs.json"),"preflight drift")
    credentials,profiles = p.load_gateway_credentials_checked(tasks)
    profile, = profiles
    billing = p.load_billing(ROOT,credentials,evaluated_credentials=tuple(profiles))
    def worker(t,scheduler):
        with no_retry(),p.ToolChat(profile) as chat:
            return sample(t,probes,m,chat)
    status = p.execute_batch(tasks=tasks,run_dir=RUN,frozen=m,prepare=lambda _:None,worker=worker,
        prices=p.load_prices(ROOT),billing_provider=billing,initial_concurrency=1,max_concurrency=1,
        docker_concurrency=1,show_progress=False,secrets=(profile.api_key,),**LIMITS)
    print({k:status[k] for k in ("state","completed_now","pending","error_count","stop_reason")})
    return int(status["state"]!="completed")


if __name__=="__main__":
    raise SystemExit(main())
