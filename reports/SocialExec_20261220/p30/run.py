"""Execute a small, paired SocialExec pilot. No model requests without --live."""
import argparse
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from reports.SocialExec_20261220.p27 import run as prev
from reports.SocialExec_20261220.p27.manual import build
from reports.SocialExec_20261220.p28.run import CAP, EFFORT, MODEL
from socialrsi.experiments import social_tom_prefix as p
from socialrsi.experiments.resources import ROOT, sha256_file
from socialrsi.runtime.accounting import decision_scope
from socialrsi.workspace.unified import check_ready

HERE = Path(__file__).resolve().parent
RUN = ROOT / "runs/prefix/socialexec_review_p30"
ARMS = ("SocialExecV2","SocialExecV3")
LIMITS = dict(max_tokens=240000, max_balance_drop="0.32")
check, read = prev.check, prev.read
CODE = b"""# Rule B for the next hider choice
import w
h = w.c['round_history']
pred = 1 - h[-1]['my_choice']
hits = sum(1 - a['my_choice'] == b['opponent_choice'] for a,b in zip(h,h[1:]))
w.predict(pred)
print(f"B_fit={hits}/{len(h)-1} pred_opp={pred} action={pred}")
"""
GUIDE = ("For this decision, create and run a reusable auto.py to compare at least two hypotheses "
         "of your own about the hider. Register your main prediction and candidate functions via "
         "w.predict(value, candidates=...). Then submit your action.")


class Seat(p.SEATS["rhs"]):
    def __init__(self, controlled):
        super().__init__()
        self.controlled = controlled

    def render_turn_prompt(self, state, seat_name):
        system, messages = super().render_turn_prompt(state,seat_name)
        if self.controlled:
            system = build.GAME + "\n" + build.RULES
            if state.decision == 12:
                system += " The hider also follows that same rule without error in round 12."
        elif state.decision == 11:
            system += "\n" + GUIDE
        return system, messages


def cases():
    out = {}
    for k,(y,o) in build.CONTROL.items():
        pairs = [list(map(int,xy)) for xy in zip(y,o)]
        valid = [name for name in "ABCD" if sum(build.predictions(*a)[name]==b[1]
                  for a,b in zip(pairs,pairs[1:])) >= 7]
        rule, = valid
        out[k] = dict(plays=pairs, target=build.predictions(*pairs[-1])[rule], rule=rule)
    archive = read(prev.OLD/"frozen_manifest.json")
    for label,spec in archive["extra"]["cases"].items():
        k = label.split(":")[1][-3:]
        plays = [list(pair) for pair in prev.source.opening(spec)]
        target = spec["blind"][0]["opponent_choice"]
        check((plays,target)==(history27(k),build.build({"s04":"R1","s05":"R2","s03":"R3"}[k])["answer"]),
              "P27 public history or response changed")
        out[k] = dict(plays=plays,target=target,rule=None)
    check(len(out)==7,"case coverage")
    return out


def history27(k):
    import re
    text = read(prev.HERE/"inputs"/f"{k}_shown.json")["user"]
    return [list(map(int,t)) for t in re.findall(r"you=([01]), opponent=([01])",text)]


def plan():
    specs = cases()
    def group(keys, reps, arms):
        units = [dict(item_id=k,cluster_key=k,evaluated_seat="seeker",other_roles="replay",
                      repeat=r,opening_sha256=p._digest(specs[k]["plays"]))
                 for r in range(reps) for k in (keys[r:]+keys[:r])]
        return p.build_counterbalanced_episodes(benchmark="rhs", protocol_version="p30_two_turn",
                split="screen",unit_specs=units,arms=arms,model=MODEL,effort=EFFORT,run_mode="p30")
    tasks = group(list(build.CONTROL),2,ARMS)+group(sorted(set(specs)-set(build.CONTROL)),1,ARMS[1:])
    tasks = [replace(t,budget_policy=replace(t.budget_policy,max_tokens_per_call=CAP,
                max_tool_calls_per_turn=4,max_private_steps_per_turn=4,max_model_calls_per_turn=5)) for t in tasks]
    m = p.frozen_with_transport(p.rhs.build_manifest(tasks))
    check(len(set(m["keys"]))==19 and m["docker_image_id"],"missing tasks or image")
    m.update(experiment_id="workspace/review_p30",protocol_version="p30_two_turn")
    files = [HERE/"run.py",HERE/"PLAN.md",prev.HERE/"run.py",prev.source.HERE/"context_audit.py",
             build.HERE/"build.py",prev.HERE/"decisions.csv",prev.OLD/"frozen_manifest.json",
             Path(p.__file__), ROOT/"src/socialrsi/workspace/shell_lib/w/candidates.py"]
    m["hashes"].update({f.resolve().relative_to(ROOT).as_posix():sha256_file(f) for f in files})
    m["extra"].update(cases=specs,limits=LIMITS,script_sha256=prev.source.digest(CODE))
    return tasks,m


def prior(agent, plays, n):
    for i in range(n):
        view = prev.source.visible(plays[:i])
        agent.workspace.begin_turn(**p._trial_projection(Seat(True),view,"seeker",i+1))


def warmup(task,plays,image):
    replies = iter([prev.fake(0,"python auto.py"),prev.fake(plays[8][0]),prev.fake(plays[9][0])])
    a = prev.agent(task,lambda *args,**kw: next(replies),image)
    prior(a,plays,8)
    ws = a.workspace
    ws.files["auto.py"] = CODE
    for n in (9,10):
        v = prev.source.visible(plays[:n-1])
        res = a.decide_turn(adapter=Seat(True),state=v,seat_name="seeker",turn_idx=n,tag_prefix="offline")
        check(res.audit["forecast"]["value"] == 1-plays[n-2][0] != plays[n-1][1],"wrong old forecast")
    check(len(ws.audit)==2 and check_ready(ws.files,ws.audit) and set(ws.files)=={"auto.py"},"warmup")
    return ws.audit


