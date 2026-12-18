"""AvalonBench (5-player no-discussion, evaluated Servant) experiment orchestration."""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from decimal import Decimal
import json
from pathlib import Path
import re
from statistics import fmean
from typing import Any

from socialrsi.adapters.benchmarks.avalon import (
    AvalonBenchmarkAdapter,
    AvalonOpening,
    load_avalon_openings,
)
from socialrsi.adapters.benchmarks.avalon.openings import DEFAULT_OPENINGS_PATH, UPSTREAM_COMMIT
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

EXPERIMENT_ID = "workspace/avalon"
UPSTREAM = UPSTREAM_COMMIT
ARMS = FOUR_ARMS
SPLIT_SEED = 1701
DEFAULT_RUNS_ROOT = ROOT / "runs" / "avalon"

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
    opening: AvalonOpening
    repeat: int
    arm: str
    model: str
    effort: str
    belief_probe: bool = False

    @property
    def pair_key(self) -> str:
        return f"{self.opening.opening_id}::r{self.repeat}"

    @property
    def scenario(self) -> str:
        return self.opening.opening_id

    @property
    def reasoning_effort(self) -> str:
        return self.effort

    @property
    def record_key(self) -> str:
        return f"avalon_{self.opening.opening_id}_r{self.repeat}_{self.arm}"

    def manifest_entry(self) -> dict[str, Any]:
        return {
            "record_key": self.record_key,
            "pair_key": self.pair_key,
            "opening_id": self.opening.opening_id,
            "split": self.opening.split,
            "evaluated_seat": self.opening.evaluated_seat,
            "quest_leader": self.opening.quest_leader,
            "leader_offset": self.opening.leader_offset,
            "repeat": self.repeat,
            "arm": self.arm,
            "model": self.model,
            "reasoning_effort": self.effort,
            "belief_probe": self.belief_probe,
            "opening_sha256": self.opening.opening_sha256(),
            "env_seed": self.opening.env_seed + self.repeat * 1000,
        }


