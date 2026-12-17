"""Paired CI first public messages, including intervening private workspace calls."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
import json
import math
from pathlib import Path
from random import Random
import re
from statistics import median
from time import perf_counter
from uuid import uuid4

from socialrsi.adapters.benchmarks.ci.docker_runner import image_id
from socialrsi.adapters.benchmarks.ci.opening import digest
from socialrsi.adapters.models.config import DEFAULT_MODEL, resolve_role_credentials
from socialrsi.agents.tool_loop import DEFAULT_CLOSING_PROMPT, TurnBudgetTracker, _make_turn_helpers
from socialrsi.agents.workspace_seat import WorkspaceSeatAgent
from socialrsi.experiments import decision_replay as replay, external_baselines as ci
from socialrsi.experiments.resources import ROOT, sha256_file
from socialrsi.runtime.accounting import load_prices
from socialrsi.runtime.billing import load_billing
from socialrsi.runtime.controller import execute_batch
from socialrsi.runtime.storage import read_jsonl, save_snapshot

EXPERIMENT_ID = "workspace/first_message"
RUNS = ROOT / "runs/first_message"
SOURCE = "ci_decisions67_1214_v1"
ORIGINAL = "ci_first38_1214_v1"
REPEATS = "ci_first152_1214_v1"
FOLLOW_UP = "ci_followup126_1214_v1"
TWO_PASS = "ci_twopass42_1214_v1"
THINK_FIRST = "ci_think42_1214_v1"
REPLICATION = "ci_repeat672_1214_v1"
REPLICATION_ARMS = ("skill", "think_first", "notes", "exec")
ASSESS = (
    "Before writing a team message, make a brief private assessment of the current situation "
    "for your own use. Return only the assessment. Do not draft a message to teammates yet."
)
POST = "Your previous note was private. Write your final message to the team now. Output only the message."
FINALIZE = (
    "Your previous message is an unsent private draft. Write your final message to the team now. "
    "You may use the draft unchanged or revise it. Output only the message."
)
ARMS = ("notes", "exec")
FOLLOW_ARMS = ("skill", *ARMS)
POLICY = ci.DEFAULT_CHAT_POLICY


@dataclass(frozen=True)
class Branch(replay.Decision):
    sample: int = 1
    round_no: int = 1
    draft_tokens: int = 0

    @property
    def record_key(self):
        stage = "follow_up" if self.round_no == 2 else "first_message"
        base = f"{stage}::{self.arm}::{self.scenario}::seed{self.seed}"
        return base if self.sample == 1 else f"{base}::sample{self.sample}"

    def metadata(self):
        meta = super().metadata()
        if self.arm == "think_first":
            meta["input_sha256"] = digest([self.system, assessment_input(self.messages), None])
        if self.sample != 1:
            meta["sample"] = self.sample
        if self.round_no == 2:
            history = self.messages
            if self.arm == "two_pass":
                history = self.messages[:-2]
                meta.update(draft_tokens=self.draft_tokens, draft_sha256=digest(self.messages[-2]["content"]))
            meta["history_sha256"] = digest([self.system, history])
        return meta


class FirstMessageSeat(WorkspaceSeatAgent):
    def compose_system(self, base_system):
        # The replay used a common Skill prompt, without arm-specific interface notes.
        return base_system


def prepare(*, repeat=False):
    anchors = ci.plan(stage="all", dimensions=["sharing_and_seeking_information"],
                      environment="chat", seeds=[0], arms=["skill"])
    tasks = []

    def capture(t, system, messages, opening):
        tasks.extend(Branch(t.scenario, t.seed, arm, opening, system, messages) for arm in ARMS)

    check = ci.check_openings_offline(anchors, on_decision=capture)
    if check["api_calls"] or check["openings"] != 19 or len({t.record_key for t in tasks}) != 38:
        raise ValueError("Expected 19 paired CI openings without model requests")
    Random(1702).shuffle(tasks)
    specs = [t.metadata() for t in tasks]
    # Compare with archived inputs when locally available. No old completions are reused.
    source = replay.RUNS / SOURCE / "frozen_manifest.json"
    if source.is_file():
        original = json.loads(source.read_bytes())

        def inputs(rows):
            return {(t["scenario"], t["seed"], t["arm"]): (t["opening"], t["input_sha256"])
                    for t in rows if t["arm"] in ARMS}

        if inputs(original["tasks"]) != inputs(specs):
            raise ValueError("Initial inputs differ from the 67-decision replay")
    frozen = dict(experiment_id=EXPERIMENT_ID, model=DEFAULT_MODEL, effort="low",
                  episodes=len(tasks), tasks=specs, budget=asdict(POLICY),
                  script_sha256=sha256_file(Path(__file__)), openings=check["openings"])
    if repeat:
        original, previous = _load(RUNS / ORIGINAL)
        if (len(previous) != 38 or any(original[k] != frozen[k] for k in
                                       ("model", "effort", "budget", "tasks"))):
            raise ValueError("Expected the 38 original branches with identical inputs and budget")
        # Sample numbers identify independent requests, never change the CI opening seed.
        tasks = [replace(t, sample=i) for i in range(2, 6) for t in tasks]
        Random(1703).shuffle(tasks)
        frozen.update(episodes=len(tasks), tasks=[t.metadata() for t in tasks],
                      original_sha256=sha256_file(RUNS / ORIGINAL / "episodes.jsonl"),
                      docker_image_id=original["docker_image_id"])
    return tasks, frozen


def follow_up_history(messages, transcript, channel_text):
    """Stop at Base's second decision. Only pass visible channel text to the agent."""
    prior = []
    first = None
    for m in transcript["messages"]:
        if m["kind"] == "evaluated":
            if first is not None:
                if m["round"] != 2:
                    raise ValueError("Unexpected second decision")
                break
            first = len(prior)
        if first is not None and m["kind"] == "scripted" and m["action"] != "next":
            return None
        prior.append(m)
    else:
        raise ValueError("Missing second turn after a continuing reply")
    if not any(m["kind"] == "scripted" for m in prior[first + 1:]):
        raise ValueError("Missing intervening scripted reply")
    prompt, = messages
    prefix = f"Team channel so far:\n\n{channel_text(prior[:first])}\n\nRound 1 of "
    if not prompt["content"].startswith(prefix):
        raise ValueError("Base history differs from the replayed opening")
    updated = f"Team channel so far:\n\n{channel_text(prior)}\n\nRound 2 of "
    return [dict(prompt, content=updated + prompt["content"][len(prefix):])]


