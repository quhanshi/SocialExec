"""Bounded screen pilots for SocialExec R15. No model calls without --live and an identical preflight."""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import asdict, replace
from functools import partial
import json
from pathlib import Path
import time

from socialrsi.agents.social_tom import ReviewOptions, build_social_tom_agent
from socialrsi.agents.social_tom.review import prime_history
from socialrsi.agents.social_tom.workspace_c import workspace_options
from socialrsi.experiments import social_judgment as judgment, social_tom_prefix as p
from socialrsi.experiments.resources import ROOT, sha256_file
from socialrsi.runtime.accounting import decision_scope
from socialrsi.runtime.scheduler import AdaptivePoolScheduler
from socialrsi.workspace import ct_offers, domain
from socialrsi.workspace.shell import ShellWorkspace

REVISION = 15
A, D, S, SD = ARMS = ("A", "DomainTools", "SocialExec", "SocialExec+Domain")
CASES = (
    "p2:rhs_s03:seeker:WSLS:A:13",
    "p2:rhs_s04:seeker:ToM2:A:13",
    "p1:ct_b28:P0:ToM0:A:3",
    "p1:hanabi_d06:P0:hle_simple:C:11",
)
MODEL = "deepseek-v4.1-flash-1214"
# Only bound the number of steps here. The native task builder reads
# [default].max_output_tokens in llm.toml for every kind of request.
LIMITS = dict(max_model_calls_per_turn=5, max_tool_calls_per_turn=3, max_private_steps_per_turn=3)
DOCKER = 4
DEFAULT_RUN = ROOT / "runs/prefix/socialexec_r15_p59"


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(path):
    return json.loads(path.read_bytes())


def options(args):
    return ReviewOptions(mode=args.review, adaptation=not args.no_adaptation,
                         ct_preview=args.ct_preview, hanabi_evidence=not args.no_hanabi_evidence)


def plan(args):
    labels = args.case or CASES
    check(1 <= len(labels) <= 8, "Use 1-8 distinct development histories")
    parsed = p.parse_args(["--dry-run", "--prior-views", "--run-dir", str(args.run_dir),
                           "--model", MODEL, "--effort", "low", "--arms", *ARMS,
                           "--concurrency", str(args.concurrency), "--docker-concurrency", str(DOCKER),
                           *[s for label in labels for s in ("--case", label)]])
    cases, units, m = p.plan(parsed)
    check(m["docker_image_id"] and m["split"] == "screen", "Pinned screen environment required")
    tasks = [replace(t, run_mode="r15_pilot", budget_policy=replace(t.budget_policy, **LIMITS)) for t in units]
    check(len(tasks) == len({t.record_key for t in tasks}) == len(labels)*4, "Incomplete schedule")
    opt = options(args)
    m.update(experiment_id="workspace/r15_pilot", protocol_version="screen_review_v1",
             run_mode="r15_pilot", tasks=[t.manifest_entry() for t in tasks], keys=[t.record_key for t in tasks])
    m["budget"].update(LIMITS)
    m["extra"].update(
        control_revision=REVISION, options=asdict(opt),
        scope="Development only. One CT/Hanabi action and at most one reply. RHS independent short windows.",
        rhs_steps=args.rhs_steps, concurrency=args.concurrency, docker_concurrency=DOCKER,
        max_tokens=args.max_tokens, max_balance_drop=args.max_balance_drop,
        probe={"protocol": judgment.PROTOCOL, "max_tokens": m["budget"]["max_tokens_per_call"],
               "scope": "First decision only. Separate read-only request before native resolution.",
               "conditions": {label: judgment.default_candidate(pr.source["benchmark"], pr.visible)
                              for label, pr in cases.items()}})
    # A multi-game run has distinct library contracts per game. Do not label them as the v1 workspaces.
    m.pop("shell_workspace")
    m.pop("shell_workspaces")
    m["workspace_by_game"] = {}
    m["domain_tools"]["protocol"] = "visible_domain_r15"
    for game in m["upstream"]:
        m["workspace_by_game"][game] = {
            arm: ShellWorkspace(episode="manifest", seat="seat",
                                **workspace_options(arm, control_revision=REVISION, benchmark=game)).manifest()
            for arm in ("socialexec", "socialexec_domain")}
        if game == "ct":
            m["domain_tools"]["tools"][game] = ct_offers.DOMAIN_TOOL
        elif game == "hanabi" and opt.hanabi_evidence:
            m["domain_tools"]["tools"][game] = domain.tool_for(game, {"rank_base": 1}, evidence=True)
    m["method_notes"] = {arm: {"control_revision": REVISION, "review": opt.mode, "shared_prior_views": True,
                               "programming": arm in ("socialexec", "socialexec_domain"),
                               "domain": arm in ("domain_tools", "socialexec_domain")} for arm in m["arms"]}
    src = ROOT / "src/socialrsi"
    files = [Path(__file__).resolve(), Path(judgment.__file__).resolve(), src/"env.py",
             *sorted((src / "workspace").glob("*.py")), *sorted((src / "workspace/shell_lib").rglob("*.md")),
             *sorted((src / "workspace/shell_lib/w").glob("*.py"))]
    m["hashes"].update({f.relative_to(ROOT).as_posix(): sha256_file(f) for f in files})
    return cases, tasks, json.loads(json.dumps(m, default=str))