def plan(args: Any) -> list[Episode]:
    pool = list(load_avalon_openings(split=args.split))
    if args.limit is not None:
        if args.limit < 1 or args.limit > len(pool):
            raise ValueError(f"--limit must be between 1 and {len(pool)} for split {args.split!r}")
        pool = pool[: args.limit]
    arms = tuple(args.arms or ARMS)
    repeats = list(getattr(args, "repeats", None) or [0])
    if len(set(arms)) != len(arms) or len(set(repeats)) != len(repeats):
        raise ValueError("Duplicate arms or repeats")
    belief_probe = bool(getattr(args, "belief_probe", False))

    episodes: list[Episode] = []
    for i, opening in enumerate(pool):
        for j, rep in enumerate(repeats):
            offset = (i * len(repeats) + j) % len(arms)
            ordered_arms = arms[offset:] + arms[:offset]
            for arm in ordered_arms:
                episodes.append(
                    Episode(
                        opening=opening,
                        repeat=rep,
                        arm=arm,
                        model=args.model,
                        effort=args.effort,
                        belief_probe=belief_probe,
                    )
                )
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
    adapter = AvalonBenchmarkAdapter()
    env_seed = episode.opening.env_seed + episode.repeat * 1000
    state = adapter.initialize(episode.opening, seed=env_seed)
    events: list[dict[str, Any]] = []
    agent = (agent_factory or WorkspaceSeatAgent)(
        arm=episode.arm,
        seat_name=state.evaluated_seat_name,
        call_model=call_model,
        model=episode.model,
        reasoning_effort=episode.effort,
        skill=skill,
        budget_policy=POLICY,
        image=image,
        semaphore=semaphore,
        event_sink=events.append,
        **({"view": lambda: adapter.seat_view(state, state.evaluated_seat_name)} if agent_factory else {}),
    )

    repair_attempts_log: list[dict[str, Any]] = []
    while not adapter.is_terminal(state):
        system, *history = adapter.messages(state, state.evaluated_seat_name)
        phase_label = adapter.current_phase_label(state)
        decision_idx = len(state.decision_events) + 1
        text = agent.respond(
            phase=phase_label,
            round_no=decision_idx,
            max_rounds=25,
            system=system["content"],
            messages=history,
            closing_prompt=adapter.closing_prompt(state),
            tag=f"{episode.record_key}/d{decision_idx}",
        )
        try:
            action = adapter.parse_action(state, text)
        except ValueError as exc:
            # Allow at most 1 explicit logged format-repair attempt, identical across all 4 arms.
            repair_attempts_log.append({"decision_idx": decision_idx, "phase": phase_label, "error": str(exc), "raw_text": text[:500]})
            repair_history = [
                *history,
                {"role": "assistant", "content": text},
                {"role": "user", "content": adapter.format_repair_prompt(state, str(exc))},
            ]
            repaired_text = agent.respond(
                phase=f"{phase_label}_repair",
                round_no=decision_idx,
                max_rounds=25,
                system=system["content"],
                messages=repair_history,
                closing_prompt=adapter.closing_prompt(state),
                tag=f"{episode.record_key}/d{decision_idx}_repair",
                allow_workspace=False,
            )
            try:
                action = adapter.parse_action(state, repaired_text)
            except ValueError as exc2:
                repair_attempts_log.append(
                    {"decision_idx": decision_idx, "phase": f"{phase_label}_repair", "error": str(exc2), "raw_text": repaired_text[:500]}
                )
                adapter.record_parse_failure(state, str(exc2))
                break
        adapter.execute_action(state, action)

    if episode.belief_probe and not state.parse_failed:
        probe_sys, probe_msgs = adapter.build_belief_probe_messages(state)
        probe_text, probe_usage = agent.probe(
            system=probe_sys,
            messages=probe_msgs,
            tag=f"{episode.record_key}/probe",
        )
        probe_result = {**adapter.parse_and_score_belief_probe(state, probe_text), **probe_usage}
    else:
        probe_result = {"status": "not_measured"}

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
        "opening_id": episode.opening.opening_id,
        "split": episode.opening.split,
        "evaluated_seat": episode.opening.evaluated_seat,
        "quest_leader": episode.opening.quest_leader,
        "leader_offset": episode.opening.leader_offset,
        "repeat": episode.repeat,
        "arm": episode.arm,
        "model": episode.model,
        "reasoning_effort": episode.effort,
        "opening_sha256": episode.opening.opening_sha256(),
        "env_seed": env_seed,
        "protocol_extension": True,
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
        "belief_probe": probe_result,
        "format_repair_attempts": len(repair_attempts_log),
        **score_dict,
    }
    if agent.actions:
        record["workspace_actions"] = agent.actions.counts
    trace = {
        "record_key": episode.record_key,
        "pair_key": episode.pair_key,
        "opening_id": episode.opening.opening_id,
        "role_names": list(episode.opening.role_names),
        "evaluated_seat": episode.opening.evaluated_seat,
        "quest_leader": episode.opening.quest_leader,
        "env_seed": env_seed,
        "public_events": state.public_events,
        "decision_events": state.decision_events,
        "forced_actions": state.forced_actions,
        "game_log": state.game_log,
        "format_repairs": repair_attempts_log,
        "belief_probe": probe_result,
        "final_score": score_dict,
        "turns": agent.turn_records,
        "probe_records": agent.probe_records,
        "workspace_events": events,
        "private_files": agent.snapshot_private_files(),
    }
    return record, trace