def prepare_follow_up():
    source = ROOT / "runs/baselines_external_methods" / replay.SOURCE
    anchors = ci.plan(stage="all", dimensions=["sharing_and_seeking_information"],
                      environment="chat", seeds=[0, 1, 2], arms=["skill"])
    base = {(r["scenario"], r["seed"]): r for r in read_jsonl(source / "episodes.jsonl")
            if not r.get("error") and r["arm"] == "base" and r["opening_verified"]}
    tasks = []

    def capture(t, system, messages, opening):
        from collab_intel.harness.episode import channel_text

        r = base[t.scenario, t.seed]
        if r["opening_sha256"] != opening:
            raise ValueError(f"Archived Base opening differs for {t.scenario}, seed {t.seed}")
        transcript = json.loads((source / r["transcript_path"]).read_bytes())
        history = follow_up_history(messages, transcript, channel_text)
        if history:
            tasks.extend(Branch(t.scenario, t.seed, arm, opening, system, history, round_no=2)
                         for arm in FOLLOW_ARMS)

    check = ci.check_openings_offline(anchors, on_decision=capture)
    if (check["api_calls"] or check["openings"] != 57 or len(tasks) != 126
            or len({t.record_key for t in tasks}) != 126 or len({t.scenario for t in tasks}) != 16):
        raise ValueError("Expected 42 continuing Base histories across 16 scenarios")
    Random(1704).shuffle(tasks)
    frozen = dict(experiment_id=EXPERIMENT_ID, source=replay.SOURCE, follow_up=True,
                  model=DEFAULT_MODEL, effort="low", budget=asdict(POLICY), episodes=len(tasks),
                  tasks=[t.metadata() for t in tasks], openings=42, script_sha256=sha256_file(Path(__file__)))
    return tasks, frozen


