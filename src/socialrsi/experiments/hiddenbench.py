"""Paired single-seat interventions in HiddenBench, using the shared batch runtime."""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import random
import re
from statistics import mean

from socialrsi.adapters.benchmarks.hiddenbench import (
    DEFAULT_DATA_PATH, DEFAULT_PROMPT_DIR, HiddenBenchBenchmarkAdapter, HiddenBenchTask,
    load_hiddenbench_tasks,
)
from socialrsi.adapters.models.config import DEFAULT_MODEL, resolve_role_credentials
from socialrsi.agents.hiddenbench import HiddenBenchAgent
from socialrsi.agents.workspace_actions import ACTION_ARMS, EXEC_ARMS
from socialrsi.analysis.benchmark_summary import validate_and_load_run
from socialrsi.analysis.stats import workspace_action_totals
from socialrsi.core.models import BudgetPolicy
from socialrsi.experiments.resources import ROOT, load_universal_skill, sha256_file
from socialrsi.experiments.workspace_budget import MAX_TOKENS_PER_CALL
from socialrsi.runtime.accounting import load_prices
from socialrsi.runtime.billing import load_billing
from socialrsi.runtime.controller import execute_batch
from socialrsi.runtime.storage import save_snapshot

EXPERIMENT_ID = "workspace/hiddenbench"
UPSTREAM = "3be6ca16973e4fb751ffc0dfb7eb11f2d28335d1"
BASE_ARMS = ("base", "skill", "notes", "exec")
ARMS = (*BASE_ARMS, "structured_single", "structured_all", *ACTION_ARMS)
SPLIT_SEED = 1701
POLICY = BudgetPolicy(protocol_version="strict_tool_v2", max_model_calls_per_turn=6,
                      max_private_steps_per_turn=6, max_tool_calls_per_turn=12,
                      max_subcalls_per_turn=0, max_tokens_per_call=MAX_TOKENS_PER_CALL,
                      max_total_tokens_per_turn=65536)


@dataclass(frozen=True)
class Episode:
    question: HiddenBenchTask
    seed: int
    focus: str
    arm: str
    model: str
    effort: str
    rounds: int
    profile: str

    @property
    def scenario(self):
        return self.question.name

    @property
    def record_key(self):
        return f"hb_{self.question.id}_{self.seed}_{self.arm}"

    def adapter(self):
        mode = self.arm if self.arm.startswith("structured_") else "native"
        return HiddenBenchBenchmarkAdapter(rounds=self.rounds, evaluated_seat=self.focus,
                                           profile=self.profile, discussion=mode)


def plan(args):
    questions = load_hiddenbench_tasks()
    rng = random.Random(SPLIT_SEED)
    pilot = [2, 14]
    for source, count in (("manual_or_adapted", 1), ("generated", 9)):
        pilot += rng.sample([q.id for q in questions if q.source == source and q.id not in pilot], count)
    selected = [q for q in questions if (q.id in pilot) == (args.split == "pilot")]
    if args.rounds < 1 or (args.limit is not None and not 1 <= args.limit <= len(selected)):
        raise ValueError("Use positive rounds and a limit within the selected split")
    arms = args.arms or (["base"] if args.full_profile else BASE_ARMS)
    if args.full_profile and list(arms) != ["base"]:
        raise ValueError("Full Profile is an independent base vote only")
    if len(set(args.seeds)) != len(args.seeds) or len(set(arms)) != len(arms):
        raise ValueError("Duplicate seeds or arms")
    tasks = []
    for i, q in enumerate(selected[:args.limit]):
        for j, seed in enumerate(args.seeds):
            # Rotate the focal person and arm order, never the facts between arms.
            seat = f"Person {1 + (i + j) % len(q.hidden_information)}"
            offset = (i * len(args.seeds) + j) % len(arms)
            for arm in arms[offset:] + arms[:offset]:
                tasks.append(Episode(q, seed, seat, arm, args.model, args.effort, args.rounds,
                                     "full" if args.full_profile else "hidden"))
    return tasks


def opening(task):
    adapter = task.adapter()
    # As upstream, each question has its own RNG stream.
    seed = int(task.question.id) * 10_000 + task.seed
    state = adapter.initialize(task.question, seed=seed)
    facts = [asdict(person) for person in state.opening]
    digest = hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()
    return adapter, state, digest