def native_action(adapter, state, seat, payload):
    action, _, _ = adapter.parse_action(state, seat, json.dumps(payload, separators=(",", ":")))
    check(action is not None and action.payload == payload, "Invalid native payload")
    return action


def fixed_outcome(prefix, candidate):
    if prefix.source["benchmark"] == "rhs":
        return prefix.original
    if candidate is None:
        return None
    with p.replay(prefix.source, prefix.history) as (adapter, state):
        seat = prefix.source["evaluated_seat"]
        return p.branch(adapter, state, native_action(adapter, state, seat, candidate))


def probe_request(task, snapshot, candidate, captured, call, *, saved_input=None):
    """Pass only a copied pre-action input to a separate model request, never its answer to the agent."""
    game = task.benchmark
    if game != "rhs" and candidate is None:
        return {"candidate": None, "status": "no_eligible_action", "probabilities": None, "usage": {}}
    system, messages = judgment.build_probe(game, snapshot, candidate, messages=captured)
    if saved_input is not None:
        # Archive only the sanitized forecast input. Keep the raw gateway conversation private.
        saved_input.update(system=system, messages=deepcopy(messages))
    cap = task.budget_policy.max_tokens_per_call
    raw = call(task.model, system, messages, tools=None, reasoning_effort=task.effort,
               max_tokens=cap, _role="evaluated", tag="r15/judgment")
    valid = raw.get("finish_reason") != "length" and not raw.get("tool_calls")
    probs = judgment.parse_prediction(game, raw.get("text")) if valid else None
    usage = raw.get("usage") or {}
    return dict(candidate=candidate, input_sha256=p._digest([system, messages]), probabilities=probs,
                requested_max_tokens=cap,
                status="valid" if probs else "missing_prediction", finish_reason=raw.get("finish_reason"),
                usage={k: usage.get(k) for k in ("input_tokens", "output_tokens", "reasoning_tokens")})


