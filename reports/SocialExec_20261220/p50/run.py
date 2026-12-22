"""P50 CT single decisions. Local preflight is the default. Only --live can send a request."""
import argparse
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

from reports.SocialExec_20261220.p48 import run as fixed
from reports.SocialExec_20261220.p49 import run as price
from reports.SocialExec_20261220.p47.select import ROOT, A, V, check, read, sha256_file
from socialrsi.workspace import ct_offers

HERE = Path(__file__).resolve().parent
STUDY = ROOT/"runs/prefix/ct_offers_p50"
NEW = "SocialExecV4.6"
ORDER = (A,V,NEW,NEW,V,A)
CODES = {A:"base",V:"v45",NEW:"v46"}
LIMITS = dict(price.LIMITS,max_requests=6,max_tokens=80_000)
p, base = fixed.p, fixed.base


def directory(i):
    return STUDY/f"{i:02d}_{CODES[ORDER[i-1]]}"


def evidence(prefix):
    side = prefix.source["evaluated_seat"]
    projection = p._trial_projection(p.SEATS["ct"](),prefix.visible,side,prefix.visible.decision)
    return ct_offers.preview(ct_offers.catalogue(projection["parameters"],projection["public_moves"],side))


def check_input(opening, arm, prefix):
    system, messages = p.SEATS["ct"]().render_turn_prompt(prefix.visible,prefix.source["evaluated_seat"])
    text = messages[0]["content"]
    extra = "\n\n"+evidence(prefix)["text"] if arm==NEW else ""
    check(opening["user"]==text+extra and opening["system"].startswith(system), "non-native prefix")
    check(not any(s in opening["user"]+opening["system"] for s in (
        prefix.label,prefix.source["other_roles"],"opponent_goal","env_seed","terminal_score","offline_truth")),
        "private or evaluation field reached the model")
    if arm==A:
        check(not opening["tools"] and opening["system"]==system, "text arm")
    else:
        check([t["name"] for t in opening["tools"]]==["bash"] and
              ("w.offers" in opening["system"])==(arm==NEW), "wrong capabilities")
    if prefix.label==fixed.LABEL:
        old=read(fixed.HERE/"inputs.json")
        check(text==old["shared_user"], "P48 user input drift")
        if arm in (A,V):
            check(opening["system"]==old["systems"][arm] and opening["tools"]==old["tools"][arm],
                  "P48 reference arm changed")


