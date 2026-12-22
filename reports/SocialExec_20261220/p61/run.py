"""Small fixed P61 development batches. Dry-run before --live. No automatic game retries."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
from dataclasses import replace
from functools import partial
import json
import os
from pathlib import Path
from types import SimpleNamespace

from reports.SocialExec_20261220.p60 import run as original
from socialrsi.agents.social_tom.workspace_c import workspace_options
from socialrsi.experiments import social_tom_suite as suite, social_tom_prefix as p
from socialrsi.experiments.resources import ROOT, sha256_file
from socialrsi.experiments.social_review import MODEL, LIMITS, DOCKER, check, read
from socialrsi.runtime.scheduler import AdaptivePoolScheduler
from socialrsi.workspace.shell import ShellWorkspace

HERE = Path(__file__).resolve().parent
STUDY = ROOT / "runs/socialexec_p61"
ARMS = {"A": "text_base", "S": "socialexec", "SD": "socialexec_domain"}
BATCHES = {"ct": ("ct",), "interactive": ("rhs","hanabi"), "rhs": ("rhs",), "hanabi": ("hanabi",)}
CAPS = {"ct": (3_000_000, "1.50"), "interactive": (15_000_000, "3.75"),
        "rhs": (5_000_000, "1.50"), "hanabi": (11_000_000, "2.75")}
POLICY = ROOT / "src/socialrsi/agents/social_tom/deliberation"


def panel():
    check(sha256_file(original.LIST) == "56a59642b5fd3a991f5709eaa6e757e639fc3fe645336918b7aee1fef18008fe",
          "P60 selection changed")
    with original.LIST.open(encoding="utf-8-sig", newline="") as f:
        cases = list(csv.DictReader(f))
    out = []
    for game in ("ct","rhs","hanabi"):
        batch = [r for r in cases if r["benchmark"] == game]
        items = sorted({x["item_id"] for x in batch})
        for r in batch:
            even = items.index(r["item_id"]) % 2 == 0
            if game == "ct":
                take = (r["partner"] == "ToM0") == ((r["seat"] == "P0") == even)
            elif game == "rhs":
                take = (r["partner"] == "ToM2") == ((r["seat"] == "hider") == even)
            else:
                take = r["stage"] == "1"
            if take:
                out.append(r)
    check(Counter(x["benchmark"] for x in out) == {"ct":12, "rhs":6, "hanabi":4}, "Wrong panel")
    return out


def schedule(arm, batch):
    method = ARMS[arm]
    opt = SimpleNamespace(split="screen", model=MODEL, effort="low", arms=(method,))
    tasks = []
    for game in BATCHES[batch]:
        pool = {(t.item_id, t.evaluated_seat, t.other_roles, t.env_seed): t
                for t in p.BENCHMARKS[game].plan(opt)}
        for r in panel():
            if r["benchmark"] != game:
                continue
            t = pool[r["item_id"], r["seat"], r["partner"], int(r["env_seed"])]
            policy = replace(t.budget_policy, **LIMITS)
            check(t.protocol_version == r["protocol_version"] and t.arm == method and t.split == "screen"
                  and policy.max_tokens_per_call == 32768 and policy.max_total_tokens_per_turn is None,
                  "Changed game, arm or request cap")
            tasks.append(replace(t, budget_policy=policy))
    check(0 < len(tasks) == len({t.pair_key for t in tasks}) <= 12, "Invalid batch")
    return tasks


def manifest(tasks, arm, batch, attempt):
    groups = {game:[t for t in tasks if t.benchmark == game] for game in BATCHES[batch]}
    env = {g:p.BENCHMARKS[g].build_manifest(ts) for g,ts in groups.items()}
    base = next(iter(env.values()))
    revision = None if arm == "A" else 16
    cap, drop = CAPS[batch]
    pinned = {k:v for m in env.values() for k,v in m["hashes"].items()}
    files = [HERE/"run.py", HERE/"PLAN.md", original.LIST, Path(original.__file__), Path(p.__file__),
             ROOT/"src/socialrsi/env.py", ROOT/"src/socialrsi/experiments/social_review.py"]
    workspaces = {}
    if revision:
        check(base["docker_image_id"] and all(e["docker_image_id"]==base["docker_image_id"] for e in env.values()),
              "Missing pinned Docker")
        files += [*sorted(POLICY.rglob("*.py")), *sorted((ROOT/"src/socialrsi/workspace").rglob("*.py")),
                  *sorted((ROOT/"src/socialrsi/workspace/shell_lib").rglob("*.md"))]
        for g in env:
            opts = workspace_options(ARMS[arm], control_revision=revision, benchmark=g)
            workspaces[g] = ShellWorkspace(episode="manifest", seat="seat", **opts).manifest()
    pinned.update({x.relative_to(ROOT).as_posix():sha256_file(x) for x in files})
    cfg = dict(control_revision=revision, arm=arm, batch=batch, attempt=attempt, concurrency=16,
               docker_concurrency=DOCKER, max_tokens=cap, max_balance_drop=drop,
               protocol_by_game={g:v["protocol_version"] for g,v in env.items()},
               native_settings={g:v["extra"] for g,v in env.items()})
    m = dict(experiment_id="workspace/p61", benchmark="socialexec_full", protocol_version="p61_screen_v1",
             upstream={g:v["upstream"] for g,v in env.items()}, run_mode="screen_live", split="screen",
             model=MODEL, effort="low", arms=[ARMS[arm]], budget=base["budget"],
             method_notes={ARMS[arm]:dict(programming=bool(revision), domain=arm=="SD",
                          review="grounded" if revision else "native", control_revision=revision)},
             docker_image=base["docker_image"], docker_image_id=base["docker_image_id"],
             workspace_by_game=workspaces, episodes=len(tasks), paired_units=len(tasks),
             keys=[t.record_key for t in tasks], tasks=[t.manifest_entry() for t in tasks],
             hashes=pinned, extra=cfg)
    return json.loads(json.dumps(p.frozen_with_transport(m), default=str))


def play(t, m, model=None, root=None, semaphore=None):
    cfg = m["extra"]
    chat = model or original.mock(t.benchmark)
    first = {}
    def checked(name, system, messages, tools=None, **kw):
        check((name, kw["reasoning_effort"], kw["max_tokens"]) == (MODEL, "low", 32768), "Inference drift")
        check(not tools or cfg["arm"] != "A" and tools[0]["name"] == "bash"
              and (cfg["arm"]=="SD" or len(tools)==1), "Unauthorized tool")
        if not first:
            first.update(digest=p._digest([system,messages,tools or []]))
            if model:
                from socialrsi.runtime.accounting import ACTIVE_REQUEST
                if ACTIVE_REQUEST.get().decision[0]==1:
                    check(first==cfg["openings"][t.record_key], "Prompt changed")
        return chat(name,system,messages,tools=tools,**kw)
    row, trace = suite.play_social_tom_episode(
        episode=t, adapter_factory=lambda ep:p.ADAPTERS[ep.benchmark](), partner_controller_factory=lambda *_:None,
        call_model=checked, docker_image=m["docker_image_id"], semaphore=semaphore, run_dir=root,
        resume_on_budget_stop=model is not None, control_revision=cfg["control_revision"])
    return row, trace, first


def preflight(tasks, m):
    def exercise(t):
        row, trace, first = play(t, m)
        check(first and row["primary_score"] is not None and not row["parse_failed"], "Mock failed")
        for turn in trace["turns"]:
            a=turn["audit"]
            check(not turn["used_fallback"] and not a.get("program_submitted"),"Unauthorized action")
            if t.arm=="text_base":
                check(not a.get("decision_review") and turn["budget"]["tool_calls"]==0,"Non-native A")
            else:
                check("deliberation" in a and a["api_reference_sha256"]==
                      m["workspace_by_game"][t.benchmark]["api_reference_sha256"],"Missing evidence protocol")
        if t.arm!="text_base":
            result=trace["turns"][0]["audit"]["bash_audit"][0]
            check(result["result_delivered"] and result["exit_code"]==0,"Bash preflight failed")
        return t,first
    with ThreadPoolExecutor(max_workers=DOCKER) as pool:
        m["extra"]["openings"] = {t.record_key:first for t,first in pool.map(exercise,tasks)}


def submit(root,tasks,m):
    creds, profiles = suite.load_gateway_credentials_checked(tasks)
    profile, = profiles
    billing = p.load_billing(ROOT, creds, evaluated_credentials=tuple(profiles))

    def worker(t,scheduler):
        with p.ToolChat(profile) as chat:
            row, _, _ = play(t,m,model=chat,root=root,semaphore=scheduler.docker_semaphore)
        print("finished",t.item_id,t.evaluated_seat,t.other_roles,t.arm_alias,row["effective_decisions"],
              row["termination_reason"],row["model_calls"],flush=True)
        return suite._with_request_cost(row)

    cfg=m["extra"]
    return p.execute_batch(tasks=tasks,run_dir=root,frozen=m,prepare=lambda _:None,worker=worker,
                           prices=p.load_prices(ROOT),billing_provider=billing,secrets=(profile.api_key,),
                           initial_concurrency=cfg["concurrency"],max_concurrency=cfg["concurrency"],
                           docker_concurrency=DOCKER,show_progress=False,
                           scheduler_factory=partial(AdaptivePoolScheduler,max_task_retries=0),
                           max_tokens=cfg["max_tokens"],max_balance_drop=cfg["max_balance_drop"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm",required=True,choices=ARMS)
    parser.add_argument("--batch",required=True,choices=BATCHES)
    parser.add_argument("--attempt",type=int,choices=range(1,11),default=1)
    parser.add_argument("--live",action="store_true")
    args=parser.parse_args()
    check(args.arm!="A" or args.attempt==1 and args.batch in ("interactive","ct"), "Use the same native baseline")
    os.environ["SOCIALEXEC_STREAM"]="0"
    root=STUDY/f"{args.arm}{args.attempt}"/args.batch
    tasks=schedule(args.arm,args.batch)
    m=manifest(tasks,args.arm,args.batch,args.attempt)
    preview=root/"preview_manifest.json"
    if not args.live:
        check(not (root/"frozen_manifest.json").exists(),"Existing live run")
        preflight(tasks,m)
        p.save_snapshot(preview,m)
        print("Verified",len(tasks),"complete mock games, no model requests.",flush=True)
        return 0
    frozen=read(preview)
    m["extra"]["openings"]=frozen["extra"]["openings"]
    check(m==frozen,"Changed since preflight")
    status=submit(root,tasks,m)
    print(status["state"],status["stop_reason"],status["usage"]["requests"],flush=True)
    return int(status["state"]!="completed")


if __name__=="__main__":
    raise SystemExit(main())