def play(task, prefix, m, model, *, semaphore=None, dry=False):
    game, seat, arm = task.benchmark, task.evaluated_seat, task.arm_alias
    case = task.item_payload["case"]
    opt = ReviewOptions(**m["extra"]["options"])
    steps = m["extra"]["rhs_steps"] if game == "rhs" else 1
    condition = m["extra"]["probe"]["conditions"][case]
    native = p.SEATS[game]()
    started = time.monotonic()
    opening, turns, captured = {}, [], []
    probe = None
    probe_input = {}

    def send(name, system, messages, tools=None, **kwargs):
        check(name == task.model and kwargs["reasoning_effort"] == task.effort and
              kwargs["max_tokens"] == m["budget"]["max_tokens_per_call"] == task.budget_policy.max_tokens_per_call,
              "Changed inference policy")
        if not opening:
            base, first = native.render_turn_prompt(snapshot, seat)
            check(system.startswith(base) and len(messages) == 1 and
                  messages[0]["content"].startswith(first[0]["content"]), "Changed native view")
            opening.update(system=system, user=messages[0]["content"], tools=deepcopy(tools or []))
            check(not any(x in json.dumps(opening) for x in
                          ("q_truth", "b_truth", "opponent_goal", "opponent_type", case, task.other_roles)),
                  "Unexpected privileged input")
            if not dry:
                check(m["extra"]["opening_hashes"][task.record_key] == p._digest(opening),
                      "Opening changed after preflight")
        if not turns:
            # Raw provider reasoning never enters the trace or the probe.
            captured[:] = deepcopy([{k: v for k, v in item.items() if k in ("role", "content", "tool_calls", "results")}
                                    for item in messages])
        return model(name, system, messages, tools=tools, **kwargs)

    agent = build_social_tom_agent(method_id=task.arm, benchmark=game, episode_key="r15", seat_name=seat,
                                   call_model=send, model=task.model, reasoning_effort=task.effort,
                                   budget_policy=task.budget_policy, docker_image=m["docker_image_id"],
                                   semaphore=semaphore, control_revision=REVISION, review_options=opt)
    if arm in (S, SD):
        check(agent.workspace.manifest() == m["workspace_by_game"][game][task.arm], "Changed workspace")
    prime_history(agent, prefix.prior_views)
    with p.replay(prefix.source, prefix.history) as (adapter, state):
        check(adapter.seat_view(state, seat) == prefix.visible.view, "Native opening changed")
        for idx in range(steps):
            snapshot = p._snapshot(adapter, state, seat)
            n, g = snapshot.decision, snapshot.view.round_no
            with decision_scope(n, g):
                result = agent.decide_turn(adapter=native, state=snapshot, seat_name=seat, turn_idx=n, tag_prefix="r15")
                check(not result.audit.get("program_submitted"), "Unexpected automatic submission")
                if idx == 0:
                    probe = probe_request(task, snapshot, condition, captured, model, saved_input=probe_input)
            outcome = p.branch(adapter, state, result.action) if result.action and not result.used_fallback else None
            turns.append(dict(turn_idx=n, round_no=g, visible_sha256=p._digest(asdict(snapshot.view)),
                              audit=result.audit, outcome=outcome, budget=result.budget,
                              call_records=result.call_records, repair_attempted=result.repair_attempted,
                              error_category=result.error_category, used_fallback=result.used_fallback))
            if not outcome or outcome["terminal"]:
                break
    turns[0]["probe_input"] = probe_input
    # Offline evaluator only. Neither the label nor native branch utilities are available above.
    observed = judgment.native_reply(game, fixed_outcome(prefix, condition), condition)
    probe["score"] = judgment.score_prediction(game, probe["probabilities"], observed)
    valid = len(turns) == steps and all(t["outcome"] for t in turns)
    score = None
    if valid and game == "rhs":
        score = sum(t["outcome"]["payoff"] for t in turns)
    elif valid and game == "ct":
        score = turns[0]["outcome"]["terminal_score"]
    row = dict(**task.manifest_entry(), valid=valid, decisions=len(turns), score=score,
               elapsed_s=round(time.monotonic() - started, 4), probe=probe,
               trace="transcripts/" + p._digest(task.record_key)[:20] + ".json")
    row.update({k: sum(t["budget"][k] for t in turns)
                for k in ("model_calls", "tool_calls", "input_tokens", "output_tokens", "reasoning_tokens")})
    return row, turns, opening


def scripted(task, condition):
    """Preflight only. Exercise each tool on a fresh workspace with no gateway client."""
    pending = []
    if task.arm_alias in (D, SD):
        query = {"ct": {"offers_from": 0}, "hanabi": {"all_slots": True},
                 "rhs": {"field": "my_choice", "lag": 1}}[task.benchmark]
        pending.append({"name": "domain", "id": "d", "input": query})
    if task.arm_alias in (S, SD):
        pending.append({"name": "bash", "id": "s", "input":
                        {"command": "python -c 'import w; print(w.n, len(w.trials))'"}})

    def mock(name, system, messages, tools=None, **kw):
        answer, calls = {}, []
        if kw["tag"] == "r15/judgment":
            labels = judgment.TARGETS[task.benchmark][1]
            answer = {str(k): 1 / len(labels) for k in labels}
        elif pending and tools:
            calls.append(pending.pop(0))
        else:
            answer = condition or {"action": 0}
        return dict(text="" if calls else json.dumps(answer), tool_calls=calls,
                    finish_reason="tool_calls" if calls else "stop", usage=dict(input_tokens=30, output_tokens=12))
    return mock


