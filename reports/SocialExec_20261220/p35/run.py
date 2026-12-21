"""P35: preview two V4 continuations at one archived P34 seed. Only --live calls the gateway."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, replace
import json
from pathlib import Path
import re
from time import monotonic

from reports.SocialExec_20261220.p34 import run as p34
from socialrsi.experiments import social_tom_prefix as p
from socialrsi.experiments.resources import ROOT, sha256_file
from socialrsi.runtime.accounting import ACTIVE_REQUEST, decision_scope
from socialrsi.workspace.unified import check_ready

HERE = Path(__file__).resolve().parent
MODEL, EFFORT, STEPS = p34.MODEL, p34.EFFORT, p34.STEPS
check, read = p34.check, p34.read
ARM, ALIAS = "socialexec_v4", "SocialExecV4"
SEEDS = ("s03", "s04", "s05")
LIMITS = dict(max_tokens=80_000, max_balance_drop="0.12")
MAX_REQUESTS = 40
PROBE = """python -m w <<'PY'
import w
w.test({'a': lambda my,opp: 0, 'b': lambda my,opp: 1}, use='a')
PY"""


def run_dir(batch):
    check(re.fullmatch(r"r[1-9][0-9]?", batch), "batch must be r1..r99")
    return ROOT / "runs/prefix" / f"socialexec_v4_p35_{batch}"


def labels(seed):
    check(seed in SEEDS, "outside P34 development set")
    return [k for k in p34.LABELS if k.split(":")[1] == "rhs_" + seed]


def controls(cases):
    """Use archived Text/V3 scores only for comparison. No traces enter V4 prompts."""
    db = read(p34.RUN / "frozen_manifest.json")
    audit = read(p34.HERE / "verified.json")
    check(sha256_file(p34.RUN / "frozen_manifest.json") == audit["manifest_sha256"], "P34 manifest")
    digests = {v["key"]: v["trace_sha256"] for v in audit["runs"]}
    refs = {}
    for r in p.read_jsonl(p34.RUN / "episodes.jsonl"):
        if r["case"] not in cases:
            continue
        key, arm = r["record_key"], r["arm_alias"]
        trace = p34.RUN / r["trace"]
        check(arm in p34.ARMS and arm not in refs.get(r["case"], {}), "unexpected P34 control")
        check(sha256_file(trace) == digests[key], "P34 trace")
        saved = read(trace)
        check(all(saved[k] == v for k, v in r.items()) and saved["decisions"] == STEPS, "P34 row")
        check(p._digest(saved["turns"][0]["first"]) == db["extra"]["opening_hashes"][key], "P34 prompt")
        refs.setdefault(r["case"], {})[arm] = dict(record_key=key, trace_sha256=digests[key])
    check(len(cases) == 2 and all(set(refs.get(k, {})) == set(p34.ARMS) for k in cases), "pairs")
    return db, refs


def plan(batch, seed, *, arm=ARM, alias=ALIAS, folder=None):
    cases = labels(seed)
    old, refs = controls(cases)
    args = p.parse_args(["--dry-run", "--prior-views", "--run-dir", str(folder or run_dir(batch)), "--arms", alias,
                         "--model", MODEL, "--effort", EFFORT, "--concurrency", "1", "--docker-concurrency", "1",
                         *[arg for k in cases for arg in ("--case", k)]])
    prefixes, units, manifest = p.plan(args)
    caps = {k: old["budget"][k] for k in ("max_private_steps_per_turn", "max_tool_calls_per_turn",
                                         "max_model_calls_per_turn", "max_tokens_per_call")}
    tasks = [replace(t, run_mode="p35_empty", budget_policy=replace(t.budget_policy, **caps)) for t in units]
    manifest["budget"].update(caps)
    check(manifest["budget"] == old["budget"] and manifest["docker_image_id"] == old["docker_image_id"]
          and manifest["docker_image_id"] and not manifest.get("domain_tools"), "P34 budget/image")
    check(len(tasks) == len({t.record_key for t in tasks}) == 2 and manifest["arms"] == [arm], "task set")
    check(len(tasks) * STEPS * caps["max_model_calls_per_turn"] == MAX_REQUESTS, "request limit")
    check(all(t.arm_alias == alias and t.item_payload["case"] in cases for t in tasks), "unexpected arm")
    check(all(len(pr.prior_views) == len(pr.history) == 12 for pr in prefixes.values()), "prefix")
    manifest.update(experiment_id=f"workspace/p35_{batch}", protocol_version="screen_empty_p35",
                    benchmark="rhs", run_mode="p35_empty", tasks=[t.manifest_entry() for t in tasks],
                    keys=[t.record_key for t in tasks])
    manifest["extra"].update(batch=batch, seed=seed, steps=STEPS, archived_controls=refs,
                             scope="Two empty V4 windows against archived P34 Text and V3 controls",
                             limits=dict(**LIMITS, max_requests=MAX_REQUESTS), concurrency=1, docker_concurrency=1)
    workspace = ROOT / "src/socialrsi/workspace"
    for f in (HERE / "run.py", Path(p34.__file__), *sorted(workspace.rglob("*.py"))):
        manifest["hashes"][f.relative_to(ROOT).as_posix()] = sha256_file(f)
    manifest = json.loads(json.dumps(manifest, default=str))
    check(manifest["extra"]["cases"] == {k: old["extra"]["cases"][k] for k in cases}, "history drift")
    return prefixes, tasks, manifest


def play(task, prefix, manifest, model, *, semaphore=None, live=False):
    start = monotonic()
    seat, native = task.evaluated_seat, p.SEATS["rhs"]()
    check(prefix.payload() == task.item_payload and seat == "seeker" and manifest["arms"] == [task.arm], "pair")
    turns, initial = [], []

    def send(name, system, messages, tools=None, **opts):
        if len(initial) == len(turns):
            check(name == MODEL and opts["reasoning_effort"] == EFFORT, "model")
            check(messages[0]["role"] == "user" and system.startswith(game_system)
                  and messages[0]["content"].startswith(game_user), "seat view changed")
            check([tool["name"] for tool in tools or []] == ["bash"], "expected Bash only")
            first = dict(system=system, user=messages[0]["content"], tools=tools)
            if not turns:
                check(first["user"] == game_user and len(messages) == 1 and not any(
                    x in json.dumps(first) for x in ("WSLS", "ToM2", "q_truth", "b_truth", "Rule B",
                                                     "Rule D", "Round 13: you=", "Last resolved forecast")),
                    "opening contamination")
                if live:
                    check(p._digest(first) == manifest["extra"]["opening_hashes"][task.record_key], "opening drift")
            initial.append(deepcopy(first))
        return model(name, system, messages, tools=tools, **opts)

    agent = p.build_social_tom_agent(method_id=task.arm, benchmark="rhs", episode_key="window", seat_name=seat,
                                    call_model=send, model=MODEL, reasoning_effort=EFFORT, budget_policy=task.budget_policy,
                                    docker_image=manifest["docker_image_id"], semaphore=semaphore)
    ws = agent.workspace
    check(ws.manifest() == manifest["shell_workspaces"][task.arm] and ws.bind_rules, "expected V4")
    for view in prefix.prior_views:
        ws.begin_turn(**deepcopy(view))
    check(not ws.files and not ws.audit, "expected empty workspace")
    with p.replay(prefix.source, prefix.history) as (adapter, state):
        check(adapter.seat_view(state, seat) == prefix.visible.view, "opening drift")
        for n in range(13, 13 + STEPS):
            visible = p._snapshot(adapter, state, seat)
            check(visible.decision == n and len(visible.history) == n - 1, "cursor")
            game_system, messages = native.render_turn_prompt(visible, seat)
            game_user = messages[0]["content"]
            with decision_scope(n, n):
                result = agent.decide_turn(adapter=native, state=visible, seat_name=seat, turn_idx=n, tag_prefix="window")
            check(len(initial) == len(turns) + 1 and not result.audit.get("domain_audit")
                  and not result.audit.get("program_submitted"), "model must submit the action")
            outcome = p.branch(adapter, state, result.action) if result.action else None
            if not turns and outcome:
                check(outcome["opponent_choice"] == prefix.original["opponent_choice"], "opening response")
            turns.append(dict(turn_idx=n, round_no=n, visible_sha256=p._digest(asdict(visible.view)),
                              first=initial[-1], submitted=result.raw_text, call_records=result.call_records,
                              budget=result.budget, audit=result.audit, repair_attempted=result.repair_attempted,
                              used_fallback=result.used_fallback, error_category=result.error_category,
                              files=p34.snapshot(ws), armed=check_ready(ws.files, ws.audit), outcome=outcome))
            if outcome is None:
                break
    failed = turns[-1]["outcome"] is None
    trace = "transcripts/" + p._digest(task.record_key)[:20] + ".json"
    score = None if failed else sum(t["outcome"]["payoff"] for t in turns)
    row = dict(**task.manifest_entry(), trace=trace, elapsed_s=round(monotonic()-start, 3),
               window_payoff=score, parse_failed=failed, decisions=len(turns))
    row.update(p.workspace_episode_metrics(turns))
    row.update({k: sum(t["budget"][k] for t in turns) for k in
                ("input_tokens", "output_tokens", "reasoning_tokens", "model_calls", "tool_calls")})
    return row, turns


def preview(root, prefixes, tasks, manifest):
    check(not (root / "frozen_manifest.json").exists(), "batch already frozen")
    archived = read(p34.HERE / "openings.json")
    openings = {}
    for task in tasks:
        first = True

        def fake(*args, **kwargs):
            nonlocal first
            calls = [dict(name="bash", id="preflight", input={"command": PROBE})] if first else []
            first = False
            return dict(text="" if calls else '{"action":0}', tool_calls=calls,
                        finish_reason="tool_calls" if calls else "stop", usage=dict(input_tokens=1, output_tokens=1))

        case = task.item_payload["case"]
        _, turns = play(task, prefixes[case], manifest, fake)
        check(len(turns) == STEPS, "preflight length")
        for i, t in enumerate(turns):
            e, = t["audit"]["bash_audit"]
            check(bool(e.get("scheduled_check")) == bool(i) and e["result_delivered"] and t["armed"]
                  and (t["audit"]["forecast"] or {}).get("primary") == "a", f"V4 preflight t{i+13}: {e}")
        opening = openings[task.record_key] = turns[0]["first"]
        for ref in manifest["extra"]["archived_controls"][case].values():
            saved = archived[ref["record_key"]]
            check(opening["user"] == saved["user"], "P34 user prompt")
    manifest["extra"]["opening_hashes"] = {k: p._digest(v) for k, v in openings.items()}
    p.save_snapshot(root / "openings.json", openings)
    p.save_snapshot(root / "preview_manifest.json", manifest)
    print("Two clean V4 windows, eight simulated choices, six automatic reuses, zero model requests.")


@contextmanager
def request_cap():
    """The single worker also checks retries and earlier attempts on resume."""
    journal = ACTIVE_REQUEST.get().journal
    original = journal.admission
    check(callable(original), "missing budget guard")

    def limited():
        return original() or ("request_limit_reached" if journal.snapshot()["requests"] >= MAX_REQUESTS else None)

    journal.admission = limited
    try:
        yield
    finally:
        journal.admission = original


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True)
    parser.add_argument("--seed", choices=SEEDS, required=True)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)
    root = run_dir(args.batch)
    if (root / "progress.json").exists() and read(root / "progress.json")["state"] == "completed":
        check(read(root / "frozen_manifest.json")["extra"]["seed"] == args.seed, "batch has a different seed")
        print("Already complete.")
        return
    prefixes, tasks, manifest = plan(args.batch, args.seed)
    if not args.live:
        return preview(root, prefixes, tasks, manifest)
    return execute(root, prefixes, tasks, manifest)


def execute(root, prefixes, tasks, manifest):
    """Run exactly the two frozen continuations after a separate offline preview."""
    openings = read(root / "openings.json")
    manifest["extra"]["opening_hashes"] = {k: p._digest(v) for k, v in openings.items()}
    check(set(openings) == set(manifest["keys"]) and manifest == read(root / "preview_manifest.json"),
          "preflight drift")
    credentials, profiles = p.load_gateway_credentials_checked(tasks)
    profile, = profiles
    billing = p.load_billing(ROOT, credentials, evaluated_credentials=tuple(profiles))

    def worker(task, scheduler):
        with request_cap(), p.ToolChat(profile) as chat:
            row, turns = play(task, prefixes[task.item_payload["case"]], manifest, chat,
                              semaphore=scheduler.docker_semaphore, live=True)
        p.save_snapshot(root / row["trace"], dict(**row, turns=turns))
        print(task.item_id, task.other_roles, task.arm_alias, row["decisions"], row["model_calls"], flush=True)
        return row

    status = p.execute_batch(tasks=tasks, run_dir=root, frozen=manifest, prepare=lambda _: None, worker=worker,
                             prices=p.load_prices(ROOT), billing_provider=billing, initial_concurrency=1,
                             max_concurrency=1, docker_concurrency=1, show_progress=False,
                             secrets=(profile.api_key,), **LIMITS)
    print({k: status[k] for k in ("state", "completed_now", "pending", "error_count", "stop_reason")})
    return int(status["state"] != "completed")


if __name__ == "__main__":
    raise SystemExit(main())
