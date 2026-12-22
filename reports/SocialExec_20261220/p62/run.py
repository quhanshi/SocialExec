"""P62. Prespecified small paired replications of the frozen P61 R17 and native A."""
import argparse
from collections import Counter
from dataclasses import replace
from functools import partial
import os
from pathlib import Path
from types import SimpleNamespace

from reports.SocialExec_20261220.p61 import run as prev
from reports.SocialExec_20261220.p61.run import DOCKER, LIMITS, MODEL, ROOT, check, p, read, sha256_file, suite
from socialrsi.runtime.scheduler import AdaptivePoolScheduler

HERE = Path(__file__).resolve().parent
STUDY = ROOT / "runs/socialexec_p62"
ARMS = {"A": "text_base", "SD": "socialexec_domain"}
BY_METHOD = {v:k for k,v in ARMS.items()}
BATCHES = {"ct_repeat_a":6, "ct_repeat_b":6, "ct_focus_1":3, "ct_focus_2":3, "ct_dev_a":4,
           "ct_dev_b":4, "rhs_repeat":6, "rhs_cross":6, "rhs_new":6, "hanabi_dev":4}
FOCUS = {("ct_b32", "P0"), ("ct_b45","P0"), ("ct_b16","P1")}
POLICY_DIGEST = "b96f9d4debc16b7cd6f03bbeaf437b47d72219c19b87613322188045a22f83d9"
SOURCE_INPUTS = prev.HERE / "SD2/inputs.csv"


def reference(game, arm):
    name = "A1" if arm == "A" else "SD2"
    group = "ct" if game == "ct" else "interactive"
    file = prev.STUDY / name / group / "frozen_manifest.json"
    import csv
    with SOURCE_INPUTS.open(encoding="utf-8-sig", newline="") as src:
        line, = (r for r in csv.DictReader(src) if r["arm"] == name and r["batch"] == group)
    check(sha256_file(file) == line["manifest_sha256"], "P61 manifest changed")
    return read(file)


def schedule(batch):
    size = BATCHES[batch]
    game = batch.split("_")[0]
    split = "offline_dev" if "_dev" in batch else "screen"
    rep = int(batch == "rhs_new")
    opts = SimpleNamespace(split=split, model=MODEL, effort="low", arms=tuple(ARMS.values()), repeats=[rep])
    if game == "hanabi":
        opts.partner_pool = "screen"
    pool = p.BENCHMARKS[game].plan(opts)
    old = {(r["item_id"],r["seat"],r["partner"]) for r in prev.panel() if r["benchmark"] == game}
    ids = sorted({t.item_id for t in pool})
    if game == "ct" and split == "offline_dev":
        check(ids == ["ct_b02","ct_b20","ct_b42","ct_b48"], "Development boards changed")
    if game == "hanabi":
        check(ids == ["hanabi_d01","hanabi_d02","hanabi_d03","hanabi_d04"], "Development decks changed")
    if rep:
        reserved = {s.env_seed for s in p.BENCHMARKS["rhs"].load_rhs_seeds()}
        check(not reserved.intersection(t.env_seed for t in pool), "Repeat overlaps a registered seed")

    def take(t):
        item, seat, other = t.item_id, t.evaluated_seat, t.other_roles
        familiar = (item,seat,other) in old
        i = ids.index(item)
        if batch.startswith("ct_repeat"):
            return familiar and (i < 3) == batch.endswith("_a")
        if batch.startswith("ct_focus"):
            return familiar and (item,seat) in FOCUS
        if batch.startswith("ct_dev"):
            return (i < 2) == batch.endswith("_a") and (other == "ToM0") == ((seat == "P0") == (i%2 == 0))
        if batch == "rhs_repeat":
            return familiar
        if batch == "rhs_cross":
            return not familiar
        if batch == "rhs_new":
            return other == "ToM2"
        return (seat,other) == [("P0","iggi"), ("P1","piers"), ("P0","internal"), ("P1","outer")][i]

    chosen = [replace(t,budget_policy=replace(t.budget_policy, **LIMITS)) for t in pool if take(t)]
    keys = list(dict.fromkeys(t.pair_key for t in chosen))
    check(len(chosen) == len({t.record_key for t in chosen}) == 2*len(keys) == 2*size <= 12,
          "Unpaired schedule")
    ordered = []
    for i,k in enumerate(keys):
        pair = [t for t in chosen if t.pair_key == k]
        check({t.arm for t in pair} == set(ARMS.values()) and len({t.opening_sha256 for t in pair}) == 1,
              "Different opening or arm")
        ordered.extend(sorted(pair,key=lambda t:t.arm, reverse=i%2==0))
    return ordered