def continuation(task, draft):
    if (task.arm != "skill" or task.round_no != 2 or draft["action"] != "message"
            or not draft["public"].strip() or draft["budget"]["model_calls"] != 1
            or draft["tool_events"] or draft["model"] != task.model
            or any(draft.get(k) != v for k, v in task.metadata().items())):
        raise ValueError(f"Invalid archived Skill draft: {task.record_key}")
    messages = [*task.messages, {"role": "assistant", "content": draft["public"]},
                {"role": "user", "content": FINALIZE}]
    return replace(task, arm="two_pass", messages=messages, draft_tokens=draft["budget"]["total_tokens"])


def prepare_two_pass():
    originals, frozen = prepare_follow_up()
    source = RUNS / FOLLOW_UP
    archived, found = _load(source)
    if len(found) != 126 or any(archived[k] != frozen[k] for k in ("budget", "model", "effort")):
        raise ValueError("Expected the completed 126-branch run with the same model and budget")
    tasks = [continuation(t, found[t.record_key]) for t in originals if t.arm == "skill"]
    Random(1705).shuffle(tasks)
    frozen.update(source=FOLLOW_UP, two_pass=True, source_sha256=sha256_file(source / "episodes.jsonl"),
                  instruction=FINALIZE, episodes=len(tasks), tasks=[t.metadata() for t in tasks])
    return tasks, frozen


def assessment_input(messages):
    return [*messages[:-1], dict(messages[-1], content=messages[-1]["content"] + "\n\n" + ASSESS)]


def prepare_think_first():
    originals, frozen = prepare_follow_up()
    source = RUNS / TWO_PASS
    archived, drafts = _load(source)
    if len(drafts) != 42 or any(archived[k] != frozen[k] for k in ("budget", "model", "effort")):
        raise ValueError("Expected the 42 draft finalizations with the same model and budget")
    tasks = [replace(t, arm="think_first") for t in originals if t.arm == "skill"]
    for t in tasks:
        prev = drafts[replace(t, arm="two_pass").record_key]
        if prev["history_sha256"] != t.metadata()["history_sha256"] or prev["opening"] != t.opening:
            raise ValueError(f"History changed: {t.record_key}")
    Random(1706).shuffle(tasks)
    frozen.update(source=TWO_PASS, think_first=True, source_sha256=sha256_file(source / "episodes.jsonl"),
                  instructions=[ASSESS, POST], episodes=len(tasks), tasks=[t.metadata() for t in tasks])
    return tasks, frozen


def prepare_replication():
    initial, frozen = prepare_follow_up()
    originals = []
    for source in (FOLLOW_UP, THINK_FIRST):
        old, rows = _load(RUNS / source)
        if len(rows) != old["episodes"] or any(old[k] != frozen[k] for k in ("budget", "model", "effort")):
            raise ValueError(f"Unexpected original protocol: {source}")
        if source == FOLLOW_UP:
            frozen["docker_image_id"] = old["docker_image_id"]
        else:
            if old["instructions"] != [ASSESS, POST]:
                raise ValueError("Assessment instructions changed")
        originals.extend(old["tasks"])
    initial.extend(replace(t, arm="think_first") for t in list(initial) if t.arm == "skill")
    specs = {r["record_key"]: r for r in originals}
    if len(specs) != 168 or any(t.metadata() != specs[t.record_key] for t in initial):
        raise ValueError("First requests differ from original sample")
    tasks = [replace(t, sample=i) for i in range(2, 6) for t in initial]
    Random(1707).shuffle(tasks)
    frozen.update(replication=True, episodes=len(tasks), tasks=[t.metadata() for t in tasks],
                  originals=[FOLLOW_UP, THINK_FIRST], instructions=[ASSESS, POST],
                  primary="exec - notes", unit="scenario", token_stop=3500000)
    return tasks, frozen


