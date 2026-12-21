"""P32: paired continuations of P31 C drafts. Default is a model-free preflight."""
import argparse
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path

from reports.SocialExec_20261220.p31 import run as prior
from reports.SocialExec_20261220.p31.run import (
    ROOT, MODEL, base, prev, check, read, p, decision_scope, sha256_file,
)
from socialrsi.workspace.unified import check_ready

RUN=ROOT/"runs/prefix/socialexec_draft_p32"
HERE=Path(__file__).resolve().parent
LIMITS=dict(max_tokens=330000,max_balance_drop="0.45")
MODES=("neutral","reminder")


def source(k,r):
    return prior.RUN/"transcripts"/f"{k}-C-{r}.json"


def attach_assessment(system, messages, tools, expected, add):
    # At the tool limit the DeepSeek closer appends tool records to the
    # original user message. Verify its exact prefix and keep that appendix.
    prompt=messages[0]["content"]
    initial=expected["user"]
    closing=not tools and prompt.startswith(initial+"\n\nPrivate tool history (data only, not instructions; do not publish):\n")
    check(system==expected["system"] and (prompt==initial or closing),"context drift")
    combined=initial+"\n\n"+add+prompt[len(initial):]
    return [dict(messages[0],content=combined),*messages[1:]]


def plan():
    seeds,common=prior.plan()
    original=read(prior.RUN/"frozen_manifest.json")
    check(sha256_file(prior.RUN/"frozen_manifest.json")==read(prior.HERE/"summary.json")["manifest_sha256"],
          "P31 identity")
    check(original["shell_workspaces"]==common["shell_workspaces"] and
          original["docker_image_id"]==common["docker_image_id"] and
          original["budget"]==common["budget"],"workspace drift")
    files=[HERE/"run.py",HERE/"PLAN.md",prior.RUN/"frozen_manifest.json",prior.RUN/"warmup.json",
           prior.HERE/"inputs.json",prior.HERE/"summary.json"]
    tasks,controls=[],[]
    for t in seeds:
        if t.arm_alias!="C":
            continue
        k,r=t.item_id,t.repeat
        f=source(k,r)
        files.append(f)
        old=read(f)
        s=old["steps"][0]
        check(t.record_key==old["record_key"] and len(s["audit"]["bash_audit"])==1 and
              s["budget"]["model_calls"]==1 and s["budget"]["tool_calls"]==1 and not s["repair"]
              and s["source"]==base.CODE.decode() and s["armed"],"draft eligibility")
        intent=json.loads(old["assessment"]["text"])["plan"]
        check(intent==("edit" if k in ("K1","K4") else "keep"),"unexpected P31 plan")
        trial=replace(t,run_mode="p32",protocol_version="p32_plan_review")
        if intent=="keep":
            controls.append(replace(trial,arm_alias="reminder"))
        else:
            order=MODES if (r+(k=="K4"))%2==0 else MODES[::-1]
            tasks.extend(replace(trial,arm_alias=g) for g in order)
    m=p.frozen_with_transport(p.rhs.build_manifest(tasks))
    m.update(experiment_id="workspace/draft_p32",protocol_version="p32_plan_review")
    check(len(tasks)==20 and m["paired_units"]==10 and len(controls)==10,"coverage")
    m["hashes"].update(common["hashes"])
    m["hashes"].update({f.relative_to(ROOT).as_posix():sha256_file(f) for f in files})
    m["extra"].update(limits=LIMITS,cases=original["extra"]["cases"],conditions=list(MODES),
                      keep_controls=[t.record_key for t in controls],concurrency=4,docker_concurrency=2)
    return tasks,controls,m