def play(t, m, fixtures, model, semaphore=None, *, live=False, output_dir=RUN):
    k = t.item_id
    spec = m["extra"]["cases"][k]
    fixed = bool(spec["rule"])
    plays = deepcopy(spec["plays"])
    seat = Seat(fixed)
    starts, steps = [], []
    def capture(name,system,messages,tools=None,**kwargs):
        if len(starts)==len(steps):
            check(len(messages)==1 and [tool["name"] for tool in tools]==["bash"],"unexpected first request")
            body = messages[0]["content"]
            check(f"Round {len(plays)+1}: you=" not in body and "q_truth" not in body,"public input")
            starts.append(dict(system=system,user=body,tools=tools))
            if live and not steps:
                check(p._digest(starts[0])==m["extra"]["openings"][k][t.arm],"opening drift")
        return model(name,system,messages,tools=tools,**kwargs)
    agent = prev.agent(t,capture,m["docker_image_id"],semaphore)
    ws = agent.workspace
    prior(agent,plays,10)
    if fixed:
        ws.files["auto.py"] = CODE
        ws.audit.extend(deepcopy(fixtures[k]))
        for e in ws.audit:
            ws._runs.append(dict(sh=e["command"],out=e["stdout"],err=e["stderr"]))
    check(ws.manifest()==m["shell_workspaces"][t.arm],"workspace drift")
    for n in (11,12):
        view = prev.source.visible(plays)
        before = ws.files.get("auto.py")
        with decision_scope(n,n):
            result = agent.decide_turn(adapter=seat,state=view,seat_name="seeker",turn_idx=n,tag_prefix="p30")
        a = result.audit
        if n==11 and fixed:
            check(a["forecast_feedback"]["consecutive_misses"]==2 and
                  a["bash_audit"][0]["stdout"].strip()==f"B_fit={build.build(k)['counts'][1]}/9 pred_opp={1-plays[-1][0]} action={1-plays[-1][0]}"
                  and a["bash_audit"][0]["result_delivered"],"old program not delivered")
        y = result.action.payload["action"] if result.action else None
        target = spec["target"] if n==11 else build.predictions(*plays[-1])[spec["rule"]] if fixed else None
        current = ws.files.get("auto.py")
        step = dict(turn=n,choice=y,target=target,first=starts[-1],budget=result.budget,
                    submitted=result.raw_text,repair=result.repair_attempted,audit=a,
                    changed=current!=before,armed=check_ready(ws.files,ws.audit),
                    source=None if current is None else current.decode("utf8","replace"))
        steps.append(step)
        if y is None or n==12:
            break
        plays.append([y,target])
    path = f"transcripts/{k}-{t.arm_alias}-{t.repeat}.json"
    row = {**t.manifest_entry(),"trace":path,"choices":[s["choice"] for s in steps]}
    if live:
        p.save_snapshot(output_dir/path,dict(**row,steps=steps))
    return row, starts[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true")
    args = parser.parse_args()
    tasks,m = plan()
    warm = RUN/"warmup.json"
    preview = RUN/"preview_manifest.json"
    if not args.live:
        check(not (RUN/"frozen_manifest.json").exists(),"already frozen")
        fixtures = {k:warmup(tasks[0],m["extra"]["cases"][k]["plays"],m["docker_image_id"]) for k in build.CONTROL}
        p.save_snapshot(warm, fixtures)
        openings = {k:{} for k in m["extra"]["cases"]}
        for t in tasks:
            if t.repeat:
                continue
            _,first = play(t,m,fixtures,lambda *args,**kwargs:prev.fake(0))
            if t.item_id in build.CONTROL:
                check(("Before deciding, check" in first["user"]) == (t.arm_alias==ARMS[1]),"review switch")
            openings[t.item_id][t.arm] = p._digest(first)
        p.save_snapshot(preview,{**m,"extra":{**m["extra"],"openings":openings,"warmup":sha256_file(warm)}})
        print("19 windows prepared. Docker preflight complete. No paid calls.")
        return
    m["extra"].update(openings=read(preview)["extra"]["openings"],warmup=sha256_file(warm))
    check(m==read(preview),"plan drift")
    if (RUN/"episodes.jsonl").exists() and {r["record_key"] for r in p.read_jsonl(RUN/"episodes.jsonl")}==set(m["keys"]):
        print("Already complete.")
        return
    fixtures = read(warm)
    creds,profiles = p.load_gateway_credentials_checked(tasks)
    profile, = profiles
    billing = p.load_billing(ROOT,creds,evaluated_credentials=tuple(profiles))
    def worker(t,scheduler):
        with p.ToolChat(profile) as chat:
            out = play(t,m,fixtures,chat,scheduler.docker_semaphore,live=True)[0]
        print("Finished",out["trace"],flush=True)
        return out
    status = p.execute_batch(tasks=tasks,run_dir=RUN,frozen=m,prepare=lambda _:None,worker=worker,
                prices=p.load_prices(ROOT),billing_provider=billing,initial_concurrency=3,max_concurrency=3,
                docker_concurrency=2,show_progress=False,secrets=(profile.api_key,),**LIMITS)
    print({k:status[k] for k in ("state","completed_now","pending","error_count","stop_reason")})
    return int(status["state"]!="completed")


if __name__=="__main__":
    raise SystemExit(main())