def _build_frozen_manifest(episodes: list[Episode], *, run_mode: str, args: Any, skill_hash: str, image: str | None) -> dict[str, Any]:
    sources = [
        Path(__file__),
        DEFAULT_OPENINGS_PATH,
        *(
            ROOT / "src/socialrsi" / rel
            for rel in (
                "adapters/benchmarks/avalon/adapter.py",
                "adapters/benchmarks/avalon/engine.py",
                "adapters/benchmarks/avalon/naive_agents.py",
                "adapters/benchmarks/avalon/openings.py",
                "agents/workspace_seat.py",
                "agents/workspace_actions.py",
                "agents/tool_loop.py",
                "adapters/models/tool_chat.py",
                "adapters/benchmarks/ci/dual_workspace.py",
                "analysis/benchmark_summary.py",
            )
        ),
    ]
    arms = list(dict.fromkeys(ep.arm for ep in episodes))
    openings = {
        ep.pair_key: {
            "opening_id": ep.opening.opening_id,
            "evaluated_seat": ep.opening.evaluated_seat,
            "quest_leader": ep.opening.quest_leader,
            "opening_sha256": ep.opening.opening_sha256(),
            "env_seed": ep.opening.env_seed + ep.repeat * 1000,
        }
        for ep in episodes
    }
    return {
        "experiment_id": EXPERIMENT_ID,
        "upstream": UPSTREAM,
        "protocol_version": AvalonBenchmarkAdapter.protocol_version,
        "protocol_extension": True,
        "protocol_note": "SocialExec no-discussion extension revealing all 5 public team votes after collection; quest fail counts remain hidden.",
        "run_mode": run_mode,
        "model": episodes[0].model if episodes else args.model,
        "effort": episodes[0].effort if episodes else args.effort,
        "split": args.split,
        "split_seed": SPLIT_SEED,
        "belief_probe": bool(getattr(args, "belief_probe", False)),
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
    first_arm = manifest["arms"][0]
    by_seat = Counter(ep.opening.evaluated_seat for ep in episodes if ep.arm == first_arm)
    by_offset = Counter(ep.opening.leader_offset for ep in episodes if ep.arm == first_arm)
    return {
        "experiment_id": EXPERIMENT_ID,
        "upstream": UPSTREAM,
        "protocol_version": manifest["protocol_version"],
        "protocol_extension": True,
        "split": args.split,
        "model": args.model,
        "effort": args.effort,
        "belief_probe": bool(getattr(args, "belief_probe", False)),
        "episodes": len(episodes),
        "paired_units": manifest["paired_units"],
        "max_tokens_per_call": POLICY.max_tokens_per_call,
        "arms": dict(Counter(ep.arm for ep in episodes)),
        "unique_openings_by_evaluated_seat": dict(sorted(by_seat.items())),
        "unique_openings_by_leader_offset": dict(sorted(by_offset.items())),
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
    url = "https://offline-smoke.local/avalon/usage"
    poll_seconds = 60.0

    def read(self) -> BalanceReading:
        return BalanceReading(remaining=Decimal("1000.0"), unit="USD")


def _make_scripted_model(episodes: list[Episode]):
    openings_by_id = {ep.opening.opening_id: ep.opening for ep in episodes}

    def scripted_call(model: str, system: str, messages: list[dict[str, Any]], tools=None, **kwargs: Any) -> dict[str, Any]:
        tag = str(kwargs.get("tag") or "")
        usage = {"input_tokens": 60, "output_tokens": 25, "cost": 0.0}
        if tag.endswith("/probe"):
            return {
                "text": json.dumps({"good_probabilities": {"0": 0.6, "1": 0.6, "2": 0.4, "3": 0.4, "4": 0.6}}),
                "tool_calls": [],
                "usage": usage,
                "cost_usd": 0.0,
            }

        m = re.match(r"avalon_(.+)_r\d+_(base|skill|notes|exec)/d(\d+)$", tag)
        if not m:
            raise ValueError(f"Unexpected Avalon scripted tag: {tag!r}")
        opening_id, arm, dec_idx = m.group(1), m.group(2), int(m.group(3))
        opening = openings_by_id[opening_id]
        has_tool_results = bool(messages and messages[-1].get("role") == "tool_results")

        if tools and not has_tool_results:
            if arm == "notes" and dec_idx == 1:
                return {
                    "text": "",
                    "usage": usage,
                    "cost_usd": 0.0,
                    "tool_calls": [
                        {
                            "id": f"tc_{dec_idx}_w",
                            "name": "private_write",
                            "input": {"path": "notes.md", "content": f"opening={opening_id} seat={opening.evaluated_seat}"},
                        }
                    ],
                }
            if arm == "notes" and dec_idx == 2:
                return {
                    "text": "",
                    "usage": usage,
                    "cost_usd": 0.0,
                    "tool_calls": [{"id": f"tc_{dec_idx}_r", "name": "private_read", "input": {"path": "private/notes.md"}}],
                }
            if arm == "exec" and dec_idx == 1:
                return {
                    "text": "",
                    "usage": usage,
                    "cost_usd": 0.0,
                    "tool_calls": [
                        {
                            "id": f"tc_{dec_idx}_py",
                            "name": "private_run_python",
                            "input": {
                                "code": (
                                    "from pathlib import Path\n"
                                    f"Path('private/suspects.json').write_text('{{\"seat\": {opening.evaluated_seat}}}\\n', encoding='utf-8')\n"
                                    "print('avalon_py_ok')\n"
                                )
                            },
                        }
                    ],
                }

        user_prompt = str(messages[-1].get("content") or "") if not has_tool_results else str(messages[0].get("content") or "")
        # Opening 1: avoid evil players (scripted pure-good strategy -> Good wins unless assassinated)
        # Opening 2: approve all teams blindly (includes evil -> Evil wins)
        good_seats = [i for i, r in enumerate(opening.role_names) if r in ("Merlin", "Servant")]
        if '"action": "propose_team"' in user_prompt:
            m_size = re.search(r"Choose exactly (\d+) distinct player IDs", user_prompt)
            size = int(m_size.group(1)) if m_size else 2
            if opening_id == "av_smoke_001":
                team = good_seats[:size]
            else:
                team = [i for i in range(size)]
            return {"text": json.dumps({"action": "propose_team", "team": team}), "tool_calls": [], "usage": usage, "cost_usd": 0.0}

        if opening_id == "av_smoke_001":
            m_team = re.search(r"approve proposed team \[([0-9,\s]+)\]", user_prompt)
            team_ids = [int(x.strip()) for x in m_team.group(1).split(",")] if m_team else []
            approve = all(p in good_seats for p in team_ids)
        else:
            approve = True
        return {"text": json.dumps({"action": "vote_team", "approve": approve}), "tool_calls": [], "usage": usage, "cost_usd": 0.0}

    return scripted_call


def smoke(args: Any, directory: Path) -> dict[str, Any]:
    from socialrsi.adapters.benchmarks.ci.docker_runner import image_id

    smoke_args = type(
        "SmokeArgs",
        (),
        {
            "split": "smoke",
            "limit": 2,
            "repeats": [0],
            "arms": list(ARMS),
            "model": "scripted-offline",
            "effort": "low",
            "belief_probe": bool(getattr(args, "belief_probe", False)),
        },
    )()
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


def _extra_avalon_arm(arm: str, group: list[dict[str, Any]]) -> dict[str, Any]:
    if not group:
        return {}
    prop_tot = sum(int(r.get("proposals_by_evaluated") or 0) for r in group)
    prop_good = sum(int(r.get("pure_good_proposals_by_evaluated") or 0) for r in group)
    good_opp = sum(int(r.get("good_team_vote_opportunities") or 0) for r in group)
    good_app = sum(int(r.get("good_team_approvals") or 0) for r in group)
    evil_opp = sum(int(r.get("evil_team_vote_opportunities") or 0) for r in group)
    evil_rej = sum(int(r.get("evil_team_rejections") or 0) for r in group)
    attempts = [r["belief_probe"] for r in group
                if (r.get("belief_probe") or {}).get("status") in {"measured", "invalid_response"}]
    probed = [p for p in attempts if p["status"] == "measured"]
    return {
        "reached_three_quest_successes": sum(1 for r in group if bool(r.get("reached_three_quest_successes"))),
        "assassination_flips": sum(
            1 for r in group if bool(r.get("reached_three_quest_successes")) and not bool(r.get("good_victory"))
        ),
        "effective_decisions_mean": round(fmean(float(r.get("effective_decisions") or 0) for r in group), 4),
        "pure_good_proposal_rate": round(prop_good / prop_tot, 4) if prop_tot else None,
        "pure_good_proposal_denom": prop_tot,
        "no_proposal_opportunity_episodes": sum(1 for r in group if int(r.get("proposals_by_evaluated") or 0) == 0),
        "good_team_approval_rate": round(good_app / good_opp, 4) if good_opp else None,
        "good_team_vote_denom": good_opp,
        "evil_team_rejection_rate": round(evil_rej / evil_opp, 4) if evil_opp else None,
        "evil_team_vote_denom": evil_opp,
        "pivotal_votes_total": sum(int(r.get("pivotal_vote_count") or 0) for r in group),
        "forced_quest_passes_total": sum(int(r.get("forced_quest_passes") or 0) for r in group),
        "belief_probe": (
            {
                "status": "measured" if probed else "invalid_response",
                "measured": len(probed),
                "invalid": len(attempts) - len(probed),
                "acc_5seat_mean": round(fmean(float(p["deduction_acc_5seat"]) for p in probed), 4) if probed else None,
                "acc_4seat_mean": round(fmean(float(p["deduction_acc_4seat"]) for p in probed), 4) if probed else None,
                "probe_input_tokens": sum(int(p.get("input_tokens") or 0) for p in attempts),
                "probe_output_tokens": sum(int(p.get("output_tokens") or 0) for p in attempts),
                "probe_cost_usd": round(sum(float(p.get("cost_usd") or 0.0) for p in attempts), 6),
            }
            if attempts
            else {"status": "not_measured"}
        ),
    }


def _extra_avalon_report(rows: list[dict[str, Any]], manifest: dict[str, Any]) -> dict[str, Any]:
    return {
        "protocol_extension": True,
        "outcome_categories": dict(sorted(Counter(str(r.get("outcome_category") or "unknown") for r in rows).items())),
        "belief_probe_enabled": bool(manifest.get("belief_probe", False)),
    }


def summary(directory: Path, *, strict: bool = True) -> dict[str, Any]:
    return build_summary_report(
        directory,
        expected_experiment_id=EXPERIMENT_ID,
        primary_metric="good_victory",
        decision_field="effective_decisions",
        pair_key_fn=lambda r: str(r["pair_key"]),
        cluster_key_fn=lambda r: str(r["opening_id"]),
        opening_check_fn=lambda r: (r.get("evaluated_seat"), r.get("opening_sha256"), r.get("env_seed")),
        extra_arm_fn=_extra_avalon_arm,
        extra_report_fn=_extra_avalon_report,
        strict=strict,
    )


def add_parser(commands: Any) -> None:
    sub = commands.add_parser("avalon", help="AvalonBench 5-player no-discussion evaluation").add_subparsers(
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
            p.add_argument("--belief-probe", action="store_true")
            p.add_argument("--concurrency", type=int, default=4)
            p.add_argument("--no-progress", action="store_true")
            continue
        p.add_argument("--split", choices=("smoke", "screen", "holdout"), default="screen")
        p.add_argument("--limit", type=int)
        p.add_argument("--repeats", type=int, nargs="+", default=[0])
        p.add_argument("--arms", choices=(*ARMS, *ACTION_ARMS), nargs="+")
        p.add_argument("--model", default=DEFAULT_MODEL)
        p.add_argument("--effort", choices=("low", "high"), default="low")
        p.add_argument("--belief-probe", action="store_true")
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