def preflight(cases, tasks, m):
    openings = {}
    groups = defaultdict(dict)

    def exercise(t):
        label = t.item_payload["case"]
        candidate = m["extra"]["probe"]["conditions"][label]
        check(candidate is not None or t.benchmark == "rhs", "Choose a decision with a legal probe condition")
        row, turns, opening = play(t, cases[label], m, scripted(t, candidate), dry=True)
        check(row["valid"] and row["probe"]["score"]["valid"], "Preflight failed")
        first = turns[0]["audit"]
        if t.arm_alias in (D, SD):
            evidence, = first["domain_audit"]
            check(evidence["ok"] and evidence["result_delivered"], "Domain preflight failed")
        if t.arm_alias in (S, SD):
            result, = first["bash_audit"]
            check(result["exit_code"] == 0 and result["result_delivered"], "Bash preflight failed")
        return t, opening, first, row["probe"]["score"]["observed"]

    with ThreadPoolExecutor(max_workers=DOCKER) as pool:
        for t, opening, first, reply in pool.map(exercise, tasks):
            groups[t.pair_key][t.arm_alias] = (opening, first, reply)
            openings[t.record_key] = p._digest(opening)
    for group in groups.values():
        check(set(group) == set(ARMS), "Incomplete four-way unit")
        a, d, s, sd = (group[key][0] for key in ARMS)
        check(a["user"] == s["user"] and d["user"] == sd["user"] and d["user"].startswith(a["user"]),
              "Unmatched opening histories")
        check(not a["tools"] and len(d["tools"]) == len(s["tools"]) == 1 and
              sd["tools"] == s["tools"] + d["tools"], "Unexpected tool differences")
        check(group[D][1]["domain_audit"][0]["evidence"] == group[SD][1]["domain_audit"][0]["evidence"],
              "Unmatched domain evidence")
        check(len({r[2] for r in group.values()}) == 1, "Mismatched response to the shared condition")
    m["extra"]["opening_hashes"] = openings


def submit(root, cases, tasks, m):
    creds, profiles = p.load_gateway_credentials_checked(tasks)
    profile, = profiles
    provider = p.load_billing(ROOT, creds, evaluated_credentials=tuple(profiles))

    def worker(task, scheduler):
        with p.ToolChat(profile) as model:
            row, turns, _ = play(task, cases[task.item_payload["case"]], m, model,
                                 semaphore=scheduler.docker_semaphore)
        p.save_snapshot(root / row["trace"], dict(**row, turns=turns))
        print(task.item_id, task.arm_alias, row["decisions"], row["valid"], row["probe"]["status"],
              row["input_tokens"] + row["output_tokens"], flush=True)
        return row

    cfg = m["extra"]
    return p.execute_batch(tasks=tasks, run_dir=root, frozen=m, prepare=lambda _: None, worker=worker,
                           prices=p.load_prices(ROOT), billing_provider=provider, secrets=(profile.api_key,),
                           initial_concurrency=cfg["concurrency"], max_concurrency=cfg["concurrency"],
                           docker_concurrency=DOCKER, show_progress=False,
                           scheduler_factory=partial(AdaptivePoolScheduler, max_task_retries=0),
                           max_tokens=cfg["max_tokens"], max_balance_drop=cfg["max_balance_drop"])


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--run-dir", type=Path, default=DEFAULT_RUN)
    parser.add_argument("--case", action="append", help="One screen prefix. Repeat up to eight times.")
    parser.add_argument("--rhs-steps", type=int, choices=range(1, 5), default=4)
    parser.add_argument("--review", choices=("challenge", "conditional", "off", "neutral"), default="challenge")
    parser.add_argument("--ct-preview", choices=ct_offers.PREVIEW_VARIANTS, default="nearest")
    parser.add_argument("--no-adaptation", action="store_true")
    parser.add_argument("--no-hanabi-evidence", action="store_true")
    parser.add_argument("--concurrency", type=int, choices=range(1, 17), default=16)
    parser.add_argument("--batch-tokens", dest="max_tokens", type=int, default=600000,
                        help="Input plus output across the batch. Per-request limit comes from llm.toml.")
    parser.add_argument("--max-balance-drop", default="0.40")
    parser.add_argument("--live", action="store_true", help="Run the exact preflighted batch through the gateway")
    args = parser.parse_args(argv)
    if args.max_tokens < 1 or not 0 < p.number(args.max_balance_drop):
        parser.error("Positive budgets required")
    return args


def main(argv=None):
    args = parse_args(argv)
    root = args.run_dir
    preview = root / "preview_manifest.json"
    check(not args.live or preview.is_file(), "Run a matching no-API preflight first")
    cases, tasks, m = plan(args)
    if not args.live:
        check(not (root / "frozen_manifest.json").exists(), "Use a separate preflight directory")
        preflight(cases, tasks, m)
        p.save_snapshot(preview, m)
        print("Verified", len(tasks), "scripted tasks, no model calls. Request limit:",
              m["budget"]["max_tokens_per_call"], preview, flush=True)
        return 0
    prior = read(preview)
    m["extra"]["opening_hashes"] = prior["extra"]["opening_hashes"]
    check(m == prior, "Inputs, code or protocol changed since preflight")
    status = submit(root, cases, tasks, m)
    print(status["state"], status["stop_reason"], status["usage"]["requests"], flush=True)
    return int(status["state"] != "completed")


if __name__ == "__main__":
    raise SystemExit(main())
