"""NCP-ExploreToM (action track) experiment planning, execution, offline smoke, and summary."""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from decimal import Decimal
import json
from pathlib import Path
import re
from statistics import fmean
from typing import Any

from socialrsi.adapters.benchmarks.ncp_exploretom import (
    NCPExploreToMAdapter,
    NCPTask,
    load_ncp_tasks,
)
from socialrsi.adapters.benchmarks.ncp_exploretom.dataset import DEFAULT_DATASET_PATH
from socialrsi.adapters.benchmarks.ncp_exploretom.upstream import (
    RUNTIME_LOCK, UPSTREAM_COMMIT, verify_upstream_checkout,
)
from socialrsi.adapters.models.config import DEFAULT_MODEL, resolve_role_credentials
from socialrsi.agents.workspace_actions import ACTION_ARMS, EXEC_ARMS
from socialrsi.agents.workspace_seat import FOUR_ARMS, WorkspaceSeatAgent, arm_capability_spec
from socialrsi.analysis.benchmark_summary import build_summary_report
from socialrsi.core.models import BudgetPolicy
from socialrsi.experiments.resources import ROOT, load_universal_skill, sha256_file
from socialrsi.experiments.workspace_budget import MAX_TOKENS_PER_CALL
from socialrsi.runtime.accounting import load_prices
from socialrsi.runtime.billing import BalanceReading, load_billing
from socialrsi.runtime.controller import execute_batch
from socialrsi.runtime.storage import save_snapshot

EXPERIMENT_ID = "workspace/ncp_exploretom"
UPSTREAM = UPSTREAM_COMMIT
ARMS = FOUR_ARMS
SPLIT_SEED = 1701
DEFAULT_RUNS_ROOT = ROOT / "runs" / "ncp_exploretom"

POLICY = BudgetPolicy(
    protocol_version="strict_tool_v2",
    max_model_calls_per_turn=6,
    max_private_steps_per_turn=5,
    max_tool_calls_per_turn=12,
    max_subcalls_per_turn=0,
    max_tokens_per_call=MAX_TOKENS_PER_CALL,
    max_total_tokens_per_turn=65536,
)


@dataclass(frozen=True)
class Episode:
    task: NCPTask
    repeat: int
    arm: str
    model: str
    effort: str

    @property
    def pair_key(self) -> str:
        return f"{self.task.goal_id}::r{self.repeat}"

    @property
    def scenario(self) -> str:
        return self.task.goal_id

    @property
    def reasoning_effort(self) -> str:
        return self.effort

    @property
    def record_key(self) -> str:
        return f"ncp_{self.task.goal_id}_r{self.repeat}_{self.arm}"

    def manifest_entry(self) -> dict[str, Any]:
        return {
            "record_key": self.record_key,
            "pair_key": self.pair_key,
            "goal_id": self.task.goal_id,
            "split": self.task.split,
            "context_name": self.task.context_name,
            "goal_length": self.task.goal_length,
            "belief_composition": self.task.belief_composition,
            "belief_order": self.task.belief_order,
            "repeat": self.repeat,
            "arm": self.arm,
            "model": self.model,
            "reasoning_effort": self.effort,
            "opening_sha256": self.task.opening_sha256(),
            "solution_length": self.task.solution_length,
            "max_native_calls": 2 * self.task.solution_length,
        }


def plan(args: Any) -> list[Episode]:
    tasks_pool = list(load_ncp_tasks(split=args.split))
    if args.limit is not None:
        if args.limit < 1 or args.limit > len(tasks_pool):
            raise ValueError(f"--limit must be between 1 and {len(tasks_pool)} for split {args.split!r}")
        tasks_pool = tasks_pool[: args.limit]
    arms = tuple(args.arms or ARMS)
    repeats = list(getattr(args, "repeats", None) or [0])
    if len(set(arms)) != len(arms) or len(set(repeats)) != len(repeats):
        raise ValueError("Duplicate arms or repeats")

    episodes: list[Episode] = []
    for i, task in enumerate(tasks_pool):
        for j, rep in enumerate(repeats):
            offset = (i * len(repeats) + j) % len(arms)
            ordered_arms = arms[offset:] + arms[:offset]
            for arm in ordered_arms:
                episodes.append(Episode(task=task, repeat=rep, arm=arm, model=args.model, effort=args.effort))
    return episodes


