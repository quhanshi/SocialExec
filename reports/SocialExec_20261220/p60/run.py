"""P60. Whole-game R15 on the two disjoint stages of the prespecified screen list."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from dataclasses import asdict, replace
from functools import partial
import json
import os
from pathlib import Path
import re
from types import SimpleNamespace

from socialrsi.agents.social_tom import ReviewOptions
from socialrsi.agents.social_tom.workspace_c import workspace_options
from socialrsi.experiments import social_tom_suite as suite, social_tom_prefix as p
from socialrsi.experiments.resources import ROOT, sha256_file
from socialrsi.experiments.social_review import MODEL, LIMITS, REVISION, DOCKER, check, read
from socialrsi.runtime.scheduler import AdaptivePoolScheduler
from socialrsi.workspace.shell import ShellWorkspace

HERE = Path(__file__).resolve().parent
STUDY = ROOT / "runs/socialexec_r15_p60"
LIST = HERE / "pairs.csv"
ARMS = ("text_base", "socialexec")
GAMES = ("rhs", "hanabi", "ct")
OPTIONS = ReviewOptions(mode="challenge")
GUARDS = {1: (12_000_000, "3.00"), 2: (24_000_000, "6.00")}


def schedule(stage):
    args = SimpleNamespace(split="screen", model=MODEL, effort="low", arms=ARMS)
    pool = {(t.benchmark, t.protocol_version, t.item_id, t.evaluated_seat, t.other_roles, t.env_seed, t.arm): t
            for g in GAMES for t in p.BENCHMARKS[g].plan(args)}
    by_game = defaultdict(list)
    check(sha256_file(LIST) == "56a59642b5fd3a991f5709eaa6e757e639fc3fe645336918b7aee1fef18008fe",
          "Use the original 48-pair list")
    with LIST.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if int(row["stage"]) != stage:
                continue
            g = row["benchmark"]
            check((row["split"], int(row["revision"]), row["arm_1"], row["arm_2"], row["review"]) ==
                  ("screen", REVISION, *ARMS, OPTIONS.mode), "Unexpected arms")
            pair = []
            for arm in ARMS:
                t = pool[g, row["protocol_version"], row["item_id"], row["seat"], row["partner"],
                         int(row["env_seed"]), arm]
                task = replace(t, budget_policy=replace(t.budget_policy, **LIMITS))
                check(task.budget_policy.max_tokens_per_call == 32768 and
                      task.budget_policy.max_total_tokens_per_turn is None, "Inference config differs from plan")
                pair.append(task)
            check(pair[0].pair_key == pair[1].pair_key and pair[0].opening_sha256 == pair[1].opening_sha256,
                  "Opening mismatch")
            by_game[g].append(pair[::-1] if len(by_game[g]) % 2 else pair)
    tasks = [t for i in range(max(map(len, by_game.values()))) for g in GAMES
             if i < len(by_game[g]) for t in by_game[g][i]]
    check(len({t.record_key for t in tasks}) == len(tasks) == {1: 24, 2: 72}[stage], "Missing or repeated task")
    return tasks


def manifest(stage, tasks):
    native = {g: p.BENCHMARKS[g].build_manifest([t for t in tasks if t.benchmark == g]) for g in GAMES}
    image = native["ct"]["docker_image_id"]
    check(image and all(v["docker_image_id"] == image for v in native.values()) and
          native["hanabi"]["upstream"]["hle_docker_image_id"], "Missing pinned Docker image")
    workspaces = {g: ShellWorkspace(episode="manifest", seat="seat",
                  **workspace_options("socialexec", control_revision=REVISION, benchmark=g)).manifest() for g in GAMES}
    src = ROOT / "src/socialrsi"
    files = [Path(__file__).resolve(), HERE / "PLAN.md", LIST, src / "env.py",
             Path(p.__file__), src / "experiments/social_review.py", *sorted((src / "workspace").rglob("*.py")),
             *sorted((src / "workspace/shell_lib").rglob("*.md"))]
    hashes = {path: digest for v in native.values() for path, digest in v["hashes"].items()}
    hashes.update({str(f.relative_to(ROOT).as_posix()): sha256_file(f) for f in files})
    cfg = dict(control_revision=REVISION, options=asdict(OPTIONS), stage=stage, concurrency=16,
               docker_concurrency=DOCKER, max_tokens=GUARDS[stage][0], max_balance_drop=GUARDS[stage][1],
               protocol_by_game={g: v["protocol_version"] for g, v in native.items()},
               native_settings={g: v["extra"] for g, v in native.items()})
    m = dict(experiment_id="workspace/r15_full", benchmark="socialexec_full", protocol_version="r15_full_v1",
             upstream={g: v["upstream"] for g, v in native.items()}, run_mode="screen_live", split="screen",
             model=MODEL, effort="low", arms=list(ARMS), budget=native["ct"]["budget"],
             method_notes={a: dict(programming=a == "socialexec", domain=False, review=OPTIONS.mode,
                                   shared_prior_views=True, control_revision=REVISION) for a in ARMS},
             docker_image=native["ct"]["docker_image"], docker_image_id=image, workspace_by_game=workspaces,
             episodes=len(tasks), paired_units=len(tasks)//2, keys=[t.record_key for t in tasks],
             tasks=[t.manifest_entry() for t in tasks], hashes=hashes, extra=cfg)
    return json.loads(json.dumps(p.frozen_with_transport(m), default=str))


def mock(game):
    probed = False

    def call(name, system, messages, tools=None, **kw):
        nonlocal probed
        usage = dict(input_tokens=30, output_tokens=12, reasoning_tokens=0)
        if tools and not probed:
            probed = True
            cmd = "python -c 'import w; print(w.n, len(w.trials))'"
            return dict(text="", finish_reason="tool_calls", usage=usage,
                        tool_calls=[dict(name="bash", id="s", input={"command": cmd})])
        if game == "hanabi":
            moves = json.loads(re.search(r"LEGAL MOVES[^\n]*\n([^\n]+)", messages[0]["content"])[1])
            move = next((a for a in moves if a["action_type"] == "PLAY"), moves[0])
        else:
            move = {"action": 0 if game == "rhs" else "withdraw"}
        return dict(text=json.dumps(move), finish_reason="stop", usage=usage, tool_calls=[])
    return call


def play(t, m, *, model=None, root=None, semaphore=None):
    dry = model is None
    chat = mock(t.benchmark) if dry else model
    first = {}
    policy = t.budget_policy
    def checked(name, system, messages, tools=None, **kw):
        check((name, kw["reasoning_effort"], kw["max_tokens"]) ==
              (MODEL, t.effort, policy.max_tokens_per_call), "Inference policy drift")
        check(not tools or (t.arm == "socialexec" and [spec["name"] for spec in tools] == ["bash"]),
              "Unexpected tool")
        if not first:
            first.update(digest=p._digest([system, messages, tools or []]), user=p._digest(messages[0]["content"]))
            if not dry:
                # Resumed games start with a later turn and validated replayed seat views.
                from socialrsi.runtime.accounting import ACTIVE_REQUEST
                scope = ACTIVE_REQUEST.get()
                if scope.decision[0] == 1:
                    check(first == m["extra"]["openings"][t.record_key], "First prompt drift")
        return chat(name, system, messages, tools=tools, **kw)

    row, trace = suite.play_social_tom_episode(
        episode=t, adapter_factory=lambda ep: p.ADAPTERS[ep.benchmark](),
        partner_controller_factory=lambda *_: None, call_model=checked,
        docker_image=m["docker_image_id"], semaphore=semaphore, run_dir=root, resume_on_budget_stop=not dry,
        control_revision=REVISION, review_options=OPTIONS)
    return row, trace, first


def preflight(tasks, m):
    def exercise(t):
        row, trace, first = play(t, m)
        check(first and row["primary_score"] is not None and not row["parse_failed"], "Scripted game failed")
        for turn in trace["turns"]:
            audit = turn["audit"]
            check(audit["decision_review"]["status"] == "accepted" and not audit.get("program_submitted"),
                  "Scripted review missing")
            if t.arm == "socialexec":
                check(audit["api_reference_sha256"] == m["workspace_by_game"][t.benchmark]["api_reference_sha256"],
                      "R15 workspace mismatch")
        if t.arm == "socialexec":
            result, = trace["turns"][0]["audit"]["bash_audit"]
            check(result["result_delivered"] and result["exit_code"] == 0, "Shell exercise failed")
        return t, first, row["primary_score"], len(trace["turns"])

    openings, groups = {}, {}
    with ThreadPoolExecutor(max_workers=DOCKER) as pool:
        for t, first, score, turns in pool.map(exercise, tasks):
            check(groups.setdefault(t.pair_key, (first["user"], score, turns)) == (first["user"], score, turns),
                  "Paired preflight mismatch")
            openings[t.record_key] = first
            print("verified", t.item_id, t.evaluated_seat, t.other_roles, t.arm_alias, turns, flush=True)
    m["extra"]["openings"] = openings


def submit(root, tasks, m):
    creds, profiles = suite.load_gateway_credentials_checked(tasks)
    profile, = profiles
    billing = p.load_billing(ROOT, creds, evaluated_credentials=tuple(profiles))

    def worker(t, scheduler):
        with p.ToolChat(profile) as chat:
            row, _, _ = play(t, m, model=chat, root=root, semaphore=scheduler.docker_semaphore)
        print("finished", t.item_id, t.evaluated_seat, t.other_roles, t.arm_alias, row["effective_decisions"],
              row["termination_reason"], row["model_calls"], flush=True)
        return suite._with_request_cost(row)

    cfg = m["extra"]
    return p.execute_batch(tasks=tasks, run_dir=root, frozen=m, prepare=lambda _: None, worker=worker,
                           prices=p.load_prices(ROOT), billing_provider=billing, secrets=(profile.api_key,),
                           initial_concurrency=cfg["concurrency"], max_concurrency=cfg["concurrency"],
                           docker_concurrency=DOCKER, show_progress=False,
                           scheduler_factory=partial(AdaptivePoolScheduler, max_task_retries=0),
                           max_tokens=cfg["max_tokens"], max_balance_drop=cfg["max_balance_drop"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=int, required=True, choices=(1, 2))
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    os.environ["SOCIALEXEC_STREAM"] = "0"  # Same non-streaming transport as P59.
    root = STUDY / f"stage{args.stage}"
    tasks = schedule(args.stage)
    m = manifest(args.stage, tasks)
    preview = root / "preview_manifest.json"
    if not args.live:
        check(not (root / "frozen_manifest.json").exists(), "Preserve original preflight")
        preflight(tasks, m)
        p.save_snapshot(preview, m)
        print("Whole-game preflight completed:", len(tasks), "tasks, zero model requests", flush=True)
        return 0
    frozen = read(preview)
    m["extra"]["openings"] = frozen["extra"]["openings"]
    check(m == frozen, "Changed inputs or code after preflight")
    if args.stage == 2:
        prior = STUDY / "stage1"
        check(read(prior / "progress.json")["state"] == "completed" and
              len(p.load_completed_keys(prior / "episodes.jsonl")) == 24, "Complete stage 1 first")
        first = read(prior / "frozen_manifest.json")
        check(all(m[k] == first[k] for k in ("budget", "hashes", "workspace_by_game", "upstream", "model", "effort")),
              "Protocol changed since stage 1")
    status = submit(root, tasks, m)
    print(status["state"], status["stop_reason"], status["usage"]["requests"], flush=True)
    return int(status["state"] != "completed")


if __name__ == "__main__":
    raise SystemExit(main())
