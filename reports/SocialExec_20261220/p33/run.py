"""P33. Rebuild all six RHS histories and frozen program outputs. No gateway without --live."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic

from reports.SocialExec_20261220.p25.run import (
    ROOT, ShellBackend, ShellWorkspace, check, decision_scope, p, read, sha256_file, _docker_image_id,
)

HERE = Path(__file__).resolve().parent
RUN = ROOT / "runs/prefix/socialexec_transfer_p33"
PRIOR = ROOT / "runs/prefix/socialexec_draft_p32"
P2 = ROOT / "runs/rhs/rhs_acc1c2_screen_p2"
ARMS = ("Text", "Old", "Revised")
RULES = {"A": "your last choice", "B": "the opposite of your last choice",
         "C": "opponent's last choice", "D": "the opposite of opponent's last choice"}
LIMITS = dict(max_tokens=260000, max_balance_drop="0.38")
MODEL, EFFORT = "deepseek-v4.1-flash-1214", "low"
VERSIONS = dict(Old="63212e86b80a6aa1814158ea7a45ce9b400ae35305989fee2ac2d3168f183851",
                Revised="575a8ecdf3735235a0f001cc5c615e798cb0621a9de1199826c24df10e46b6ff")
SCRIPTS = {a: PRIOR/"transcripts"/f"K1-{g}-0.json" for a,g in zip(ARMS[1:],("neutral","reminder"))}


def forecast(history):
    def rules(pair):
        mine, theirs = pair
        return dict(A=mine, B=1-mine, C=theirs, D=1-theirs)
    n = len(history)-1
    hits = {r: sum(rules(x)[r] == y[1] for x,y in zip(history, history[1:])) for r in RULES}
    winner = max(hits, key=hits.get)
    unique = list(hits.values()).count(hits[winner]) == 1
    predictions = rules(history[-1])
    return dict(hits=hits, n=n, winner=winner, unique=unique, Old=predictions["B"],
                Revised=predictions[winner])


def games():
    rows = [r for r in p.read_jsonl(P2/"episodes.jsonl")
            if r.get("arm_alias") == "A" and r.get("evaluated_seat") == "seeker"
            and r.get("primary_score") is not None]
    check(len(rows) == 6, "P2 size")
    for r in sorted(rows, key=lambda v:(v["item_id"],v["other_roles"])):
        check(r["model"] == MODEL and r["reasoning_effort"] == EFFORT and r["split"] == "screen","source")
        data = read(P2 / r["trace"])
        events = [e for e in data["events"] if e["kind"] == "rhs_round"]
        check(len(events)==50 and data["record_key"]==r["record_key"], "coverage")
        yield f"p2:{r['item_id']}:seeker:{r['other_roles']}:A", events, P2/r["trace"]


def select(mine, theirs):
    # Index the opponent only through the previous round. The old model's
    # simultaneous action is a stratum, never an input to the predictors.
    found = {}
    for j in range(12, len(mine)):
        f = forecast(list(zip(mine[:j], theirs[:j], strict=True)))
        if f["unique"] and f["Old"] != f["Revised"]:
            side = "Old" if mine[j] == f["Old"] else "Revised"
            found.setdefault(side, j+1)
        if len(found) == 2:
            break
    return found


def selection():
    selected, files = {}, []
    for name,events,path in games():
        files.append(path)
        chosen = select([e["seeker_action"] for e in events], [e["hider_action"] for e in events])
        for side,turn in chosen.items():
            label = f"{name}:{turn}"
            selected[label] = dict(side=side, source=sha256_file(path))
    check(len(selected)==6 and len({k.rsplit(":",1)[0] for k in selected})==3, "selection drift")
    return selected,files


def execute(pr, image, guest, arm):
    code = read(SCRIPTS[arm])["steps"][0]["source"].encode()
    check(sha256(code).hexdigest()==VERSIONS[arm], "P32 program")
    ws = ShellWorkspace(episode="probe",seat="seeker",unified_mode=True,show_feedback=True,
                        compact_receipts=True,compare_forecasts=True,backend=ShellBackend(image=image))
    check(ws.manifest()==guest,"guest drift")
    for view in pr.prior_views:
        ws.begin_turn(**deepcopy(view))
    visible = pr.visible
    current = p._trial_projection(p.SEATS["rhs"](), visible, "seeker", visible.decision)
    check(current["public_moves"]==visible.history and len(visible.history)==visible.decision-1,"visibility")
    ws.begin_turn(**current)
    ws.files["auto.py"] = code
    ws.dispatch("bash", {"command":"python auto.py"})
    e, = ws.audit
    check(e["exit_code"]==0 and not e["stderr"] and not e["truncated"]
          and e["armed_sha256"]==VERSIONS[arm], "execution")
    output = e["stdout"].strip()
    f = forecast([(v["my_choice"],v["opponent_choice"]) for v in visible.history])
    n, y = f["n"], f[arm]
    rule = "B" if arm=="Old" else f["winner"]
    hits = f["hits"][rule]
    check(f["unique"] and f["Revised"]!=f["Old"],"disagreement")
    if arm=="Old":
        check(output == f"B_fit={hits}/{n} pred_opp={y} action={y}","B mismatch")
    else:
        misses = {r:n-score for r,score in f["hits"].items()}
        check(output == f"action={y} scores={misses} winner=['{rule}'] next_opp={y}", "new mismatch")
    return dict(rule=rule,hits=hits,n=n,prediction=y,stdout=output)


class Seat(p.SEATS["rhs"]):
    def __init__(self, info):
        super().__init__()
        self.info = info

    def render_turn_prompt(self, state, seat_name):
        system, messages = super().render_turn_prompt(state,seat_name)
        if self.info is not None:
            x = self.info
            messages[0]["content"] += (
                "\n\nPrivate calculation from revealed history only. It may be wrong."
                f"\nHypothesis: opponent chooses {RULES[x['rule']]}."
                f"\nHistorical matches: {x['hits']}/{x['n']} transitions."
                f"\nPredicted current opponent choice: {x['prediction']}."
            )
        return system, messages


def plan():
    cases, files = selection()
    args = p.parse_args(["--dry-run","--prior-views","--run-dir",str(RUN),"--arms","A",
                         "--model",MODEL,"--effort",EFFORT,"--repeats","5","--concurrency","4",
                         "--docker-concurrency","2",*[v for case in cases for v in ("--case",case)]])
    prefixes, units, m = p.plan(args)
    prior = read(PRIOR/"frozen_manifest.json")
    image = prior["docker_image_id"]
    guest = prior["shell_workspaces"]["socialexec_v3"]
    check(image and _docker_image_id(prior["docker_image"])==image,"pinned image")
    jobs = [(k,a) for k in cases for a in ARMS[1:]]
    info = {k:dict(Text=None) for k in cases}
    with ThreadPoolExecutor(max_workers=2) as pool:
        def replay(job):
            k,a = job
            return execute(prefixes[k],image,guest,a)
        for (k,a),x in zip(jobs,pool.map(replay,jobs),strict=True):
            info[k][a] = x
    prompts = {}
    for k,pr in prefixes.items():
        check(pr.trace_sha256==cases[k]["source"] and pr.original["choice"]==info[k][cases[k]["side"]]["prediction"],
              "archive stratum")
        prompts[k] = {}
        native, original = p.SEATS["rhs"]().render_turn_prompt(pr.visible,"seeker")
        for a in ARMS:
            sys,msgs = Seat(info[k][a]).render_turn_prompt(pr.visible,"seeker")
            body = msgs[0]["content"]
            check(sys==native and len(msgs)==1 and body.startswith(original[0]["content"])
                  and (msgs==original)==(a=="Text"),"native input")
            check(not any(s in sys+body for s in ("ToM2","WSLS","q_truth","b_truth","auto.py","Revised")),
                  "leak")
            prompts[k][a] = dict(system=sys,user=body)
    caps = dict(max_model_calls_per_turn=1,max_tool_calls_per_turn=0,max_private_steps_per_turn=0,
                max_subcalls_per_turn=0,max_tokens_per_call=6144)
    tasks = []
    for i,t in enumerate(units):
        shift = (i+t.repeat)%3
        for a in ARMS[shift:]+ARMS[:shift]:
            tasks.append(replace(t, arm=a, arm_alias=a, run_mode="p33_transfer",
                                 budget_policy=replace(t.budget_policy,**caps)))
    m.update(experiment_id="workspace/p33_transfer",protocol_version="p33_transfer",
             benchmark="rhs",run_mode="p33_transfer",arms=list(ARMS),episodes=len(tasks),
             method_notes={a:"One native decision, no tool use" for a in ARMS},
             keys=[t.record_key for t in tasks],tasks=[t.manifest_entry() for t in tasks])
    m["budget"].update(caps)
    m["extra"].update(probes=info,selection=cases,limits=LIMITS,versions=VERSIONS,image=image,guest=guest,
                      prompts={k:{a:p._digest(v) for a,v in parts.items()} for k,parts in prompts.items()},
                      concurrency=4,docker_concurrency=2)
    files += [HERE/"run.py",HERE/"PLAN.md",HERE.parent/"p25/run.py",PRIOR/"frozen_manifest.json",
              P2/"episodes.jsonl",*SCRIPTS.values(),ROOT/"src/socialrsi/workspace/unified.py"]
    m["hashes"].update({f.relative_to(ROOT).as_posix():sha256_file(f) for f in files})
    check(len(set(m["keys"]))==90 and m["paired_units"]==30 and
          len({s for x in m["extra"]["prompts"].values() for s in x.values()})==18,"coverage")
    return prefixes,tasks,json.loads(json.dumps(m,default=str)),prompts


def sample(t, prefixes, m, model):
    start = monotonic()
    k,a = t.item_payload["case"], t.arm
    pr = prefixes[k]
    h = m["extra"]["prompts"][k][a]
    turn = pr.visible.decision
    def checked(name,system,messages,**kwargs):
        check(len(messages)==1 and messages[0]["role"]=="user" and
              p._digest(dict(system=system,user=messages[0]["content"]))==h, "prompt drift")
        check(name==MODEL and kwargs["tools"] is None and kwargs["reasoning_effort"]==EFFORT,"settings")
        return model(name,system,messages,**kwargs)
    agent = p.build_social_tom_agent(method_id="A",benchmark="rhs",seat_name="seeker",episode_key="probe",
                                    call_model=checked,model=MODEL,reasoning_effort=EFFORT,
                                    budget_policy=t.budget_policy,semaphore=None)
    with decision_scope(turn, turn):
        result = agent.decide_turn(adapter=Seat(m["extra"]["probes"][k][a]),state=deepcopy(pr.visible),
                                   seat_name="seeker",turn_idx=turn,tag_prefix="probe")
    check(result.budget["model_calls"]==1 and not result.budget["tool_calls"] and not result.repair_attempted
          and not result.used_fallback, "not single decision")
    choice = result.action.payload["action"] if result.action else None
    outcomes = {o["choice"]:o for o in (pr.original,pr.alternate_rhs)}
    return {**t.manifest_entry(),"choice":choice,"submitted":result.raw_text,"prompt_sha256":h,
            "payoff":outcomes.get(choice,{}).get("payoff"),"elapsed_s":round(monotonic()-start,3),
            "error_category":result.error_category,
            **{v:result.budget[v] for v in ("model_calls","tool_calls","input_tokens","output_tokens","reasoning_tokens")}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true")
    args = parser.parse_args()
    if args.live and (RUN/"progress.json").exists() and read(RUN/"progress.json")["state"]=="completed":
        print("Already complete.")
        return
    prefixes,tasks,m,prompts = plan()
    preview = RUN/"preview_manifest.json"
    if not args.live:
        check(not (RUN/"frozen_manifest.json").exists(),"already frozen")
        for t in tasks:
            action = t.repeat%2
            def fake(*args,**kw):
                return dict(text=json.dumps(dict(action=action)),usage=dict(input_tokens=1,output_tokens=1))
            row = sample(t,prefixes,m,fake)
            target = prefixes[row["case"]].original["opponent_choice"]
            check(row["choice"]==action and row["payoff"]==(1 if action==target else -1),"score")
        p.save_snapshot(preview,m)
        p.save_snapshot(HERE/"inputs.json",prompts)
        print("6 histories, 12 program runs, 18 distinct prompts, 90 simulated decisions. No model requests.")
        return
    check(m==read(preview) and prompts==read(HERE/"inputs.json"),"preflight drift")
    creds,profiles = p.load_gateway_credentials_checked(tasks)
    profile, = profiles
    billing = p.load_billing(ROOT,creds,evaluated_credentials=tuple(profiles))
    def worker(t,scheduler):
        with p.ToolChat(profile) as chat:
            return sample(t,prefixes,m,chat)
    status = p.execute_batch(tasks=tasks,run_dir=RUN,frozen=m,prepare=lambda _:None,worker=worker,
        prices=p.load_prices(ROOT),billing_provider=billing,initial_concurrency=4,max_concurrency=4,
        docker_concurrency=2,show_progress=False,secrets=(profile.api_key,),**LIMITS)
    print({k:status[k] for k in ("state","completed_now","pending","error_count","stop_reason")})
    return int(status["state"]!="completed")


if __name__=="__main__":
    raise SystemExit(main())
