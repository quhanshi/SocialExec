"""Shared planning, preview, execution, resume, and pause suite for the 5 Social-ToM benchmarks."""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import subprocess
import threading
import time
from typing import Any, Callable

from socialrsi import env
from socialrsi.agents.social_tom.baseline_specs import BASELINES, LOCAL_METHODS, PYTHON_METHODS, FrozenProgram
from socialrsi.agents.social_tom.local_baselines import player_seed
from socialrsi.adapters.models.config import DEFAULT_MODEL, resolve_role_credentials
from socialrsi.agents.social_tom import (
    METHOD_ADAPTATION_NOTES,
    ReviewOptions,
    WORKSPACE_METHODS,
    SOCIAL_TOM_BUDGET_POLICY,
    build_social_tom_agent,
    method_alias,
    resolve_method_id,
)
from socialrsi.agents.social_tom.methods import (
    DOMAIN_METHODS, METHOD_DOMAIN_TOOLS, METHOD_PREPARE, METHOD_SOCIALEXEC, METHOD_TEXT_BASE,
    METHOD_THINK_ONCE, POLICY_METHODS, SOFT_OUTPUT_TARGETS, UNIFIED_METHODS, FEEDBACK_OPTIONS, V4_METHODS,
    TEXT_VARIANTS, TRIAL_METHODS, PARALLEL_METHODS, LEAN_METHODS, REUSE_METHODS, COMPARISON_METHODS, METHOD_SOCIALEXEC_V46,
)
from socialrsi.agents.social_tom.policy import POLICY_TOOL, TRIAL_POLICY_TOOL
from socialrsi.agents.social_tom.workspace_c import workspace_episode_metrics, workspace_options
from socialrsi.analysis.social_tom_summary import summarize_social_tom_run
from socialrsi.core.models import BudgetPolicy
from socialrsi.env import load_max_output_tokens
from socialrsi.experiments.resources import ROOT, sha256_file
from socialrsi.experiments.social_tom_checkpoint import EpisodeCheckpoint
from socialrsi.runtime.accounting import ACTIVE_REQUEST, decision_scope, load_prices
from socialrsi.runtime.billing import BalanceReading, load_billing
from socialrsi.runtime.storage import ResultWriteError, save_snapshot
from socialrsi.workspace.initial import FILES, TEMPLATE, InitialWorkspace
from socialrsi.workspace import linux_sandbox
from socialrsi.workspace.shell import ShellWorkspace


def ToolChat(credentials):
    """Retain the injectable client factory without loading the SDK for offline commands."""
    from socialrsi.adapters.models.tool_chat import ToolChat as Client

    return Client(credentials)


def execute_batch(*args, **kwargs):
    """Import the runtime scheduler and monitor only when executing a batch."""
    from socialrsi.runtime.controller import execute_batch as run

    return run(*args, **kwargs)