def policy_digest(m):
    import hashlib
    import json
    files = {k:v for k,v in m["hashes"].items() if k.startswith("src/socialrsi/agents/social_tom/")}
    return hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest()


def manifest(tasks, batch):
    game = tasks[0].benchmark
    m = prev.manifest(tasks, "SD", game, 2)
    source = reference(game,"SD")
    check(policy_digest(m) == POLICY_DIGEST == policy_digest(source), "Not the frozen R17 code")
    check(all(m[k] == source[k] for k in ("model","effort","budget","docker_image_id","transport_streaming")),
          "Different model, sampling budget or image")
    check(all(source["hashes"].get(k) == v for k,v in m["hashes"].items()), "P61 dependency drift")
    check(m["workspace_by_game"][game] == source["workspace_by_game"][game], "Workspace changed")
    m.update(experiment_id="workspace/p62", protocol_version="p62_replicate_v1", split=tasks[0].split,
             arms=list(ARMS.values()), paired_units=len(tasks)//2)
    m["method_notes"] = {method:reference(game, a)["method_notes"][method] for a,method in ARMS.items()}
    m["extra"].update(arm="paired", batch=batch, control_revision={"A":None,"SD":17}, attempt=1)
    for file in (HERE/"PLAN.md", HERE/"run.py", SOURCE_INPUTS):
        m["hashes"][file.relative_to(ROOT).as_posix()] = sha256_file(file)
    return m


def for_arm(m, arm):
    return {**m,"extra":{**m["extra"], "arm":arm, "control_revision":m["extra"]["control_revision"][arm]}}


def preflight(tasks, m):
    openings = {}
    for arm, method in ARMS.items():
        options = for_arm(m,arm)
        selected = [t for t in tasks if t.arm == method]
        prev.preflight(selected,options)
        generated = options["extra"]["openings"]
        old = reference(tasks[0].benchmark,arm)["extra"]["openings"]
        for key, value in generated.items():
            if key in old:
                check(old[key] == value, "Repeated prompt no longer matches P61")
        openings.update(generated)
    check(openings.keys() == set(m["keys"]), "Missing preflight opening")
    m["extra"]["openings"] = openings


def submit(folder,tasks,m):
    creds, profiles = suite.load_gateway_credentials_checked(tasks)
    profile, = profiles
    billing = p.load_billing(ROOT,creds,evaluated_credentials=tuple(profiles))

    def worker(t, scheduler):
        options = for_arm(m, BY_METHOD[t.arm])
        with p.ToolChat(profile) as chat:
            row, _, _ = prev.play(t,options,model=chat,root=folder,semaphore=scheduler.docker_semaphore)
        print("finished",folder.name,t.item_id,t.evaluated_seat,t.other_roles,t.arm_alias,
              row["effective_decisions"],row["termination_reason"],row["model_calls"],flush=True)
        return suite._with_request_cost(row)

    cfg = m["extra"]
    return p.execute_batch(tasks=tasks,run_dir=folder,frozen=m,prepare=lambda _:None,worker=worker,
                           prices=p.load_prices(ROOT),billing_provider=billing,secrets=(profile.api_key,),
                           initial_concurrency=cfg["concurrency"],max_concurrency=cfg["concurrency"],
                           docker_concurrency=DOCKER,show_progress=False,
                           scheduler_factory=partial(AdaptivePoolScheduler,max_task_retries=0),
                           max_tokens=cfg["max_tokens"],max_balance_drop=cfg["max_balance_drop"])


def run(batch,live):
    folder = STUDY / batch
    tasks = schedule(batch)
    m = manifest(tasks,batch)
    preview = folder / "preview_manifest.json"
    if not live:
        check(not (folder / "frozen_manifest.json").exists(), "Preserve existing preflight")
        preflight(tasks,m)
        p.save_snapshot(preview,m)
        print("checked",batch,len(tasks),"mock games, no model calls",flush=True)
        return True
    frozen = read(preview)
    m["extra"]["openings"] = frozen["extra"]["openings"]
    check(m == frozen, "Changed since preflight")
    if (folder/"progress.json").is_file() and read(folder/"progress.json")["state"] == "completed":
        check(len(p.load_completed_keys(folder/"episodes.jsonl")) == len(tasks), "Incomplete previous batch")
        print("already complete",batch,flush=True)
        return True
    status = submit(folder,tasks,m)
    print(batch,status["state"],status["stop_reason"],status["usage"]["requests"],flush=True)
    return status["state"] == "completed"


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("batches",nargs="+",choices=tuple(BATCHES))
    cli.add_argument("--live",action="store_true")
    args = cli.parse_args()
    check(len(set(args.batches)) == len(args.batches), "Duplicate batch")
    os.environ["SOCIALEXEC_STREAM"] = "0"
    for batch in args.batches:
        if not run(batch,args.live):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
