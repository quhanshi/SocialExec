"""Fixed CT decision at a verified shared history. Only --live enables model calls."""
from argparse import ArgumentParser
from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

from reports.SocialExec_20261220.p47 import audit as previous
from reports.SocialExec_20261220.p47.run import native, base, p
from reports.SocialExec_20261220.p47.select import ROOT, A, V, check, read, sha256_file, frozen

HERE = Path(__file__).resolve().parent
STUDY = ROOT/"runs/prefix/ct_shared_b28_p48"
LABEL = "p1:ct_b28:P0:ToM0:A:3"
ORDER = (A,V,V,A)
CAP = 8
STEPS = dict(max_private_steps_per_turn=4, max_model_calls_per_turn=5,
             max_tool_calls_per_turn=4, max_tokens_per_call=32768)


def folder(i):
    check(1 <= i <= len(ORDER), "unplanned slot")
    return STUDY / f"{i:02d}_{'base' if ORDER[i-1]==A else 'v45'}"


def history():
    row = frozen()[0]
    ids, histories, digests = set(), [], []
    for t in native.planned(row):
        rec, _, events, turns, _ = previous.verify(row,t,ids)
        check(rec["item"]=="ct_b28" and turns and ((t.arm_alias==A and rec["status"]=="complete")
              or (t.arm_alias==V and rec["status"]=="partial")), "P47 source changed")
        histories.append(events[:2])
        digests.append(rec["trace_sha256"])
    check(histories[0]==histories[1] and len(histories[0])==2,"P47 opening")
    return histories[0],digests


def plan(i, shared, digests):
    arm = ORDER[i-1]
    args = p.parse_args(["--dry-run","--prior-views","--case",LABEL,"--run-dir",str(folder(i)),
                         "--arms",arm,"--model",base.MODEL,"--effort",base.EFFORT,
                         "--concurrency","1","--docker-concurrency","1"])
    prefixes, raw, m = p.plan(args)
    original, = raw
    prefix = prefixes[LABEL]
    check(prefix.history==shared and prefix.visible.decision==2 and len(prefix.prior_views)==1,
          "P1 and P47 history mismatch")
    task = replace(original, repeat=(i-1)//2, budget_policy=replace(original.budget_policy,**STEPS))
    check(task.arm_alias==arm and task.evaluated_seat=="P0" and not m["transport_streaming"], "transport")
    if arm==V:
        check(m["docker_image_id"] and m["shell_workspaces"][task.arm]["revision"]==8, "workspace")
    m["budget"].update(STEPS)
    m.update(experiment_id="workspace/ct_b28_p48", tasks=[task.manifest_entry()], keys=[task.record_key])
    m["extra"].update(p48_slot=i, p47_digests=digests, limits=dict(**base.LIMITS,max_requests=CAP))
    for path in (Path(__file__),HERE/"PLAN.md",Path(previous.__file__),Path(native.__file__),
                 Path(base.__file__),Path(native.cross.__file__),*sorted((ROOT/"src/socialrsi/workspace").rglob("*.py"))):
        m["hashes"][path.resolve().relative_to(ROOT).as_posix()] = sha256_file(path)
    return task, prefix, json.loads(json.dumps(m,default=str))


def sample(task, prefix, m, root, model, semaphore, *, live):
    system, messages = p.SEATS["ct"]().render_turn_prompt(prefix.visible,"P0")
    opening = {}

    def send(name, prompt, history, tools=None, **kw):
        check(name==base.MODEL and kw["reasoning_effort"]==base.EFFORT and
              0 < kw["max_tokens"] <= STEPS["max_tokens_per_call"], "model protocol")
        if not opening:
            check(prompt.startswith(system) and messages==history and len(messages)==1 and
                  not any(k in prompt+history[0]["content"] for k in (LABEL, task.other_roles, "opponent_goal",
                          "env_seed", "offline_truth")), "privileged or changed view")
            if task.arm_alias==A:
                check(prompt==system and not tools, "text drift")
            else:
                check([t["name"] for t in tools]==["bash"], "workspace drift")
            opening.update(system=prompt,user=messages[0]["content"],tools=deepcopy(tools))
            if live:
                check(p._digest(opening)==m["extra"]["opening_sha256"], "opening drift")
        return model(name,prompt,history,tools=tools,**kw)

    with base.decision_scope(2,3):
        result = p.sample(task,prefix,send,root,semaphore,docker_image=m["docker_image_id"] or "unused")
    check(opening and (result["parse_failed"] or result["outcome"]["terminal"]), "not a terminal decision")
    return result, opening


def launch(task,prefix,m,root):
    creds,profiles=p.load_gateway_credentials_checked([task])
    profile,=profiles
    billing=p.load_billing(ROOT,creds,evaluated_credentials=tuple(profiles))

    def worker(t,scheduler):
        journal = base.ACTIVE_REQUEST.get().journal
        old = journal.admission
        journal.admission = lambda: old() or ("request_limit_reached" if journal.snapshot()["requests"] >= CAP else None)
        try:
            with p.ToolChat(profile) as chat:
                row,_ = sample(t,prefix,m,root,chat,scheduler.docker_semaphore,live=True)
        finally:
            journal.admission=old
        print(root.name,(row["outcome"] or {}).get("terminal_score"),row["model_calls"],
              row["input_tokens"]+row["output_tokens"],flush=True)
        return row

    return p.execute_batch(tasks=[task], run_dir=root, frozen=m, prepare=lambda _:None, worker=worker,
                           prices=p.load_prices(ROOT), billing_provider=billing, initial_concurrency=1,
                           max_concurrency=1, docker_concurrency=1, show_progress=False, secrets=(profile.api_key,),
                           **base.LIMITS)


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true")
    args=parser.parse_args()
    os.environ["SOCIALEXEC_STREAM"]="0"
    shared,digests = history()
    jobs, openings = [], {}
    for i,arm in enumerate(ORDER,1):
        root=folder(i)
        task,prefix,m=plan(i,shared,digests)
        if not args.live:
            check(not (root/"frozen_manifest.json").exists(),"leave prior samples intact")
            with TemporaryDirectory() as temp:
                test=native.cross.probe("ct",task,prefix)
                result,opening=sample(task,prefix,m,Path(temp),test,BoundedSemaphore(1),live=False)
                check(result["tool_calls"]==int(arm==V) and not result["parse_failed"], "preview")
        else:
            opening=read(root/"opening.json")
        m["extra"]["opening_sha256"]=p._digest(opening)
        if not args.live:
            p.save_snapshot(root/"opening.json",opening)
            p.save_snapshot(root/"preview_manifest.json",m)
        else:
            check(m==read(root/"preview_manifest.json"), "preflight mismatch")
        check(openings.setdefault(arm,opening)==opening, "repeat mismatch")
        jobs.append((task,prefix,m,root))
    check(openings[A]["user"]==openings[V]["user"], "unequal histories")
    if not args.live:
        print("P1 and both P47 histories match. 4 single-decision previews. No paid calls.")
        return
    errors=0
    for job in jobs:
        root=job[-1]
        if any((root/f).exists() for f in ("frozen_manifest.json","requests.jsonl","episodes.jsonl")):
            print(root.name,"already attempted")
            continue
        status=launch(*job)
        errors=errors+1 if status["error_count"] else 0
        print(root.name,status["state"],status["stop_reason"],flush=True)
        if errors>=2 or status["stop_reason"] not in (None,"token_budget_reached","request_limit_reached",
                                                       "balance_budget_reached"):
            break


if __name__=="__main__":
    main()