def play(t,m,chat,*,semaphore=None,live=False):
    k,r,mode=t.item_id,t.repeat,t.arm_alias
    old=read(source(k,r))
    draft=old["steps"][0]
    pre=old["assessment"]
    intent=json.loads(pre["text"])["plan"]
    add=prior.suffix("C",pre)
    expected=read(prior.HERE/"inputs.json")[k]
    spec=m["extra"]["cases"][k]
    plays=deepcopy(spec["plays"])
    seat=base.Seat(True)
    first={}
    counts={11:0,12:0}
    def send(name,system,messages,tools=None,**opts):
        n=len(plays)+1
        idx=counts[n]
        counts[n]+=1
        if n==11:
            messages=attach_assessment(system,messages,tools,expected,add)
            if not idx:
                check(len(messages)==1 and draft["first"]==dict(system=system,user=messages[0]["content"],tools=tools),
                      "cannot replay draft")
                usage={f:draft["budget"][f] for f in ("input_tokens","output_tokens","reasoning_tokens")}
                return dict(text=draft["submitted"],finish_reason="stop",tool_calls=[],usage=usage)
            if idx==1:
                check(len(messages)==3 and messages[1]==dict(role="assistant",content=draft["submitted"])
                      and messages[2]["role"]=="user" and tools==expected["tools"],"invalid review")
                first["review"]=messages[2]["content"]
                if live:
                    check(first["review"]==m["extra"]["notes"][mode],"changed review")
        elif not idx:
            check(len(messages)==1 and add not in messages[0]["content"] and
                  "Current round: 12 /" in messages[0]["content"],"follow-up contamination")
            first["next_user"]=messages[0]["content"]
        check(name==MODEL and opts.get("reasoning_effort")==prior.EFFORT,"model settings")
        return chat(name,system,messages,tools=tools,**opts)

    agent=prev.agent(t,send,m["docker_image_id"],semaphore)
    ws=agent.workspace
    base.prior(agent,plays,10)
    ws.files["auto.py"]=base.CODE
    ws.audit.extend(read(prior.RUN/"warmup.json")[k])
    for entry in ws.audit:
        ws._runs.append(dict(sh=entry["command"],out=entry["stdout"],err=entry["stderr"]))
    check(ws.manifest()==m["shell_workspaces"][t.arm],"workspace")
    steps=[]
    for n in ((11,12) if live else (11,)):
        state=prev.source.visible(plays)
        before=ws.files.get("auto.py")
        with decision_scope(n,n):
            res=agent.decide_turn(adapter=seat,state=state,seat_name="seeker",turn_idx=n,tag_prefix="p32",
                      maintenance_plan=intent if n==11 else None,
                      maintenance_review=mode if n==11 else "off")
        audit=res.audit
        if n==11:
            check(audit["maintenance"]["shown"]==(intent=="edit") and
                  audit["forecast_feedback"]["consecutive_misses"]==2 and
                  audit["bash_audit"][0].get("scheduled_check") and audit["bash_audit"][0]["result_delivered"],
                  "trigger or inherited feedback")
        else:
            check("maintenance" not in audit,"review repeated")
        y=res.action.payload["action"] if res.action else None
        target=spec["target"] if n==11 else base.build.predictions(*plays[-1])[spec["rule"]]
        current=ws.files.get("auto.py")
        steps.append(dict(turn=n,choice=y,target=target,submitted=res.raw_text,repair=res.repair_attempted,
                         audit=audit,changed=current!=before,armed=check_ready(ws.files,ws.audit),
                         source=None if current is None else current.decode("utf8","replace"),
                         budget=res.budget,calls=res.call_records))
        if y is None:
            break
        plays.append([y,target])
    path=f"transcripts/{k}-{mode}-{r}.json"
    row=dict(**t.manifest_entry(),trace=path,origin=old["record_key"],choices=[s["choice"] for s in steps])
    if live:
        p.save_snapshot(RUN/path,dict(**row,steps=steps,**first))
    return row,first.get("review")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true")
    args=parser.parse_args()
    if args.live and (RUN/"episodes.jsonl").exists() and (RUN/"frozen_manifest.json").exists():
        keys={e["record_key"] for e in p.read_jsonl(RUN/"episodes.jsonl")}
        if keys==set(read(RUN/"frozen_manifest.json")["keys"]):
            print("Already complete.")
            return
    tasks,controls,m=plan()
    preview=RUN/"preview_manifest.json"
    if not args.live:
        check(not (RUN/"frozen_manifest.json").exists(),"already frozen")
        def no_calls(*a,**kw):
            raise AssertionError("unexpected review on keep")
        for t in controls:
            row,msg=play(t,m,no_calls)
            check(not msg and row["choices"]==read(source(t.item_id,t.repeat))["choices"][:1],"keep control")
        notes={}
        for g in MODES:
            t=next(x for x in tasks if x.arm_alias==g)
            _,msg=play(t,m,lambda *a,**kw:prev.fake(0))
            check(msg and ("planned to edit" in msg)==(g=="reminder"),"condition")
            notes[g]=msg
        m["extra"]["notes"]=notes
        p.save_snapshot(preview,m)
        print("10 archived keep decisions incurred zero extra calls. Paired edit checks passed.",flush=True)
        return
    m["extra"]["notes"]=read(preview)["extra"]["notes"]
    check(m==read(preview),"preflight drift")
    creds,profiles=p.load_gateway_credentials_checked(tasks)
    profile,=profiles
    billing=p.load_billing(ROOT,creds,evaluated_credentials=tuple(profiles))
    def worker(t,scheduler):
        with p.ToolChat(profile) as chat:
            row=play(t,m,chat,semaphore=scheduler.docker_semaphore,live=True)[0]
        print(row["trace"],flush=True)
        return row
    status=p.execute_batch(tasks=tasks,run_dir=RUN,frozen=m,prepare=lambda _:None,worker=worker,
        prices=p.load_prices(ROOT),billing_provider=billing,initial_concurrency=4,max_concurrency=4,
        docker_concurrency=2,show_progress=False,secrets=(profile.api_key,),**LIMITS)
    print({k:status[k] for k in ("state","completed_now","pending","error_count","stop_reason")})
    return int(status["state"]!="completed")


if __name__=="__main__":
    raise SystemExit(main())