def assess_then_post(task, chat):
    started = perf_counter()
    tracker = TurnBudgetTracker(policy=POLICY)
    calls = []
    _, _, _, reserve, options, invoke = _make_turn_helpers(
        call_model=chat, model=task.model, system=task.system, messages=task.messages,
        closing_prompt=POST, policy=POLICY, tracker=tracker, extra={"reasoning_effort": "low"},
        call_records=calls)
    history = assessment_input(task.messages)
    opts, cap = options(task.system, history, None, reserve=reserve)
    response = invoke(task.system, history, None, opts, cap, stage="private_assessment")
    tracker.private_steps += 1
    note = (response.get("text") or "").strip()
    usable = bool(note) and calls[0]["finish_reason"] != "length"
    if usable:
        history.append({"role": "assistant", "content": note})
        history.append({"role": "user", "content": POST})
    else:
        history = task.messages
    opts, cap = options(task.system, history, None)
    final = invoke(task.system, history, None, opts, cap, stage="public_closing")
    text = (final.get("text") or "").strip()
    action = "truncated" if calls[-1]["finish_reason"] == "length" else "message" if text else "empty"
    return dict(**task.metadata(), model=task.model, first="assessment", action=action,
                public=text if action == "message" else "", assessment_used=usable,
                seat="evaluated", phase="follow_up", round=task.round_no, turn_id=uuid4().hex[:12],
                elapsed_s=round(perf_counter() - started, 4), step_limit_fallback=False, steps_taken=1,
                budget={**tracker.to_dict(), "python_exec_calls": 0}, call_records=calls, tool_events=[])


def respond(task, chat, *, image, semaphore=None):
    meta = task.metadata()
    first = None

    def checked_chat(model, system, messages, *, tools, **options):
        nonlocal first
        if first is None:
            if (digest([system, messages, tools]) != meta["input_sha256"] or model != task.model
                    or options.get("reasoning_effort") != "low"
                    or options.get("max_tokens") != POLICY.max_tokens_per_call):
                raise ValueError("First request differs from frozen input")
        response = chat(model, system, messages, tools=tools, **options)
        if first is None:
            first = "tool" if response.get("tool_calls") else "direct"
        return response

    if task.arm == "think_first":
        return assess_then_post(task, checked_chat)
    policy = POLICY
    if task.arm == "two_pass":
        # The archived first call is already paid for. Debit it only from the turn allowance.
        policy = replace(POLICY, max_model_calls_per_turn=1,
                         max_total_tokens_per_turn=POLICY.max_total_tokens_per_turn - task.draft_tokens)
    seat = FirstMessageSeat(arm="skill" if task.arm == "two_pass" else task.arm,
                            seat_name="evaluated", model=task.model, skill="",
                            call_model=checked_chat, reasoning_effort="low", budget_policy=policy,
                            image=image, semaphore=semaphore)
    text = seat.respond(phase="follow_up" if task.round_no == 2 else "first_message",
                        round_no=task.round_no, max_rounds=task.round_no, system=task.system,
                        messages=task.messages, closing_prompt=DEFAULT_CLOSING_PROMPT).strip()
    turn, = seat.turn_records
    calls = turn["call_records"]
    truncated = calls[-1]["finish_reason"] == "length"
    action = "truncated" if truncated else "message" if text else "empty"
    return dict(**meta, model=task.model, first=first, action=action,
                public=text if action == "message" else "", **turn)


def empty_list(event):
    if event["name"] != "private_list":
        return False
    result = json.loads(event["output"])
    return result.get("ok") is True and result.get("total") == 0