def play(task, call_model, *, skill, image=None, semaphore=None, prefix=None, capture=False, reminder="",
         agent_factory=None):
    adapter, state, digest = opening(task)
    if prefix is not None:
        if capture or prefix["seed"] != state.seed:
            raise ValueError("Unexpected HiddenBench prefix")
        for seat in state.seats:
            vote = json.dumps(prefix["initial_votes"][seat])
            adapter.execute_action(state, adapter.parse_action(state, vote))
        for post in prefix["discussion"]:
            if post["seat"] != state.current_seat or post["seat"] == task.focus or post["round"] != 1:
                raise ValueError("Mismatched public prefix")
            adapter.execute_action(state, adapter.parse_action(state, post["text"]))
        if state.phase != "discussion" or state.current_seat != task.focus:
            raise ValueError("Expected first focal turn")
    events = []
    agent = (agent_factory or HiddenBenchAgent)(
        arm=task.arm, focus_seat=task.focus, call_model=call_model,
        model=task.model, reasoning_effort=task.effort, skill=skill,
        budget_policy=POLICY, image=image, semaphore=semaphore, event_sink=events.append,
        **({"view": lambda: adapter.seat_view(state, task.focus)} if agent_factory else {}),
    )
    agent.discussion_reminder = reminder
    while not adapter.is_terminal(state):
        seat = state.current_seat
        if capture and state.phase == "discussion" and seat == task.focus:
            break
        system, *history = adapter.messages(state, seat)
        for attempt in range(3):
            text = agent.respond(seat=seat, phase=state.phase, round_no=state.round_no,
                                 max_rounds=state.max_rounds, system=system["content"], messages=history,
                                 retry=attempt > 0)
            try:
                action = adapter.parse_action(state, text)
                break
            except ValueError:
                if attempt == 2 or state.phase == "discussion":
                    raise
                history.extend([{"role": "assistant", "content": text},
                                {"role": "user", "content": "Return valid JSON with a non-empty rationale "
                                 f"and a vote exactly matching one of {list(task.question.possible_answers)}."}])
        adapter.execute_action(state, action)

    usage = Counter()
    for turn in agent.turn_records:
        for key in ("model_calls", "input_tokens", "output_tokens", "tool_calls", "python_exec_calls"):
            usage[key] += turn["budget"][key]
    record = dict(record_key=task.record_key, question=task.question.id, source=task.question.source,
                  profile=task.profile, seed=task.seed, arm=task.arm, focus=task.focus,
                  rounds=state.max_rounds, opening_sha256=digest, **usage, **adapter.score(state))
    if agent.actions:
        record["workspace_actions"] = agent.actions.counts
    # This trace is for offline analysis only. Only adapter.messages ever enters a turn.
    trace = dict(seed=state.seed, opening=[asdict(p) for p in state.opening],
                 initial_votes=state.initial_votes, discussion=state.discussion_messages,
                 final_votes=state.final_votes, turns=agent.turn_records, workspace_events=events)
    return record, trace


def run(tasks, args, directory, frozen):
    from socialrsi.adapters.benchmarks.ci.docker_runner import image_id
    from socialrsi.adapters.models.tool_chat import ToolChat

    image = image_id() if any(t.arm in EXEC_ARMS for t in tasks) else None
    default, credentials = resolve_role_credentials(args.model, ROOT)
    skill, _, skill_hash = load_universal_skill()
    sources = [Path(__file__), DEFAULT_DATA_PATH, *DEFAULT_PROMPT_DIR.glob("*.txt"),
               *(ROOT / "src/socialrsi" / f for f in (
                   "adapters/benchmarks/hiddenbench.py", "agents/hiddenbench.py", "agents/tool_loop.py",
                   "agents/workspace_actions.py",
                   "adapters/models/tool_chat.py", "adapters/benchmarks/ci/dual_workspace.py"))]
    frozen.update(skill_sha256=skill_hash, docker_image_id=image, budget=asdict(POLICY),
                  hashes={p.relative_to(ROOT).as_posix(): sha256_file(p) for p in sources})

    def worker(task, scheduler):
        with ToolChat(credentials) as chat:
            record, trace = play(task, chat, skill=skill, image=image, semaphore=scheduler.docker_semaphore)
        record["trace"] = f"transcripts/{task.record_key}.json"
        save_snapshot(directory / record["trace"], trace)
        return record

    return execute_batch(tasks=tasks, run_dir=directory, frozen=frozen, worker=worker,
                         prepare=lambda _: None, prices=load_prices(ROOT),
                         billing_provider=load_billing(ROOT, default, evaluated_credentials=[credentials]),
                         max_balance_drop=args.max_balance_drop, initial_concurrency=args.concurrency,
                         max_concurrency=args.concurrency, docker_concurrency=min(4, args.concurrency),
                         secrets=(default.api_key, credentials.api_key))


def paired(rows, reference, treatment="exec"):
    pairs = {(r["question"], r["seed"], r["arm"]): r for r in rows}
    diffs = {}
    for r in rows:
        other = pairs.get((r["question"], r["seed"], reference))
        if r["arm"] != treatment or other is None:
            continue
        if (r["focus"], r["opening_sha256"]) != (other["focus"], other["opening_sha256"]):
            raise ValueError("Unmatched HiddenBench opening")
        delta = int(r["evaluated_final_correct"]) - int(other["evaluated_final_correct"])
        diffs.setdefault(r["question"], []).append(delta)
    if not diffs:
        return None
    values = [d for group in diffs.values() for d in group]
    means = [mean(group) for group in diffs.values()]
    rng = random.Random(SPLIT_SEED)
    samples = sorted(sum(rng.choices(means, k=len(means))) / len(means) for _ in range(2000))
    return dict(questions=len(means), pairs=len(values), wins=values.count(1), losses=values.count(-1),
                ties=values.count(0), delta_pp=round(100 * mean(means), 2),
                ci95_pp=[round(100 * samples[i], 2) for i in (49, 1949)] if len(means) > 1 else None)