def plan(i, arm, label, root, study, files):
    args = p.parse_args(["--dry-run","--prior-views","--case",label,"--run-dir",str(root),"--arms",arm,
                         "--model",base.MODEL,"--effort",base.EFFORT,"--concurrency","1","--docker-concurrency","1"])
    prefixes,tasks,m = p.plan(args)
    task, = tasks
    prefix = prefixes[label]
    task = replace(task, repeat=(i-1)//3, budget_policy=replace(task.budget_policy,**fixed.STEPS))
    check(task.arm_alias==arm and not m["transport_streaming"] and not m.get("domain_tools"), "protocol drift")
    if arm!=A:
        ws = m["shell_workspaces"][task.arm]
        check(ws["revision"]==(9 if arm==NEW else 8) and bool(ws.get("ct_offers"))==(arm==NEW)
              and m["docker_image_id"]==read(fixed.folder(2)/"frozen_manifest.json")["docker_image_id"],
              "incorrect image or workspace")
    m["budget"].update(fixed.STEPS)
    m.update(experiment_id="workspace/"+study, tasks=[task.manifest_entry()], keys=[task.record_key])
    m["extra"].update(study=study,slot=i,limits=LIMITS)
    for path in (Path(__file__),Path(fixed.__file__),Path(price.__file__),Path(base.__file__),
                 *files,*sorted((ROOT/"src/socialrsi/workspace").rglob("*.py"))):
        m["hashes"][path.resolve().relative_to(ROOT).as_posix()]=sha256_file(path)
    return task,prefix,json.loads(json.dumps(m,default=str))


def sample(task,prefix,m,root,model,semaphore,*,live):
    opening = {}
    def send(name,system,messages,tools=None,**kw):
        check(name==base.MODEL and kw["reasoning_effort"]==base.EFFORT and
              0 < kw["max_tokens"] <= fixed.STEPS["max_tokens_per_call"], "model protocol")
        check(not tools or task.arm_alias!=A and [t["name"] for t in tools]==["bash"],"tools")
        if not opening:
            check(len(messages)==1 and messages[0]["role"]=="user","prior private conversation")
            opening.update(system=system,user=messages[0]["content"],tools=deepcopy(tools))
            check_input(opening,task.arm_alias,prefix)
            if live:
                check(p._digest(opening)==m["extra"]["opening_sha256"],"preflight input mismatch")
        return model(name,system,messages,tools=tools,**kw)
    with base.decision_scope(prefix.visible.decision,len(prefix.history)+1):
        result=p.sample(task,prefix,send,root,semaphore,docker_image=m["docker_image_id"] or "unused")
    check(opening and (prefix.label!=fixed.LABEL or result["parse_failed"] or result["outcome"]["terminal"]),
          "not a terminal P48 decision")
    return result,opening


def probe(arm):
    # The probe is disposable and never passed to live tasks. Both terminal scores are deliberately wrong.
    test = "assert len(w.offers)>0" if arm==NEW else "assert not hasattr(w,'offers')"
    code = ("python -m w compare <<'PY'\nimport w\n"+test+"\n"
            "w.branches([{'action':'accept'},{'action':'withdraw'}],lambda a:{'end':(1,-999)})\nPY")
    first=True
    def fake(*args,**kw):
        nonlocal first
        tools=[dict(name="bash",id="probe",input=dict(command=code))] if first and arm!=A else []
        first=False
        return dict(text="" if tools else json.dumps(dict(action="withdraw")),tool_calls=tools,
                    finish_reason="tool_calls" if tools else "stop",usage=dict(input_tokens=1,output_tokens=1))
    return fake


def preflight(t,prefix,m,root,live):
    if not live:
        check(not (root/"frozen_manifest.json").exists(),"preserve launched task")
        with TemporaryDirectory() as tmp:
            rec,opening=sample(t,prefix,m,Path(tmp),probe(t.arm_alias),BoundedSemaphore(1),live=False)
            tr=read(Path(tmp)/rec["trace"])
            audit=tr["turns"][0]["audit"]
            check(rec["tool_calls"]==int(t.arm_alias!=A) and not rec["parse_failed"] and
                  rec["outcome"]["action"]["outcome"]=="withdraw","preview action")
            if t.arm_alias!=A:
                event,=audit["bash_audit"]
                check(event.get("comparison_committed")==1 and event["result_delivered"],"missing comparison")
                table=event["comparison"]
                if t.arm_alias==NEW:
                    ev=evidence(prefix)
                    check([r["expected"] for r in table["rows"]]==[ev["accept"],ev["withdraw"]] and
                          len(table["ct_checks"]["corrections"])==2 and all(
                              audit["ct_offer_evidence"][k]==v for k,v in ev.items()),"incorrect host net values")
                else:
                    check("ct_checks" not in table and table["rows"][0]["expected"]==-999,"V4.5 changed")
    else:
        opening=read(root/"opening.json")
        check_input(opening,t.arm_alias,prefix)
    m["extra"]["opening_sha256"]=p._digest(opening)
    if not live:
        p.save_snapshot(root/"opening.json",opening)
        p.save_snapshot(root/"preview_manifest.json",m)
    else:
        check(m==read(root/"preview_manifest.json"),"changed protocol since preflight")
    return opening


@contextmanager
def caps(journal):
    with price.price_cap(journal):
        previous=journal.admission
        journal.admission=lambda:previous() or ("request_limit_reached" if journal.snapshot()["requests"]>=LIMITS["max_requests"] else None)
        try:
            yield
        finally:
            journal.admission=previous


def launch(task,prefix,m,root):
    creds,profiles=p.load_gateway_credentials_checked([task])
    profile,=profiles
    billing=p.load_billing(ROOT,creds,evaluated_credentials=tuple(profiles))
    def worker(t,scheduler):
        with caps(base.ACTIVE_REQUEST.get().journal), p.ToolChat(profile) as chat:
            row,_=sample(t,prefix,m,root,chat,scheduler.docker_semaphore,live=True)
        print(root.name,(row["outcome"] or {}).get("terminal_score"),row["model_calls"],
              row["input_tokens"]+row["output_tokens"],flush=True)
        return row
    return p.execute_batch(tasks=[task],run_dir=root,frozen=m,prepare=lambda _:None,worker=worker,
        prices=p.load_prices(ROOT),billing_provider=billing,initial_concurrency=1,max_concurrency=1,
        docker_concurrency=1,show_progress=False,secrets=(profile.api_key,),
        max_tokens=LIMITS["max_tokens"],max_balance_drop=LIMITS["max_balance_drop"])


def submit(jobs):
    errors=0
    for job in jobs:
        root=job[-1]
        if any((root/f).exists() for f in ("frozen_manifest.json","requests.jsonl","episodes.jsonl")):
            print(root.name,"already attempted",flush=True)
            continue
        status=launch(*job)
        reason=status["stop_reason"]
        errors=errors+1 if status["error_count"] or reason=="missing_price_or_usage" else 0
        print(root.name,status["state"],reason,status["usage"]["requests"],flush=True)
        if errors>=2 or reason not in (None,"missing_price_or_usage","token_budget_reached","provider_price_reached",
                                        "balance_budget_reached","request_limit_reached"):
            break


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true")
    args=parser.parse_args()
    os.environ["SOCIALEXEC_STREAM"]="0"
    shared,digests=fixed.history()
    jobs,starts=[],{}
    for i,arm in enumerate(ORDER,1):
        root=directory(i)
        task,prefix,m=plan(i,arm,fixed.LABEL,root,"ct_offers_p50",[HERE/"PLAN.md",fixed.HERE/"inputs.json"])
        check(prefix.history==shared and prefix.visible.decision==2 and len(prefix.prior_views)==1,"prefix mismatch")
        m["extra"].update(p47_digests=digests)
        opening=preflight(task,prefix,m,root,args.live)
        check(starts.setdefault(arm,opening)==opening,"repeat mismatch")
        jobs.append((task,prefix,m,root))
    check(len({t.pair_key for t,_,_,_ in jobs})==2 and len({t.record_key for t,_,_,_ in jobs})==6,"pair keys")
    if args.live:
        submit(jobs)
    else:
        print("Six offline checks. P48 reference arms unchanged. CT comparison corrected two false payoffs.")


if __name__=="__main__":
    main()