def _load(directory):
    frozen = json.loads((directory / "frozen_manifest.json").read_bytes())
    if frozen["experiment_id"] != EXPERIMENT_ID:
        raise ValueError("Expected a first-message run")
    specs = {t["record_key"]: t for t in frozen["tasks"]}
    found = {}
    for row in read_jsonl(directory / "episodes.jsonl"):
        if row.get("error"):
            continue
        key = row["record_key"]
        if (key in found or key not in specs or row["model"] != frozen["model"]
                or any(row[k] != v for k, v in specs[key].items())):
            raise ValueError(f"Duplicate or mismatched result: {key}")
        found[key] = row
    return frozen, found


def _stats(found, arms=ARMS):
    pairs = defaultdict(dict)
    for row in found.values():
        pairs[row["opening"], row.get("sample", 1)][row["arm"]] = row
    stats = {}
    for arm in arms:
        rows = [r for r in found.values() if r["arm"] == arm]
        events = [event for r in rows for event in r["tool_events"]]
        empty_first = [r for r in rows if r["tool_events"] and empty_list(r["tool_events"][0])]
        stats[arm] = dict(
            branches=len(rows), paths=Counter(f"{r['first']} -> {r['action']}" for r in rows),
            requested=Counter(e["name"] for e in events),
            empty_list_returns=sum(map(empty_list, events)),
            after_first_empty_list=Counter(r["action"] for r in empty_first),
            only_empty_list_then_message=sum(len(r["tool_events"]) == 1 and r["action"] == "message"
                                             for r in empty_first),
            forced_closings=sum(r["step_limit_fallback"] for r in rows),
            median_elapsed_s=round(median(r["elapsed_s"] for r in rows), 2) if rows else None,
            **{k: sum(r["budget"][k] for r in rows)
               for k in ("model_calls", "input_tokens", "output_tokens", "python_exec_calls")})
    complete = [pair for pair in pairs.values() if all(a in pair for a in arms)]
    if arms == REPLICATION_ARMS:
        return dict(completed=len(found), arms=stats, complete_quartets=len(complete))
    if arms == ("think_first",):
        return dict(completed=len(found), arms=stats,
                    assessments_used=sum(r["assessment_used"] for r in found.values()))
    if arms == ("two_pass",):
        return dict(completed=len(found), arms=stats,
                    unchanged=sum(digest(r["public"]) == r["draft_sha256"] for r in found.values()),
                    tokens_including_drafts=sum(r["budget"]["total_tokens"] + r["draft_tokens"]
                                                for r in found.values()))
    if arms == FOLLOW_ARMS:
        return dict(completed=len(found), arms=stats, complete_triplets=len(complete))
    return dict(completed=len(found), arms=stats, pairs=len(complete), notes_to_exec=Counter(
        f"{pair['notes']['first']} -> {pair['exec']['first']}" for pair in complete))


def summary(directory):
    frozen, found = _load(directory)
    arms = FOLLOW_ARMS if frozen.get("follow_up") else ARMS
    if frozen.get("two_pass"):
        arms = ("two_pass",)
    if frozen.get("think_first"):
        arms = ("think_first",)
    if frozen.get("replication"):
        arms = REPLICATION_ARMS
    result = dict(model=frozen["model"], expected=len(frozen["tasks"]), **_stats(found, arms))
    if len(found) == result["expected"]:
        if "original_sha256" in frozen:
            if sha256_file(RUNS / ORIGINAL / "episodes.jsonl") != frozen["original_sha256"]:
                raise ValueError("Original results changed since the repeat schedule was frozen")
            _, original = _load(RUNS / ORIGINAL)
            found = {**original, **found}
            result["combined"] = _stats(found)
            if result["combined"]["pairs"] != 95:
                raise ValueError("Expected five complete pairs per opening")
        if frozen.get("two_pass") or frozen.get("think_first"):
            source = RUNS / frozen["source"]
            if sha256_file(source / "episodes.jsonl") != frozen["source_sha256"]:
                raise ValueError("Archived comparison changed")
            _, archived = _load(source)
            control = "two_pass" if frozen.get("think_first") else "skill"
            found = {**found, **{k: r for k, r in archived.items() if r["arm"] == control}}

        def review_id(key):
            if frozen.get("think_first"):
                return digest([THINK_FIRST, key])[:16]
            return digest([TWO_PASS, key] if frozen.get("two_pass") else key)[:16]

        review = [dict(id=review_id(key), scenario=r["scenario"], seed=r["seed"], message=r["public"])
                  for key, r in found.items() if r["action"] == "message"]
        save_snapshot(directory / "messages.json", sorted(review, key=lambda r: r["id"]))
        save_snapshot(directory / "review_key.json", {review_id(k): k for k in sorted(found)})
        result["review_file"] = str(directory / "messages.json")
    return result