def _docker_image_id(image: str) -> str | None:
    try:
        res = subprocess.run(
            ["docker", "image", "inspect", image, "--format", "{{.Id}}"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    except Exception:
        pass
    return None


class OfflineSmokeBilling:
    """Local BalanceProvider for offline scripted tests and zero-inference policy runs."""

    def __init__(self, remaining: str = "1000.00") -> None:
        self.remaining = Decimal(remaining)
        self.url = "https://offline.smoke.local/v1/usage"
        self.poll_seconds = 5
        self.source_id = "offline_smoke"

    def read(self) -> BalanceReading:
        return BalanceReading(remaining=self.remaining, unit="USD", quota=self.remaining, mode="offline_smoke")


@dataclass(frozen=True)
class SocialTomEpisode:
    """Unified immutable episode unit with strict pairing key and result key."""

    benchmark: str
    protocol_version: str
    split: str
    item_id: str
    cluster_key: str
    evaluated_seat: str
    other_roles: str
    env_seed: int
    repeat: int
    arm: str
    arm_alias: str
    model: str
    effort: str
    run_mode: str
    opening_sha256: str
    item_payload: dict[str, Any]
    smoke_probe_bash: bool = False
    budget_policy: BudgetPolicy = SOCIAL_TOM_BUDGET_POLICY
    program: FrozenProgram | None = None
    initial_workspace: InitialWorkspace | None = None

    @property
    def pair_key(self) -> str:
        return (
            f"{self.benchmark}::{self.protocol_version}::{self.item_id}::"
            f"{self.evaluated_seat}::{self.other_roles}::s{self.env_seed}::r{self.repeat}"
        )

    @property
    def record_key(self) -> str:
        return f"{self.pair_key}::{self.arm}"

    @property
    def scenario(self) -> str:
        return self.item_id

    @property
    def reasoning_effort(self) -> str:
        return self.effort

    def manifest_entry(self) -> dict[str, Any]:
        return {
            "record_key": self.record_key,
            "pair_key": self.pair_key,
            "cluster_key": self.cluster_key,
            "benchmark": self.benchmark,
            "protocol_version": self.protocol_version,
            "split": self.split,
            "item_id": self.item_id,
            "evaluated_seat": self.evaluated_seat,
            "other_roles": self.other_roles,
            "env_seed": self.env_seed,
            "repeat": self.repeat,
            "arm": self.arm,
            "arm_alias": self.arm_alias,
            **({"program_sha256": self.program.sha256} if self.program is not None else {}),
            **({"initial_workspace_sha256": self.initial_workspace.sha256} if self.initial_workspace else {}),
            **({"model_free": True} if self.arm in LOCAL_METHODS else {}),
            "model": self.model,
            "reasoning_effort": self.effort,
            "run_mode": self.run_mode,
            "opening_sha256": self.opening_sha256,
            "smoke_probe_bash": self.smoke_probe_bash,
        }


def selected_items(items, requested, limit, key):
    """Select diagnostic boards/decks within the specified frozen split only."""
    if not requested:
        return items
    if limit is not None or len(set(requested)) != len(requested):
        raise ValueError("Use distinct --items without --limit")
    selected = [item for item in items if key(item) in requested]
    missing = set(requested) - {key(item) for item in selected}
    if missing:
        raise ValueError(f"Items outside selected split: {sorted(missing)}")
    return selected


def build_counterbalanced_episodes(
    *,
    benchmark: str,
    protocol_version: str,
    split: str,
    unit_specs: list[dict[str, Any]],
    arms: tuple[str, ...],
    model: str,
    effort: str,
    run_mode: str,
    smoke_probe_bash: bool = False,
    program_path: Path | None = None,
    initial_workspace_path: Path | None = None,
) -> list[SocialTomEpisode]:
    """Generate paired episodes with cyclic counterbalanced arm ordering."""
    resolved_arms = tuple(resolve_method_id(a, benchmark=benchmark) for a in arms)
    if ("frozen_policy" in resolved_arms) != bool(program_path):
        raise ValueError("Use --arms Frozen together with --program <policy.json>")
    program = FrozenProgram.read(program_path, benchmark) if program_path else None
    if initial_workspace_path and METHOD_SOCIALEXEC not in resolved_arms:
        raise ValueError("--initial-workspace requires a SocialExec arm")
    initial = InitialWorkspace.read(initial_workspace_path, benchmark) if initial_workspace_path else None
    if all(a in LOCAL_METHODS for a in resolved_arms):
        run_mode = "offline_policy"
    if ({METHOD_THINK_ONCE, METHOD_PREPARE}.intersection(resolved_arms)
            and not run_mode.startswith("offline_") and "deepseek" not in model.lower()):
        raise ValueError("G and P require a DeepSeek model with the thinking switch. Use F for other models.")
    if len(set(resolved_arms)) != len(resolved_arms):
        raise ValueError(f"Duplicate methods in {arms!r}")
    if smoke_probe_bash and split != "smoke" and not run_mode.startswith("offline_"):
        raise ValueError("--smoke-probe-bash is only available in a development smoke")
    episodes: list[SocialTomEpisode] = []
    policy = replace(SOCIAL_TOM_BUDGET_POLICY, max_tokens_per_call=load_max_output_tokens())
    for idx, spec in enumerate(unit_specs):
        offset = idx % len(resolved_arms)
        ordered = resolved_arms[offset:] + resolved_arms[:offset]
        for arm in ordered:
            episodes.append(
                SocialTomEpisode(
                    benchmark=benchmark,
                    protocol_version=protocol_version,
                    split=split,
                    item_id=str(spec["item_id"]),
                    cluster_key=str(spec["cluster_key"]),
                    evaluated_seat=str(spec["evaluated_seat"]),
                    other_roles=str(spec["other_roles"]),
                    env_seed=int(spec.get("env_seed", 0)),
                    repeat=int(spec.get("repeat", 0)),
                    arm=arm,
                    arm_alias=method_alias(arm),
                    model=model,
                    effort=effort,
                    run_mode=run_mode,
                    opening_sha256=str(spec["opening_sha256"]),
                    item_payload=dict(spec.get("payload") or {}),
                    budget_policy=policy,
                    program=program if arm == "frozen_policy" else None,
                    initial_workspace=initial if arm == METHOD_SOCIALEXEC else None,
                    smoke_probe_bash=bool(smoke_probe_bash and arm in WORKSPACE_METHODS),
                )
            )
    return episodes


def build_frozen_manifest(
    *,
    experiment_id: str,
    benchmark: str,
    protocol_version: str,
    upstream_meta: dict[str, Any],
    episodes: list[SocialTomEpisode],
    source_files: list[Path],
    h_prediction_schema: dict[str, Any],
    extra_meta: dict[str, Any] | None = None,
    docker_image: str = "socialexec-ci:py312",
) -> dict[str, Any]:
    """Freeze exact code, dataset, protocol, budget, method, and pairing manifest."""
    arms = sorted({ep.arm for ep in episodes}, key=lambda a: [ep.arm for ep in episodes].index(a))
    needs_guest = any(a in WORKSPACE_METHODS or a in PYTHON_METHODS for a in arms)
    if needs_guest and linux_sandbox.enabled():
        # Keep the frozen manifest slots for readers of earlier run directories.
        shell = any(a in WORKSPACE_METHODS for a in arms)
        docker_image = "linux-bubblewrap" if shell else "linux-python"
        img_id = linux_sandbox.identity(shell=shell)
    else:
        img_id = _docker_image_id(docker_image) if needs_guest else None
    # Changes to the shared methods, prompts or feedback logic must also prevent mixed resumes.
    src = ROOT / "src" / "socialrsi"
    source_files = [*source_files, Path(__file__), src / "experiments" / "social_tom_checkpoint.py",
                    src / "agents" / "tool_loop.py",
                    src / "runtime" / "transport.py", src / "runtime" / "streaming.py",
                    src / "runtime" / "controller.py", src / "runtime" / "scheduler.py",
                    src / "runtime" / "billing.py", src / "runtime" / "storage.py",
                    src / "runtime" / "accounting.py",
                    src / "adapters" / "models" / "tool_chat.py",
                    src / "workspace" / "shell.py", src / "workspace" / "shell_backend.py",
                    src / "workspace" / "sandbox.py",
                    *sorted((src / "agents" / "social_tom").glob("*.py")),
                    *sorted((src / "adapters" / "benchmarks" / benchmark).glob("*.py"))]
    if "smartbot_hanabi" in arms:
        from socialrsi.adapters.benchmarks.hanabi.smartbot import BINARY, SOURCE
        source_files.extend([BINARY, *SOURCE.glob("*")])
    if PYTHON_METHODS.intersection(arms):
        source_files.extend([src / "workspace" / "action_bridge.py", src / "core" / "models.py"])
    if "r18_script" in arms:
        from socialrsi.workspace import domain
        source_files.extend(sorted((src / "agents" / "social_tom" / "deliberation").glob("*.py")))
        source_files.extend([src / "workspace" / "ct_offers.py", src / "workspace" / "domain.py", domain.POOL_SOURCE])
    if any(a in UNIFIED_METHODS for a in arms):
        source_files.append(src / "workspace" / "unified.py")
    if any(a in FEEDBACK_OPTIONS for a in arms):
        source_files.append(src / "workspace" / "feedback.py")
    if any(a in V4_METHODS for a in arms):
        source_files.extend((src / "workspace" / "rules.py", src / "workspace" / "shell_lib" / "w" / "rules.py",
                             src / "workspace" / "shell_lib" / "w" / "__main__.py"))
    if any(a in PARALLEL_METHODS for a in arms):
        source_files.extend((src / "workspace" / "parallel.py", src / "workspace" / "shell_lib" / "w" / "trial.py"))
    if any(a in LEAN_METHODS for a in arms):
        source_files.extend((src / "workspace" / "lean.py", src / "workspace" / "shell_lib" / "w" / "order.py"))
    if any(a in REUSE_METHODS for a in arms):
        source_files.append(src / "workspace" / "shell_lib" / "w" / "reuse.py")
    if any(a in COMPARISON_METHODS for a in arms):
        source_files.extend((src / "workspace" / "branches.py",
                             src / "workspace" / "shell_lib" / "w" / "branches.py"))
    initial_manifest = {}
    if any(e.initial_workspace for e in episodes):
        initial = next(e.initial_workspace for e in episodes if e.initial_workspace)
        initial.checkout(benchmark)
        if any(e.initial_workspace != (initial if e.arm == METHOD_SOCIALEXEC else None) for e in episodes):
            raise ValueError("Mixed or misassigned SocialExec initial workspaces")
        initial_manifest["initial_workspace_sha256"] = initial.sha256
        source_files.extend([src / "workspace" / "initial.py", *(TEMPLATE / f for f in FILES)])
    if METHOD_SOCIALEXEC_V46 in arms:
        from socialrsi.workspace import domain
        source_files.extend((src / "workspace" / "ct_offers.py", src / "workspace" / "domain.py", domain.POOL_SOURCE))
    domain_manifest = {}
    domain_tasks = {e.benchmark for e in episodes if e.arm in DOMAIN_METHODS}
    if domain_tasks:
        from socialrsi.workspace import domain
        source_files.extend((src / "workspace" / "domain.py", domain.POOL_SOURCE))
        domain_manifest["domain_tools"] = {
            "protocol": domain.PROTOCOL, "arms": [a for a in arms if a in DOMAIN_METHODS],
            "tools": {b: domain.tool_for(b, {"rank_base": 1}) for b in sorted(domain_tasks)},
        }
    hashes = {
        str(p.relative_to(ROOT).as_posix() if p.is_relative_to(ROOT) else p.as_posix()): sha256_file(p)
        for p in sorted(set(source_files))
        if p.is_file()
    }
    workspaces = {
        a: ShellWorkspace(episode="manifest_probe", seat="seat", **workspace_options(a)).manifest()
        for a in arms if a in WORKSPACE_METHODS
    }
    for arm in workspaces:
        if arm in POLICY_METHODS:
            workspaces[arm]["policy_tool"] = TRIAL_POLICY_TOOL if arm in TRIAL_METHODS else POLICY_TOOL
    pair_keys = list(dict.fromkeys(ep.pair_key for ep in episodes))
    policy = episodes[0].budget_policy if episodes else SOCIAL_TOM_BUDGET_POLICY
    if any(ep.budget_policy != policy for ep in episodes):
        raise ValueError("All episodes in a batch must share the same budget policy.")
    return {
        "experiment_id": experiment_id,
        "benchmark": benchmark,
        "protocol_version": protocol_version,
        "upstream": upstream_meta,
        "run_mode": episodes[0].run_mode if episodes else "unknown",
        "model": episodes[0].model if episodes else DEFAULT_MODEL,
        "effort": episodes[0].effort if episodes else "low",
        "split": episodes[0].split if episodes else "unknown",
        "arms": arms,
        "method_notes": {arm: METHOD_ADAPTATION_NOTES.get(arm, {}) for arm in arms},
        **initial_manifest,
        **({"frozen_program_sha256": next(e.program.sha256 for e in episodes if e.program is not None)}
           if "frozen_policy" in arms else {}),
        "budget": {
            "protocol_version": policy.protocol_version,
            "max_private_steps_per_turn": policy.max_private_steps_per_turn,
            "max_model_calls_per_turn": policy.max_model_calls_per_turn,
            "max_tool_calls_per_turn": policy.max_tool_calls_per_turn,
            "max_subcalls_per_turn": policy.max_subcalls_per_turn,
            "max_tokens_per_call": policy.max_tokens_per_call,
            "max_total_tokens_per_turn": policy.max_total_tokens_per_turn,
        },
        "shell_workspace": workspaces.get("socialexec_bash_w", next(iter(workspaces.values()), None)),
        "shell_workspaces": workspaces,
        **domain_manifest,
        "soft_output_targets": {a: SOFT_OUTPUT_TARGETS[a] for a in workspaces if a in SOFT_OUTPUT_TARGETS},
        "workspace_effort": {
            a: ({"initial": "none", "preparation_batches": 1, "final": "configured"} if a == METHOD_PREPARE
                else {"initial": "configured", "after_tool": "none" if a == METHOD_THINK_ONCE else "configured"})
            for a in workspaces
        },
        "docker_image": docker_image if needs_guest else None,
        "docker_image_id": img_id,
        "h_prediction_schema": h_prediction_schema,
        "episodes": len(episodes),
        "paired_units": len(pair_keys),
        "keys": [ep.record_key for ep in episodes],
        "tasks": [ep.manifest_entry() for ep in episodes],
        "hashes": hashes,
        "extra": extra_meta or {},
    }


def scripted_policy_probe(usage: dict, body: str) -> dict:
    """Offline only. Submit a rule once and verify recorded replays on later turns."""
    return {"text": "", "usage": usage, "cost_usd": 0.0, "finish_reason": "tool_calls",
            "tool_calls": [{"id": "policy_probe", "name": "policy", "input": {"python": body}}]}


def scripted_domain_probe(usage, tools):
    """Offline smoke only. Exercise exactly the capabilities of this control."""
    calls = [{"id": "domain_probe", "name": "domain", "input": {}}]
    if any(t["name"] == "bash" for t in tools):
        calls.append({"id": "workspace_probe", "name": "bash",
                      "input": {"command": "python -c 'from w import moves; print(len(moves))'"}})
    return {"text": "", "usage": usage, "cost_usd": 0.0, "finish_reason": "tool_calls", "tool_calls": calls}


def scripted_workspace_probe(system: str) -> str:
    """Offline smoke only. Exercise each workspace using its advertised interface."""
    if "from w.trials import" in system:
        return """python - <<'PY'
from w.trials import c, moves, trials
assert len(trials) == c['round'] - 1
assert all(before["seat"] == c["seat"] and replies for before, replies in trials)
print(c["round"], len(moves), len(trials))
PY"""
    if "from w.game import" in system:
        lines = ["from w.game import c, moves, new_moves",
                 "assert new_moves == moves[c['new_from']:]",
                 "print(c['round'], len(moves), len(new_moves))"]
        if "from w.decision import" in system:
            lines += ["from w.decision import evaluate, regret",
                      "rows = evaluate([{'n': 2}], {'s': 3}, lambda a, s: a['n'] + s)",
                      "assert rows[0][1]['s'] == 5 and regret(rows)[0][1] == 0"]
        return "if [ ! -f probe.py ]; then\ncat >probe.py <<'PY'\n" + "\n".join(lines) + "\nPY\nfi\npython probe.py"
    if "lib/w" not in system:
        return """python -c 'import json; print(json.load(open("context.json"))["round"])'"""
    return """python -c 'from w import context; print(context["round"])'"""


def play_social_tom_episode(
    *,
    episode: SocialTomEpisode,
    adapter_factory: Callable[[SocialTomEpisode], Any],
    call_model: Any,
    partner_controller_factory: Callable[[SocialTomEpisode, Any], Any],
    semaphore: Any = None,
    docker_image: str = "socialexec-ci:py312",
    run_dir: Path | None = None,
    resume_on_budget_stop: bool = False,
    control_revision: int | None = None,
    review_options: ReviewOptions | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run one complete episode in true causal order across evaluated and partner seats."""
    started = time.monotonic()
    adapter = adapter_factory(episode)
    scenario_payload = {
        **episode.item_payload,
        "item_id": episode.item_id,
        "evaluated_seat": episode.evaluated_seat,
        "other_roles": episode.other_roles,
        "protocol_version": episode.protocol_version,
    }
    partner_ctrl = partner_controller_factory(episode, call_model)
    agent = build_social_tom_agent(
        method_id=episode.arm,
        benchmark=episode.benchmark,
        episode_key=episode.record_key,
        seat_name=episode.evaluated_seat,
        call_model=call_model,
        model=episode.model,
        reasoning_effort=episode.effort,
        docker_image=docker_image,
        semaphore=semaphore,
        smoke_probe_bash=episode.smoke_probe_bash,
        budget_policy=episode.budget_policy,
        control_revision=control_revision,
        review_options=review_options,
        actor_seed=player_seed(episode.benchmark, episode.item_id, episode.evaluated_seat, episode.repeat),
        program=episode.program,
        **({"initial_workspace": episode.initial_workspace} if episode.initial_workspace else {}),
    )

    # Local HLE ports and frozen actors consume the original zero-based observation.
    if getattr(adapter, "face_values", False):
        from socialrsi.agents.social_tom.local_baselines import LocalAgent
        if isinstance(agent, LocalAgent):
            adapter.face_values = False
    try:
        state = adapter.initialize(scenario_payload, seed=episode.env_seed)
    except BaseException:
        if hasattr(agent, "close"):
            agent.close()
        raise
    observe = getattr(agent, "observe_move", None)
    checkpoint = (EpisodeCheckpoint.for_live(run_dir, episode, agent, partner_ctrl)
                  if resume_on_budget_stop else None)
    terminal_feedback = []

    try:
        turn_traces = checkpoint.restore(adapter, state, agent) if checkpoint else []
        decision_idx = len(turn_traces)
        while not adapter.is_terminal(state):
            actor = adapter.current_actor(state)
            if actor is None:
                break
            if actor != episode.evaluated_seat:
                if observe:
                    before = adapter.seat_view(state, episode.evaluated_seat).extra_visible
                adapter.advance_non_evaluated(state, partner_ctrl)
                if observe and not adapter.is_terminal(state):
                    observe(before, adapter.seat_view(state, episode.evaluated_seat).extra_visible)
                continue

            decision_idx += 1
            view = adapter.seat_view(state, actor)
            decision_start = time.monotonic()
            boundary = checkpoint.boundary(agent, state, turn_traces, started) if checkpoint else nullcontext()
            with boundary, decision_scope(decision_idx, view.round_no):
                res = agent.decide_turn(
                    adapter=adapter,
                    state=state,
                    seat_name=actor,
                    turn_idx=decision_idx,
                    tag_prefix=episode.record_key,
                )

            scope = ACTIVE_REQUEST.get()
            turn_traces.append({
                **({"request_attempt_id": scope.attempt_id} if scope is not None else {}),
                "turn_idx": decision_idx,
                "decision_elapsed_s": round(time.monotonic() - decision_start, 4),
                "seat_name": actor,
                "round_no": view.round_no,
                "visible_evidence_summary": json.dumps(view.extra_visible, ensure_ascii=False)[:600],
                "error_category": res.error_category,
                "error_msg": res.error_msg,
                "repair_attempted": res.repair_attempted,
                "used_fallback": res.used_fallback,
                "budget": res.budget,
                "call_records": res.call_records,
                "audit": res.audit,
            })

            if res.action is None:
                if hasattr(adapter, "record_parse_failure"):
                    adapter.record_parse_failure(state, actor, res.error_msg or res.error_category)
                break
            adapter.execute_action(state, res.action)
            if observe and not adapter.is_terminal(state):
                observe(view.extra_visible, adapter.seat_view(state, actor).extra_visible)
            if checkpoint:
                checkpoint.commit(res.action)
        # A terminal reply is evidence, but cannot influence a decision already taken.
        # Keep this separate from pre-decision updates. Never request a fictitious extra turn.
        if hasattr(agent, "hyp_module") and turn_traces:
            terminal_feedback, _ = agent.hyp_module.evaluate_pending(
                adapter=adapter, state=state, seat_name=episode.evaluated_seat, turn_idx=decision_idx,
            )
            turn_traces[-1]["audit"]["terminal_feedback_updates"] = terminal_feedback
    finally:
        try:
            if hasattr(agent, "close"):
                agent.close()
        finally:
            if hasattr(adapter, "close_state"):
                adapter.close_state(state)

    raw_score = adapter.score(state)
    # Recovered turns retain their original logical cost. Only new physical
    # requests go into the journal, including any abandoned partial decision.
    def total(key):
        return sum(int(t["budget"].get(key) or 0) for t in turn_traces)

    total_input, total_output = total("input_tokens"), total("output_tokens")
    total_reasoning, total_calls = total("reasoning_tokens"), total("model_calls")
    total_tool_calls = total("tool_calls")
    total_cost = sum(float(t["budget"].get("cost_usd") or 0) for t in turn_traces)
    restored = checkpoint.restored if checkpoint else {}
    partner_usage = getattr(partner_ctrl, "usage_totals", lambda: {})()
    all_input = total_input + int(partner_usage.get("input_tokens", 0))
    all_output = total_output + int(partner_usage.get("output_tokens", 0))
    all_reasoning = total_reasoning + int(partner_usage.get("reasoning_tokens", 0))
    all_calls = total_calls + int(partner_usage.get("model_calls", 0))
    all_cost = total_cost + float(partner_usage.get("cost_usd", 0.0))

    trace_obj = {
        **restored,
        "record_key": episode.record_key,
        "pair_key": episode.pair_key,
        "benchmark": episode.benchmark,
        "arm": episode.arm,
        "arm_alias": episode.arm_alias,
        "run_mode": episode.run_mode,
        "metadata": raw_score.get("trace_metadata", {}),
        "events": raw_score.get("events", []),
        "turns": turn_traces,
        "terminal_feedback_updates": terminal_feedback,
        "partner_calls": getattr(partner_ctrl, "call_records", []),
        "score_raw": {k: v for k, v in raw_score.items() if k not in {"events", "trace_metadata"}},
    }
    trace_rel = ""
    if run_dir is not None:
        safe_name = hashlib.sha256(episode.record_key.encode("utf-8")).hexdigest()[:20]
        tpath = Path(run_dir) / "transcripts" / f"{safe_name}.json"
        try:
            save_snapshot(tpath, trace_obj)
        except (OSError, TypeError, ValueError) as exc:
            raise ResultWriteError("Cannot save transcript. Resuming can repeat paid work.") from exc
        trace_rel = f"transcripts/{safe_name}.json"

    record = {
        **episode.manifest_entry(),
        **restored,
        "elapsed_s": round(time.monotonic() - started + (checkpoint.prefix_seconds if checkpoint else 0), 3),
        "primary_score": raw_score.get("primary_score"),
        "passed": raw_score.get("passed"),
        "termination_reason": raw_score.get("termination_reason", ""),
        "effective_decisions": int(raw_score.get("effective_decisions", decision_idx)),
        "parse_failed": bool(raw_score.get("parse_failed", False)),
        "no_action_opportunity": bool(raw_score.get("no_action_opportunity", decision_idx == 0)),
        "failure_reason": raw_score.get("failure_reason", ""),
        "input_tokens": all_input,
        "output_tokens": all_output,
        "reasoning_tokens": all_reasoning,
        "model_calls": all_calls,
        "tool_calls": total_tool_calls,
        "cost_usd": round(all_cost, 6),
        "focal_input_tokens": total_input,
        "focal_output_tokens": total_output,
        "focal_reasoning_tokens": total_reasoning,
        "focal_model_calls": total_calls,
        **workspace_episode_metrics(turn_traces),
        "auxiliary_metrics": raw_score.get("auxiliary_metrics", {}),
        "trace": trace_rel,
    }
    return record, trace_obj


def preview_plan(
    *,
    manifest: dict[str, Any],
    episodes: list[SocialTomEpisode],
    est_calls_per_turn: dict[str, float],
    est_turns_per_episode: float,
    availability: dict[str, Any] | None = None,
    export_manifest: Path | None = None,
) -> dict[str, Any]:
    """Zero-cost preview of paired units, sample IDs, schemas, and upper-bound usage estimates."""
    prices = ({} if all(ep.arm in LOCAL_METHODS for ep in episodes)
              else load_prices(env.DEFAULT_WORKSPACE_ROOT))
    model = manifest.get("model", DEFAULT_MODEL)
    rate = prices.get(model)
    by_arm: dict[str, int] = {}
    expected = 0.0
    # Standard two-seat Hanabi: <= 42 plays/discards and <= 8+42+5 hints.
    # CT alternates seats for 100 moves. Enact uses at most 20 joint rounds.
    bench = manifest["benchmark"]
    turns = {"ct": 50, "hanabi": 50, "craft": 20, "rhs": 50, "enact": 20}[bench]
    per_call_max = manifest["budget"]["max_tokens_per_call"]
    calls = manifest["budget"]["max_model_calls_per_turn"]
    partner_calls = {"craft": 3, "enact": 5}.get(bench, 0)
    for ep in episodes:
        by_arm[ep.arm] = by_arm.get(ep.arm, 0) + 1
        estimate_arm = METHOD_TEXT_BASE if ep.arm in TEXT_VARIANTS else ep.arm
        if ep.arm == METHOD_DOMAIN_TOOLS:
            estimate_arm = METHOD_SOCIALEXEC  # use the tool-capable arm's existing planning heuristic
        estimate = BASELINES[ep.arm].calls if ep.arm in BASELINES else est_calls_per_turn[estimate_arm]
        expected += est_turns_per_episode * estimate
    max_decisions = len(episodes) * turns
    model_decisions = turns * sum(ep.arm not in LOCAL_METHODS for ep in episodes)
    est_requests_upper = model_decisions * calls + max_decisions * partner_calls
    est_max_output_tokens = est_requests_upper * per_call_max
    est_cost = (0.0 if not est_requests_upper else "unknown" if rate is None
                else round(est_max_output_tokens / 1_000_000 * float(rate[1]), 6))
    availability = dict(availability or {"ready": True})
    missing = list(availability.get("missing") or [])
    if "smartbot_hanabi" in by_arm:
        from socialrsi.adapters.benchmarks.hanabi.smartbot import BINARY
        if not BINARY.is_file():
            missing.append(str(BINARY))
    if manifest.get("docker_image") and not manifest.get("docker_image_id"):
        missing.append(manifest["docker_image"])
    availability.update(missing=missing, ready=bool(availability.get("ready")) and not missing)

    if export_manifest is not None:
        save_snapshot(Path(export_manifest), manifest)

    return {
        "experiment_id": manifest["experiment_id"],
        "benchmark": manifest["benchmark"],
        "protocol_version": manifest["protocol_version"],
        "split": manifest["split"],
        "model": model,
        "effort": manifest["effort"],
        "api_calls": 0,
        "episodes": len(episodes),
        "paired_units": manifest["paired_units"],
        "arms": by_arm,
        "sample_item_ids": list(dict.fromkeys(ep.item_id for ep in episodes)),
        "docker_image": manifest.get("docker_image"),
        "docker_image_id": manifest.get("docker_image_id"),
        **({"initial_workspace_sha256": manifest["initial_workspace_sha256"]}
           if "initial_workspace_sha256" in manifest else {}),
        "h_prediction_schema": manifest.get("h_prediction_schema"),
        "soft_output_targets": manifest.get("soft_output_targets", {}),
        "estimated_requests_heuristic": round(expected),
        "estimated_upper_bound": {
            "max_output_tokens_per_call": per_call_max,
            "scope": "logical model calls, including partners, excluding transport retries and separate diagnostics",
            "max_focal_decisions": max_decisions,
            "max_partner_calls": max_decisions * partner_calls,
            "requests": est_requests_upper,
            "max_output_tokens_ceiling": est_max_output_tokens,
            "configured_price_known": rate is not None,
            "estimated_output_cost_usd_ceiling": est_cost,
        },
        "availability": availability,
        "hashes": manifest["hashes"],
    }


def _start_stop_timer(run_dir: Path, stop_at: str | None) -> threading.Timer | None:
    if not stop_at:
        return None
    from socialrsi.runtime.controller import request_pause

    deadline = datetime.fromisoformat(stop_at)
    now = datetime.now(deadline.tzinfo)
    delay = max(1.0, (deadline - now).total_seconds())
    timer = threading.Timer(delay, lambda: request_pause(run_dir))
    timer.daemon = True
    timer.start()
    return timer


def _with_request_cost(record):
    """Price only the current live worker attempt, including its transport retries."""

    scope = ACTIVE_REQUEST.get()
    if record.get("resumed_decisions"):
        # Current-attempt charges are incomplete. Use the all-attempt journal.
        return {**record, "cost_usd": None}
    calls = record.get("model_calls") or 0
    usage = scope.attempt_usage if scope is not None else {}
    if not calls and not usage.get("requests"):
        return record
    cost = usage.get("cost_usd") if usage.get("successful_requests", 0) >= calls else None
    return {**record, "cost_usd": cost}


def run_live_or_offline_batch(
    *,
    episodes: list[SocialTomEpisode],
    manifest: dict[str, Any],
    run_dir: Path,
    adapter_factory: Callable[[SocialTomEpisode], Any],
    partner_controller_factory: Callable[[SocialTomEpisode, Any], Any],
    max_balance_drop: str | float,
    max_tokens: int | None = None,
    concurrency: int = 8,
    max_concurrency: int = 16,
    docker_concurrency: int = 4,
    show_progress: bool = True,
    offline_call_model: Any = None,
    stop_at: str | None = None,
    docker_image: str = "socialexec-ci:py312",
) -> dict[str, Any]:
    """Execute a Social-ToM batch via the shared runtime controller (with full resume & budget safety)."""
    run_dir = Path(run_dir)

    def no_inference(*args, **kwargs):
        raise RuntimeError("A model-free arm tried to use the gateway")

    if offline_call_model is None:
        model_tasks = [task for task in episodes if task.arm not in LOCAL_METHODS]
        if not model_tasks:
            offline_call_model = no_inference
        elif max_balance_drop is None:
            raise ValueError("Model-backed runs require --max-balance-drop")
    if offline_call_model is not None:
        from socialrsi.runtime.controller import SHARED_BATCH
        shared = SHARED_BATCH.get()
        billing_provider = shared.balance.provider if shared else OfflineSmokeBilling()
        if max_balance_drop is None:
            max_balance_drop = "100.00"
        prices: dict[str, Any] = {}
    else:
        default_creds, profile_creds = load_gateway_credentials_checked(model_tasks)
        by_model = {c.model: c for c in profile_creds}
        billing_provider = load_billing(
            env.DEFAULT_WORKSPACE_ROOT,
            default_creds,
            evaluated_credentials=tuple(profile_creds),
        )
        prices = load_prices(env.DEFAULT_WORKSPACE_ROOT)

    # Use the manifest's immutable local image for all episodes, even if the
    # tag is reassigned between workers during a long-running experiment.
    image_id = manifest.get("docker_image_id")
    timer = _start_stop_timer(run_dir, stop_at)
    try:
        def prepare(_rd: Path) -> None:
            if "smartbot_hanabi" in manifest.get("arms", ()):
                from socialrsi.adapters.benchmarks.hanabi.smartbot import BINARY
                if (not BINARY.is_file() or sha256_file(BINARY) !=
                        manifest["hashes"].get(BINARY.relative_to(ROOT).as_posix())):
                    raise RuntimeError("SmartBot missing or changed. Build it before preview and run.")
            methods = set(manifest.get("arms") or [])
            if methods.intersection(WORKSPACE_METHODS) or methods.intersection(PYTHON_METHODS):
                if linux_sandbox.enabled():
                    shell = bool(methods.intersection(WORKSPACE_METHODS))
                    if image_id != linux_sandbox.identity(shell=shell):
                        raise RuntimeError("Frozen Linux workspace changed")
                    if shell:
                        linux_sandbox.check_shell()
                    if methods.intersection(PYTHON_METHODS):
                        linux_sandbox.check_python(checked=False)
                elif not image_id or _docker_image_id(image_id) != image_id:
                    raise RuntimeError(f"Frozen Docker image {image_id or docker_image!r} is missing")

        def worker(task: SocialTomEpisode, scheduler: Any) -> dict[str, Any]:
            if offline_call_model is not None or task.arm in LOCAL_METHODS:
                rec, _ = play_social_tom_episode(
                    episode=task,
                    adapter_factory=adapter_factory,
                    call_model=offline_call_model if offline_call_model is not None else no_inference,
                    partner_controller_factory=partner_controller_factory,
                    semaphore=scheduler.docker_semaphore,
                    docker_image=image_id or docker_image,
                    run_dir=run_dir,
                )
                return rec
            with ToolChat(by_model[task.model]) as chat:
                rec, _ = play_social_tom_episode(
                    episode=task,
                    adapter_factory=adapter_factory,
                    call_model=chat,
                    resume_on_budget_stop=True,
                    partner_controller_factory=partner_controller_factory,
                    semaphore=scheduler.docker_semaphore,
                    docker_image=image_id or docker_image,
                    run_dir=run_dir,
                )
                return _with_request_cost(rec)

        batch_res = execute_batch(
            tasks=episodes,
            run_dir=run_dir,
            frozen=manifest,
            prepare=prepare,
            worker=worker,
            prices=prices,
            billing_provider=billing_provider,
            max_balance_drop=max_balance_drop,
            max_tokens=max_tokens,
            initial_concurrency=concurrency,
            max_concurrency=max_concurrency,
            docker_concurrency=docker_concurrency,
            show_progress=show_progress,
        )
    finally:
        if timer is not None:
            timer.cancel()

    strict = (batch_res.get("state") == "completed") and int(batch_res.get("error_count") or 0) == 0
    summary = summarize_social_tom_run(
        run_dir,
        expected_experiment_id=manifest["experiment_id"],
        strict=strict,
        out_dir=run_dir / "summary",
    )
    return {"batch": batch_res, "summary": summary, "error_count": int(batch_res.get("error_count") or 0)}


def load_gateway_credentials_checked(episodes: list[SocialTomEpisode]) -> tuple[Any, list[Any]]:
    """Resolve model credentials strictly without silent model substitution."""
    from socialrsi.env import load_gateway_credentials

    default_creds, _profiles = load_gateway_credentials(env.DEFAULT_WORKSPACE_ROOT)
    eval_creds_list = []
    for model_id in sorted({ep.model for ep in episodes}):
        _, ec = resolve_role_credentials(model_id, env.DEFAULT_WORKSPACE_ROOT)
        if ec.model != model_id:
            raise ValueError(
                f"Model mismatch: requested {model_id!r}, resolved llm.toml model {ec.model!r}. "
                "Refusing silent model substitution."
            )
        eval_creds_list.append(ec)
    return default_creds, eval_creds_list