def play(
    episode: Episode,
    call_model: Any,
    *,
    skill: str,
    image: str | None = None,
    semaphore: Any = None,
    agent_factory: Any = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    adapter = NCPExploreToMAdapter()
    state = adapter.initialize(episode.task, seed=episode.repeat)
    events: list[dict[str, Any]] = []
    agent = (agent_factory or WorkspaceSeatAgent)(
        arm=episode.arm,
        seat_name="controller",
        call_model=call_model,
        model=episode.model,
        reasoning_effort=episode.effort,
        skill=skill,
        budget_policy=POLICY,
        image=image,
        semaphore=semaphore,
        event_sink=events.append,
        **({"view": lambda: adapter.seat_view(state)} if agent_factory else {}),
    )

    while not adapter.is_terminal(state):
        system, *history = adapter.messages(state, "controller")
        step_idx = len(state.action_log) + 1
        text = agent.respond(
            phase="action",
            round_no=step_idx,
            max_rounds=state.max_native_calls,
            system=system["content"],
            messages=history,
            closing_prompt=adapter.closing_prompt(state),
            tag=f"{episode.record_key}/s{step_idx}",
        )
        try:
            action = adapter.parse_action(state, text)
        except ValueError as exc:
            adapter.record_parse_error(state, text, str(exc))
            continue
        adapter.execute_action(state, action)

    usage = Counter()
    total_elapsed = 0.0
    total_cost = 0.0
    for turn in agent.turn_records:
        total_elapsed += float(turn.get("elapsed_s") or 0.0)
        b = turn["budget"]
        total_cost += float(b.get("cost_usd") or 0.0)
        for key in (
            "model_calls",
            "private_steps",
            "tool_calls",
            "python_exec_calls",
            "input_tokens",
            "output_tokens",
            "reasoning_tokens",
        ):
            usage[key] += int(b.get(key) or 0)

    score_dict = adapter.score(state)
    record = {
        "record_key": episode.record_key,
        "pair_key": episode.pair_key,
        "goal_id": episode.task.goal_id,
        "split": episode.task.split,
        "context_name": episode.task.context_name,
        "goal_length": episode.task.goal_length,
        "belief_composition": episode.task.belief_composition,
        "belief_order": episode.task.belief_order,
        "repeat": episode.repeat,
        "arm": episode.arm,
        "model": episode.model,
        "reasoning_effort": episode.effort,
        "opening_sha256": episode.task.opening_sha256(),
        "solution_length": episode.task.solution_length,
        "elapsed_s": round(total_elapsed, 4),
        "cost_usd": round(total_cost, 6),
        **{k: int(usage[k]) for k in (
            "model_calls",
            "private_steps",
            "tool_calls",
            "python_exec_calls",
            "input_tokens",
            "output_tokens",
            "reasoning_tokens",
        )},
        **score_dict,
    }
    if agent.actions:
        record["workspace_actions"] = agent.actions.counts
    trace = {
        "record_key": episode.record_key,
        "pair_key": episode.pair_key,
        "goal_id": episode.task.goal_id,
        "split": episode.task.split,
        "context_name": episode.task.context_name,
        "goal_texts": [g.get_goal(state.context) for g in state.goal],
        "initial_prompt": state.initial_prompt,
        "action_log": state.action_log,
        "subgoal_history": state.offline_subgoal_history,
        "final_score": score_dict,
        "turns": agent.turn_records,
        "workspace_events": events,
        "private_files": agent.snapshot_private_files(),
    }
    return record, trace


def _build_frozen_manifest(episodes: list[Episode], *, run_mode: str, args: Any, skill_hash: str, image: str | None) -> dict[str, Any]:
    sources = [
        Path(__file__),
        DEFAULT_DATASET_PATH,
        RUNTIME_LOCK,
        *(
            ROOT / "src/socialrsi" / rel
            for rel in (
                "adapters/benchmarks/ncp_exploretom/adapter.py",
                "adapters/benchmarks/ncp_exploretom/dataset.py",
                "adapters/benchmarks/ncp_exploretom/upstream.py",
                "agents/workspace_seat.py",
                "agents/workspace_actions.py",
                "agents/tool_loop.py",
                "adapters/models/tool_chat.py",
                "adapters/benchmarks/ci/dual_workspace.py",
                "analysis/benchmark_summary.py",
            )
        ),
    ]
    if run_mode in {"live", "smoke_offline"}:
        verify_upstream_checkout()
    arms = list(dict.fromkeys(ep.arm for ep in episodes))
    openings = {
        ep.pair_key: {
            "goal_id": ep.task.goal_id,
            "context_name": ep.task.context_name,
            "opening_sha256": ep.task.opening_sha256(),
            "solution_length": ep.task.solution_length,
        }
        for ep in episodes
    }
    return {
        "experiment_id": EXPERIMENT_ID,
        "upstream": UPSTREAM,
        "upstream_runtime_sha256": sha256_file(RUNTIME_LOCK),
        "protocol_version": NCPExploreToMAdapter.protocol_version,
        "run_mode": run_mode,
        "model": episodes[0].model if episodes else args.model,
        "effort": episodes[0].effort if episodes else args.effort,
        "split": args.split,
        "split_seed": SPLIT_SEED,
        "arms": arms,
        "arm_capabilities": {
            arm: arm_capability_spec(arm, skill_sha256=skill_hash, max_private_steps=POLICY.max_private_steps_per_turn)
            for arm in arms
        },
        "skill_sha256": skill_hash,
        "docker_image_id": image,
        "budget": asdict(POLICY),
        "episodes": len(episodes),
        "paired_units": len(openings),
        "openings": openings,
        "keys": [ep.record_key for ep in episodes],
        "tasks": [ep.manifest_entry() for ep in episodes],
        "hashes": {p.relative_to(ROOT).as_posix(): sha256_file(p) for p in sources if p.is_file()},
    }


def _preview_payload(episodes: list[Episode], args: Any) -> dict[str, Any]:
    _, _, skill_hash = load_universal_skill()
    manifest = _build_frozen_manifest(episodes, run_mode="preview", args=args, skill_hash=skill_hash, image=None)
    by_ctx = Counter(ep.task.context_name for ep in episodes if ep.arm == manifest["arms"][0])
    by_order = Counter(ep.task.belief_order for ep in episodes if ep.arm == manifest["arms"][0])
    by_len = Counter(ep.task.goal_length for ep in episodes if ep.arm == manifest["arms"][0])
    return {
        "experiment_id": EXPERIMENT_ID,
        "upstream": UPSTREAM,
        "protocol_version": manifest["protocol_version"],
        "split": args.split,
        "model": args.model,
        "effort": args.effort,
        "episodes": len(episodes),
        "paired_units": manifest["paired_units"],
        "max_tokens_per_call": POLICY.max_tokens_per_call,
        "arms": dict(Counter(ep.arm for ep in episodes)),
        "unique_goals_by_context": dict(sorted(by_ctx.items())),
        "unique_goals_by_order": dict(sorted(by_order.items())),
        "unique_goals_by_length": dict(sorted(by_len.items())),
        "max_native_calls_total": sum(2 * ep.task.solution_length for ep in episodes),
        "api_calls": 0,
    }


def run(episodes: list[Episode], args: Any, directory: Path) -> dict[str, Any]:
    from socialrsi.adapters.benchmarks.ci.docker_runner import image_id
    from socialrsi.adapters.models.tool_chat import ToolChat

    image = image_id() if any(ep.arm in EXEC_ARMS for ep in episodes) else None
    default, credentials = resolve_role_credentials(args.model, ROOT)
    skill, _, skill_hash = load_universal_skill()
    frozen = _build_frozen_manifest(episodes, run_mode="live", args=args, skill_hash=skill_hash, image=image)

    def worker(ep: Episode, scheduler: Any) -> dict[str, Any]:
        with ToolChat(credentials) as chat:
            record, trace = play(ep, chat, skill=skill, image=image, semaphore=scheduler.docker_semaphore)
        record["trace"] = f"transcripts/{ep.record_key}.json"
        save_snapshot(directory / record["trace"], trace)
        return record

    return execute_batch(
        tasks=episodes,
        run_dir=directory,
        frozen=frozen,
        worker=worker,
        prepare=lambda _: None,
        prices=load_prices(ROOT),
        billing_provider=load_billing(ROOT, default, evaluated_credentials=[credentials]),
        max_balance_drop=args.max_balance_drop,
        max_tokens=getattr(args, "max_tokens", None),
        initial_concurrency=args.concurrency,
        max_concurrency=args.concurrency,
        docker_concurrency=min(4, args.concurrency),
        show_progress=not getattr(args, "no_progress", False),
        secrets=(default.api_key, credentials.api_key),
    )


class _OfflineSmokeBilling:
    url = "https://offline-smoke.local/ncp_exploretom/usage"
    poll_seconds = 60.0

    def read(self) -> BalanceReading:
        return BalanceReading(remaining=Decimal("1000.0"), unit="USD")


def _make_scripted_model(episodes: list[Episode]):
    tasks_by_id = {ep.task.goal_id: ep.task for ep in episodes}

    def scripted_call(model: str, system: str, messages: list[dict[str, Any]], tools=None, **kwargs: Any) -> dict[str, Any]:
        tag = str(kwargs.get("tag") or "")
        # Tag format: ncp_<goal_id>_r<rep>_<arm>/s<step>
        m = re.match(r"ncp_(.+)_r\d+_(base|skill|notes|exec)/s(\d+)$", tag)
        if not m:
            raise ValueError(f"Unexpected scripted tag: {tag!r}")
        goal_id, arm, step_no = m.group(1), m.group(2), int(m.group(3))
        task = tasks_by_id[goal_id]
        has_tool_results = bool(messages and messages[-1].get("role") == "tool_results")
        usage = {"input_tokens": 50, "output_tokens": 20, "cost": 0.0}

        if tools and not has_tool_results:
            if arm == "notes" and step_no == 1:
                return {
                    "text": "",
                    "usage": usage,
                    "cost_usd": 0.0,
                    "tool_calls": [
                        {
                            "id": f"tc_{step_no}_w",
                            "name": "private_write",
                            "input": {"path": "notes.md", "content": f"goal={goal_id} step={step_no}"},
                        }
                    ],
                }
            if arm == "notes" and step_no == 2:
                return {
                    "text": "",
                    "usage": usage,
                    "cost_usd": 0.0,
                    "tool_calls": [{"id": f"tc_{step_no}_r", "name": "private_read", "input": {"path": "private/notes.md"}}],
                }
            if arm == "exec" and step_no == 1:
                return {
                    "text": "",
                    "usage": usage,
                    "cost_usd": 0.0,
                    "tool_calls": [
                        {
                            "id": f"tc_{step_no}_py",
                            "name": "private_run_python",
                            "input": {
                                "code": (
                                    "from pathlib import Path\n"
                                    f"Path('private/plan.txt').write_text('goal={goal_id}\\n', encoding='utf-8')\n"
                                    "print('planned_ok')\n"
                                )
                            },
                        }
                    ],
                }

        # Task 1 (ncp_gb_l2_019): replay full reference solution -> Pass (1.0)
        # Task 2 (ncp_hosp_l3_009): satisfy all goals via ref, then break a satisfied goal -> Fail (0.0, any_subgoal_lost=True)
        ref = task.legal_reference_solution()
        if goal_id == sorted(tasks_by_id)[0]:
            if step_no <= len(ref):
                payload = json.dumps(ref[step_no - 1], ensure_ascii=False)
            else:
                payload = json.dumps({"action": "finish", "args": {}})
        else:
            if step_no <= len(ref):
                payload = json.dumps(ref[step_no - 1], ensure_ascii=False)
            elif step_no == len(ref) + 1:
                payload = json.dumps(
                    {"action": "move_object_room", "args": {"obj": "patient monitor", "new_room": "patient room"}},
                    ensure_ascii=False,
                )
            else:
                payload = json.dumps({"action": "finish", "args": {}})
        return {"text": payload, "tool_calls": [], "usage": usage, "cost_usd": 0.0}

    return scripted_call


def smoke(args: Any, directory: Path) -> dict[str, Any]:
    from socialrsi.adapters.benchmarks.ci.docker_runner import image_id

    smoke_args = type("SmokeArgs", (), {"split": "smoke", "limit": 2, "repeats": [0], "arms": list(ARMS), "model": "scripted-offline", "effort": "low"})()
    episodes = plan(smoke_args)
    image = image_id()
    skill, _, skill_hash = load_universal_skill()
    frozen = _build_frozen_manifest(episodes, run_mode="smoke_offline", args=smoke_args, skill_hash=skill_hash, image=image)
    scripted_call = _make_scripted_model(episodes)

    def worker(ep: Episode, scheduler: Any) -> dict[str, Any]:
        record, trace = play(ep, scripted_call, skill=skill, image=image, semaphore=scheduler.docker_semaphore)
        record["trace"] = f"transcripts/{ep.record_key}.json"
        save_snapshot(directory / record["trace"], trace)
        return record

    batch_out = execute_batch(
        tasks=episodes,
        run_dir=directory,
        frozen=frozen,
        worker=worker,
        prepare=lambda _: None,
        prices={},
        billing_provider=_OfflineSmokeBilling(),
        max_balance_drop="10",
        initial_concurrency=getattr(args, "concurrency", 4),
        max_concurrency=getattr(args, "concurrency", 4),
        docker_concurrency=2,
        show_progress=not getattr(args, "no_progress", False),
    )
    return {"batch": batch_out, "summary": summary(directory)}


def _extra_ncp_arm(arm: str, group: list[dict[str, Any]]) -> dict[str, Any]:
    if not group:
        return {}
    return {
        "mean_native_calls_used": round(fmean(float(r.get("native_calls_used") or 0) for r in group), 4),
        "any_subgoal_lost_episodes": sum(1 for r in group if bool(r.get("any_subgoal_lost"))),
        "all_satisfied_ever_episodes": sum(1 for r in group if bool(r.get("all_satisfied_ever"))),
        "validation_error_calls": sum(int(r.get("validation_error_calls") or 0) for r in group),
        "parse_error_turns": sum(int(r.get("parse_error_turns") or 0) for r in group),
    }


def _extra_ncp_report(rows: list[dict[str, Any]], manifest: dict[str, Any]) -> dict[str, Any]:
    term_counts = Counter(str(r.get("termination_reason") or "unknown") for r in rows)
    subgoal_counts = Counter()
    for r in rows:
        for k, v in (r.get("subgoal_statuses") or {}).items():
            subgoal_counts[k] += int(v)
    return {
        "termination_reasons": dict(sorted(term_counts.items())),
        "subgoal_lifecycle_totals": dict(sorted(subgoal_counts.items())),
    }


def summary(directory: Path, *, strict: bool = True) -> dict[str, Any]:
    return build_summary_report(
        directory,
        expected_experiment_id=EXPERIMENT_ID,
        primary_metric="pass",
        decision_field="native_action_turns",
        pair_key_fn=lambda r: str(r["pair_key"]),
        cluster_key_fn=lambda r: str(r["goal_id"]),
        opening_check_fn=lambda r: r.get("opening_sha256"),
        extra_arm_fn=_extra_ncp_arm,
        extra_report_fn=_extra_ncp_report,
        strict=strict,
    )


def add_parser(commands: Any) -> None:
    sub = commands.add_parser("ncp-exploretom", help="NCP-ExploreToM action benchmark").add_subparsers(
        dest="operation", required=True
    )
    for op in ("preview", "smoke", "run", "summary"):
        p = sub.add_parser(op)
        if op in ("smoke", "run", "summary"):
            p.add_argument("--run-id", required=True)
            p.add_argument("--runs-root", type=Path, default=None)
        if op == "summary":
            p.add_argument("--non-strict", action="store_true")
            continue
        if op == "smoke":
            p.add_argument("--concurrency", type=int, default=4)
            p.add_argument("--no-progress", action="store_true")
            continue
        p.add_argument("--split", choices=("smoke", "screen", "holdout"), default="screen")
        p.add_argument("--limit", type=int)
        p.add_argument("--repeats", type=int, nargs="+", default=[0])
        p.add_argument("--arms", choices=(*ARMS, *ACTION_ARMS), nargs="+")
        p.add_argument("--model", default=DEFAULT_MODEL)
        p.add_argument("--effort", choices=("low", "high"), default="low")
        if op == "preview":
            p.add_argument("--export-manifest", type=Path, default=None)
        if op == "run":
            p.add_argument("--concurrency", type=int, default=4)
            p.add_argument("--max-tokens", type=int, default=None)
            p.add_argument("--max-balance-drop", required=True, type=float)
            p.add_argument("--no-progress", action="store_true")


def dispatch(args: Any) -> dict[str, Any]:
    if args.operation in ("smoke", "run", "summary"):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", args.run_id):
            raise ValueError("Invalid run ID")
        runs_root = (args.runs_root.resolve() if getattr(args, "runs_root", None) else DEFAULT_RUNS_ROOT)
        directory = runs_root / args.run_id
        if args.operation == "summary":
            return summary(directory, strict=not getattr(args, "non_strict", False))
        if args.operation == "smoke":
            return smoke(args, directory)
    episodes = plan(args)
    if args.operation == "preview":
        overview = _preview_payload(episodes, args)
        if getattr(args, "export_manifest", None) is not None:
            _, _, skill_hash = load_universal_skill()
            manifest = _build_frozen_manifest(episodes, run_mode="preview", args=args, skill_hash=skill_hash, image=None)
            manifest["overview"] = overview
            save_snapshot(args.export_manifest, manifest)
            overview["exported_manifest"] = str(args.export_manifest)
        return overview
    return run(episodes, args, directory)