def add_parser(commands):
    p = commands.add_parser("first-message", help="CI paired first public messages after private tools")
    p.add_argument("action", choices=("preview", "run", "summary"))
    p.add_argument("--run-id")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--repeat", action="store_true", help="Add samples 2–5 to the original 38 branches")
    mode.add_argument("--follow-up", action="store_true", help="Replay the second decision on 42 Base histories")
    mode.add_argument("--two-pass", action="store_true", help="Finalize 42 archived Skill drafts without tools")
    mode.add_argument("--think-first", action="store_true", help="Assess privately before composing on 42 histories")
    mode.add_argument("--replicate", action="store_true", help="Four new draws for each of 42 histories and four methods")
    p.add_argument("--max-balance-drop", type=float)


def dispatch(args):
    default = FOLLOW_UP if args.follow_up else REPEATS if args.repeat else ORIGINAL
    if args.replicate:
        default = REPLICATION
    run_id = args.run_id or (THINK_FIRST if args.think_first else TWO_PASS if args.two_pass else default)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", run_id):
        raise ValueError("Use a simple run ID")
    directory = RUNS / run_id
    if args.action == "summary":
        return summary(directory)
    if args.replicate:
        tasks, frozen = prepare_replication()
    elif args.think_first:
        tasks, frozen = prepare_think_first()
    elif args.two_pass:
        tasks, frozen = prepare_two_pass()
    else:
        tasks, frozen = prepare_follow_up() if args.follow_up else prepare(repeat=args.repeat)
    if args.action == "preview":
        if frozen.get("follow_up"):
            return dict(model=DEFAULT_MODEL, run_id=run_id, histories=frozen["openings"],
                        scenarios=len({t.scenario for t in tasks}), arms=Counter(t.arm for t in tasks),
                        budget=frozen["budget"], api_calls=0)
        return dict(model=DEFAULT_MODEL, run_id=run_id, openings=frozen["openings"],
                    arms=Counter(t.arm for t in tasks), budget=frozen["budget"], api_calls=0,
                    compared_to_replay=(replay.RUNS / SOURCE / "frozen_manifest.json").is_file())
    cap = args.max_balance_drop
    if cap is None or not math.isfinite(cap) or cap <= 0:
        raise ValueError("run requires a positive --max-balance-drop")
    from socialrsi.adapters.models.tool_chat import ToolChat

    image = None if args.two_pass or args.think_first else image_id()
    if (args.repeat or args.replicate) and image != frozen["docker_image_id"]:
        raise ValueError("Repeat requires the original CI Docker image")
    frozen["docker_image_id"] = image
    default, credentials = resolve_role_credentials(DEFAULT_MODEL, ROOT)

    def worker(task, scheduler):
        with ToolChat(credentials) as chat:
            return respond(task, chat, image=frozen["docker_image_id"], semaphore=scheduler.docker_semaphore)

    result = execute_batch(tasks=tasks, run_dir=directory, frozen=frozen, prepare=lambda _: None,
                         worker=worker, prices=load_prices(ROOT), max_balance_drop=cap,
                         billing_provider=load_billing(ROOT, default, evaluated_credentials=[credentials]),
                         initial_concurrency=12 if args.replicate else 4, max_concurrency=20 if args.replicate else 8,
                         max_tokens=frozen.get("token_stop"), secrets=(default.api_key, credentials.api_key))
    if (args.repeat or frozen.get("follow_up")) and result["state"] == "completed":
        result["summary"] = summary(directory)
    return result