def summary(directory):
    manifest, valid, errors, counts = validate_and_load_run(
        directory, expected_experiment_id=EXPERIMENT_ID
    )
    rows = [valid[key] for key in manifest["keys"] if key in valid]
    for row in rows:
        opening = manifest["openings"].get(f"{row['question']}:{row['seed']}")
        expected_key = f"hb_{row['question']}_{row['seed']}_{row['arm']}"
        if (row["record_key"] != expected_key or not opening or
                row["profile"] != manifest["profile"] or
                row["rounds"] != manifest["rounds_by_arm"].get(row["arm"]) or
                (row["focus"], row["opening_sha256"]) != (opening["focus"], opening["sha256"])):
            raise ValueError(f"HiddenBench episode differs from frozen plan: {row['record_key']}")
    result = dict(completed=len(rows), expected=len(manifest["keys"]), profile=manifest["profile"], arms={},
                  technical_error_rows=counts["technical_error_rows"],
                  unresolved_error_keys=sorted({row["record_key"] for row in errors} - valid.keys()))
    for arm in manifest["arms"]:
        group = [r for r in rows if r["arm"] == arm]
        metrics = ("evaluated_initial_correct", "evaluated_final_correct", "pre_average_accuracy",
                   "post_average_accuracy", "pre_majority_accuracy", "post_majority_accuracy", "discussion_gain")
        result["arms"][arm] = dict(
            **workspace_action_totals(group),
            episodes=len(group), **{k: round(mean(r[k] for r in group), 4) for k in metrics
                                    if group and group[0][k] is not None},
            **{k: sum(r[k] for r in group) for k in ("model_calls", "input_tokens", "output_tokens",
                                                    "tool_calls", "python_exec_calls")})
    if manifest["profile"] == "hidden":
        result["exec_vs_notes"] = paired(rows, "notes")
        result["exec_vs_skill"] = paired(rows, "skill")
        for arm in ACTION_ARMS:
            if arm in manifest["arms"] and "exec" in manifest["arms"]:
                result[f"{arm}_vs_exec"] = paired(rows, "exec", arm)
        result["by_source"] = {source: paired([r for r in rows if r["source"] == source], "notes")
                               for source in sorted({r["source"] for r in rows})}
    return result


def add_parser(commands):
    sub = commands.add_parser("hiddenbench", help="Hidden information and final voting").add_subparsers(
        dest="operation", required=True)
    for operation in ("preview", "run", "summary"):
        parser = sub.add_parser(operation)
        if operation != "preview":
            parser.add_argument("--run-id", required=True)
        if operation == "summary":
            continue
        parser.add_argument("--split", choices=("pilot", "holdout"), default="pilot")
        parser.add_argument("--limit", type=int)
        parser.add_argument("--rounds", type=int, default=15)
        parser.add_argument("--seeds", type=int, nargs="+", default=[0, 1])
        parser.add_argument("--arms", choices=ARMS, nargs="+")
        parser.add_argument("--full-profile", action="store_true")
        parser.add_argument("--model", default=DEFAULT_MODEL)
        parser.add_argument("--effort", default="low", choices=("low", "high"))
        if operation == "run":
            parser.add_argument("--concurrency", default=4, type=int)
            parser.add_argument("--max-balance-drop", required=True, type=float)


def dispatch(args):
    if args.operation != "preview":
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", args.run_id):
            raise ValueError("Invalid run ID")
        directory = ROOT / "runs/hiddenbench" / args.run_id
        if args.operation == "summary":
            return summary(directory)
    tasks = plan(args)
    openings, rounds_by_arm = {}, {}
    turns = 0
    for task in tasks:
        _, state, digest = opening(task)
        rounds_by_arm[task.arm] = state.max_rounds
        key = f"{task.question.id}:{task.seed}"
        opening_data = dict(focus=task.focus, seed=state.seed, sha256=digest)
        if openings.setdefault(key, opening_data) != opening_data:
            raise ValueError("Arms do not share opening facts")
        turns += len(state.seats) * (1 if args.full_profile else state.max_rounds + 2)
    overview = dict(experiment_id=EXPERIMENT_ID, upstream=UPSTREAM, model=args.model, effort=args.effort,
                    split=args.split, split_seed=SPLIT_SEED, profile=tasks[0].profile,
                    questions=sorted({t.question.id for t in tasks}), seeds=args.seeds,
                    rounds_by_arm=rounds_by_arm,
                    arms=Counter(t.arm for t in tasks), episodes=len(tasks), native_turns=turns)
    if args.operation == "preview":
        return dict(**overview, openings=len(openings), max_tokens_per_call=POLICY.max_tokens_per_call, api_calls=0)
    return run(tasks, args, directory, dict(**overview, openings=openings, keys=[t.record_key for t in tasks]))
