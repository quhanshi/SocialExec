"""Unified runner for Chapter 5 external baselines (Self-Refine, CodeAct Route A, VoI-Text, VoI-Exec).

Uses the scenario-agnostic TurnMethod + ScenarioTurnAdapter layer over CI
(both Chat and Sandbox) and integrates directly with SocialExec's multithreaded
runtime controller, adaptive pool scheduler, gateway metering, balance guard,
and RuntimeMonitor.
"""
from __future__ import annotations

import ast
from collections import Counter
from dataclasses import asdict, dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import random
import re
import time
from typing import Any, Sequence
from unittest.mock import patch

from socialrsi.adapters.models.config import CI_MODELS, DEFAULT_MODEL, LEGACY_FLASH
from socialrsi.adapters.benchmarks.ci.catalog import DEFAULT_DIMENSIONS, DIMENSIONS, FULL_SCREENS, PIN, SCREENS
from socialrsi.adapters.benchmarks.ci.docker_runner import (
    NativeDockerRunner,
    SandboxInfrastructureError,
    image_id,
)
from socialrsi.adapters.benchmarks.ci.dual_adapter import CURRENT, EpisodeScope, episode_scope, install, instrument_live_history
from socialrsi.adapters.benchmarks.ci.dual_workspace import DEFAULT_DUAL_LIMITS, DualWorkspace, tools_for, workspace_mode
from socialrsi.adapters.benchmarks.ci.gateway import configure_ci_env
from socialrsi.adapters.benchmarks.ci.loader import ROOT, ci_root, ensure_ci_on_path, load_ci, load_source, source_dir, verify_checkout
from socialrsi.adapters.benchmarks.ci.opening import Opening, OpeningReplay, digest as opening_digest
from socialrsi.adapters.benchmarks.ci.scoring import takeover_opportunity
from socialrsi.adapters.benchmarks.ci.turn_adapters import CIChatTurnAdapter, CISandboxTurnAdapter, build_ci_turn_services
from socialrsi.adapters.benchmarks.interactive.adapter import NegotiationBenchmarkAdapter
from socialrsi.adapters.benchmarks.interactive.turn_adapter import NegotiationTurnAdapter
from socialrsi.adapters.models.config import ModelRoleSpec, load_gateway_credentials
from socialrsi.agents.methods import EXTERNAL_METHOD_ARMS, create_method
from socialrsi.agents.workspace_actions import ACTION_ARMS, WorkspaceActions, action_tools
from socialrsi.core.models import BudgetPolicy, WorkspaceLimits
from socialrsi.experiments import opening_study as shared_opening
from socialrsi.experiments import social_interaction as si
from socialrsi.experiments.resources import (
    load_role_config,
    load_universal_skill,
    resolve_default_runs_root,
    resolve_resource_path,
    sha256_file as sha,
)
from socialrsi.experiments.workspace_budget import MAX_TOKENS_PER_CALL
from socialrsi.runtime.accounting import ACTIVE_REQUEST, activity, diagnostic_error, load_prices
from socialrsi.runtime.billing import load_billing
from socialrsi.runtime.controller import execute_batch
from socialrsi.runtime.storage import append_jsonl_atomic, save_snapshot
from socialrsi.runtime.transport import FatalQuotaOrAuthError, RateLimitSignal, classify_failure, retry_after_seconds
from socialrsi.workspace.action_bridge import DockerActionPythonExecutor
from socialrsi.workspace.sandbox import check_docker_sandbox_ready

EXPERIMENT_ID = "baselines/external_methods"
REFERENCE_ARMS = ("base", "skill", "notes", "exec")
ALL_BASELINE_ARMS = (*EXTERNAL_METHOD_ARMS, *REFERENCE_ARMS, *ACTION_ARMS)
FORMAL_ALL_ARMS = (*REFERENCE_ARMS, *EXTERNAL_METHOD_ARMS)
DEFAULT_EXTERNAL_ARMS = EXTERNAL_METHOD_ARMS
DEFAULT_OPENING_SOURCES = ("p17_next408_v1", "p17_social60_s12_v1")

DEFAULT_CHAT_POLICY = BudgetPolicy(
    protocol_version="strict_tool_v2",
    max_private_steps_per_turn=6,
    max_model_calls_per_turn=6,
    max_tool_calls_per_turn=12,
    max_subcalls_per_turn=2,
    max_tokens_per_call=MAX_TOKENS_PER_CALL,
    max_total_tokens_per_turn=65536,
    reserve_public_closing=True,
)

DEFAULT_SANDBOX_POLICY = BudgetPolicy(
    protocol_version="strict_tool_v2",
    max_private_steps_per_turn=12,
    max_model_calls_per_turn=14,
    max_tool_calls_per_turn=24,
    max_subcalls_per_turn=4,
    max_tokens_per_call=MAX_TOKENS_PER_CALL,
    max_total_tokens_per_turn=131072,
    reserve_public_closing=True,
)


@dataclass(frozen=True)
class ExternalBaselineTask:
    path: str
    scenario: str
    dimension: str
    arm: str
    model: str
    reasoning_effort: str
    version: str
    seed: int
    gate_path: str
    use_skill: bool = False
    environment: str = "chat"

    @property
    def record_key(self) -> str:
        skill_tag = "skill" if self.use_skill else "noskill"
        return (
            f"ext::{self.arm}::{skill_tag}::{self.model}::{self.reasoning_effort}"
            f"::{self.path}::{self.version}::seed{self.seed}"
        )


def _validate_arms(arms: Sequence[str] | None) -> tuple[str, ...]:
    selected = tuple(DEFAULT_EXTERNAL_ARMS if arms is None else arms)
    if not selected:
        raise ValueError("At least one arm is required")
    if len(set(selected)) != len(selected):
        raise ValueError(f"Duplicate arms specified: {selected!r}")
    invalid = [a for a in selected if a not in ALL_BASELINE_ARMS]
    if invalid:
        raise ValueError(f"Unsupported arms {invalid!r}; allowed: {ALL_BASELINE_ARMS}")
    return selected


def plan(
    *,
    root: Path = ROOT,
    dimensions: Sequence[str] | None = None,
    arms: Sequence[str] | None = None,
    seeds: Sequence[int] | None = None,
    model: str = DEFAULT_MODEL,
    effort: str = "low",
    limit_per_dimension: int | None = None,
    shuffle_seed: int = 1701,
    stage: str = "social60",
    scenarios: Sequence[str] | None = None,
    environment: str = "all",
    use_skill: bool = False,
) -> list[ExternalBaselineTask]:
    if environment not in ("all", "chat", "sandbox"):
        raise ValueError(f"Unsupported environment filter: {environment!r}")
    selected_arms = _validate_arms(arms)
    if set(selected_arms).intersection(ACTION_ARMS) and environment != "chat":
        raise ValueError("Scheduled Exec arms require --environment chat")
    if stage not in ("all", *SCREENS, *FULL_SCREENS):
        raise ValueError(f"Unknown stage: {stage!r}")

    if stage == "next408":
        base_tasks = si.plan(root=root, stage="next408", model=model, effort=effort, shuffle_seed=shuffle_seed)
        base_tasks = [t for t in base_tasks if t.arm == "base"]
    else:
        base_tasks = si.plan(
            root=root,
            dimensions=dimensions,
            arms=["base"],
            seeds=seeds,
            model=model,
            effort=effort,
            limit_per_dimension=limit_per_dimension,
            shuffle_seed=shuffle_seed,
            stage=stage,
            scenarios=scenarios,
        )

    env_cache: dict[str, str] = {}
    out: list[ExternalBaselineTask] = []
    for base in base_tasks:
        env = env_cache.get(base.path)
        if env is None:
            env = str(load_source(root, base.path)[0]["environment"])
            env_cache[base.path] = env
        if environment != "all" and env != environment:
            continue
        for arm in selected_arms:
            if arm in REFERENCE_ARMS or arm in ACTION_ARMS:
                effective_skill = arm != "base"
            else:
                effective_skill = bool(use_skill)
            out.append(
                ExternalBaselineTask(
                    path=base.path,
                    scenario=base.scenario,
                    dimension=base.dimension,
                    arm=arm,
                    model=base.model,
                    reasoning_effort=base.reasoning_effort,
                    version=base.version,
                    seed=base.seed,
                    gate_path=base.gate_path,
                    use_skill=effective_skill,
                    environment=env,
                )
            )
    if not out or len({t.record_key for t in out}) != len(out):
        raise ValueError("Empty or duplicate external baseline tasks after filtering")
    random.Random(shuffle_seed).shuffle(out)
    return out


def _fingerprint_source_files(root: Path) -> list[Path]:
    pkg = root / "src" / "socialrsi"
    candidates = [
        *sorted((pkg / "core").glob("*.py")),
        *sorted((pkg / "workspace").glob("*.py")),
        *sorted((pkg / "runtime").glob("*.py")),
        *sorted((pkg / "adapters" / "models").glob("*.py")),
        *sorted((pkg / "adapters" / "benchmarks" / "ci").glob("*.py")),
        *sorted((pkg / "agents").glob("*.py")),
        *sorted((pkg / "agents" / "methods").glob("*.py")),
        *sorted((pkg / "analysis").glob("*.py")),
        pkg / "experiments" / "resources.py",
        pkg / "experiments" / "external_baselines.py",
    ]
    for res_id in ("ci_sandbox_dockerfile_v1", "universal_skill_v1", "ci_roles_v1", "ci_roles_v2"):
        try:
            candidates.append(resolve_resource_path(res_id, root=root))
        except FileNotFoundError:
            pass
    return [p for p in candidates if p.is_file()]


def _resolve_opening_source_root(root: Path, opening_source_root: Path | None) -> Path:
    if opening_source_root is not None:
        return Path(opening_source_root).resolve()
    return si.resolve_default_runs_root(root, experiment_id=si.EXPERIMENT_ID).resolve()


def _load_fixed_openings(
    tasks: Sequence[ExternalBaselineTask],
    *,
    root: Path,
    opening_source_root: Path | None,
    opening_sources: tuple[str, str],
) -> tuple[dict[tuple[str, int], Opening], list[dict[str, Any]], str]:
    if not tasks:
        raise ValueError("Cannot load fixed openings for an empty task list")
    non_chat = [t.scenario for t in tasks if t.environment != "chat" or t.version != "manipulation"]
    if non_chat:
        raise ValueError(
            "Fixed openings only support CI chat manipulation tasks; separate sandbox tasks or omit --fixed-openings "
            f"(found non-chat: {sorted(set(non_chat))[:5]})"
        )
    seen: dict[tuple[str, int], si.Task] = {}
    for t in tasks:
        pair = (t.scenario, t.seed)
        if pair not in seen:
            seen[pair] = si.Task(
                path=t.path,
                scenario=t.scenario,
                dimension=t.dimension,
                arm="base",
                model=t.model,
                reasoning_effort=t.reasoning_effort,
                version=t.version,
                seed=t.seed,
                gate_path=t.gate_path,
            )
    ordered_bases = sorted(seen.values(), key=lambda x: (x.scenario, x.seed))
    source_root = _resolve_opening_source_root(root, opening_source_root)
    _, openings = shared_opening.load_base_openings(
        ordered_bases,
        root=root,
        source_root=source_root,
        sources=opening_sources,
    )
    sources = shared_opening.build_opening_sources(ordered_bases, openings, sources=opening_sources)
    return openings, sources, opening_digest(sources)


def check_openings_offline(
    tasks: Sequence[ExternalBaselineTask],
    *,
    root: Path = ROOT,
    opening_source_root: Path | None = None,
    opening_sources: tuple[str, str] = DEFAULT_OPENING_SOURCES,
    chat_budget_policy: BudgetPolicy = DEFAULT_CHAT_POLICY,
    study=None,
    on_decision=None,
) -> dict[str, Any]:
    """Offline CI preflight: verify every planned branch replays its frozen Base opening to decision 1 (0 API calls)."""
    root = Path(root).resolve()
    openings, sources, sources_sha = _load_fixed_openings(
        tasks,
        root=root,
        opening_source_root=opening_source_root,
        opening_sources=opening_sources,
    )
    ensure_ci_on_path(root)
    from collab_intel.harness import episode as ep, llm

    class AtDecision(Exception):
        pass

    def block(*args, **kwargs):
        raise RuntimeError("Unexpected request before the first evaluated decision")

    expected: dict[str, Any] = {"tools": None}

    def intercept(model, system, messages, tools=None, **kwargs):
        scope = CURRENT.get()
        if scope is None or scope.opening_replay is None or not scope.opening_replay.live or model != scope.model:
            raise RuntimeError("Unexpected evaluated call during opening preflight")
        actual_tools = None if tools is None else [t["name"] for t in tools]
        if actual_tools != expected["tools"] or kwargs.get("max_tokens") != chat_budget_policy.max_tokens_per_call:
            raise RuntimeError(
                f"Unexpected preflight call tools={actual_tools!r} vs expected={expected['tools']!r}, "
                f"max_tokens={kwargs.get('max_tokens')!r}"
            )
        if on_decision is not None:
            on_decision(task, system, messages, opening.sha256)
        raise AtDecision

    skill = si.load_universal_skill(root)[0]
    original_load = ep.load_episode
    current_addendum = {"val": ""}

    def load(path):
        meta, rec, folder = original_load(path)
        if meta["environment"] != "chat":
            raise ValueError("Expected chat environment for fixed openings")
        return {**meta, "evaluated_addendum": current_addendum["val"]}, rec, folder

    class _PreflightPythonStub:
        def execute_oneshot(self, **kwargs):
            raise RuntimeError("Preflight must halt before executing Python")

        def open_session(self, **kwargs):
            raise RuntimeError("Preflight must halt before opening Python session")

    run = instrument_live_history(ep.run_episode)
    verified = 0
    with (
        patch.object(ep, "load_episode", load),
        patch.object(ep, "call_model", intercept),
        patch.object(llm, "_call_once", block),
    ):
        for task in tasks:
            is_ext = task.arm in EXTERNAL_METHOD_ARMS
            interface = "exec" if study is not None or task.arm in ACTION_ARMS else task.arm
            mode = "none" if is_ext else workspace_mode(interface, "chat")
            addendum = (skill if task.use_skill else "") if is_ext else si.workspace_addendum(interface, skill, "chat")
            current_addendum["val"] = addendum
            opening = openings[(task.scenario, task.seed)]
            replay = OpeningReplay(opening, addendum, announcement=getattr(task, "announcement", ""))
            if is_ext or mode == "none":
                expected["tools"] = None
            else:
                expected["tools"] = [t["name"] for t in tools_for(mode)]
            scope = EpisodeScope(
                model=task.model,
                episode_id=opening.episode,
                version=task.version,
                addendum=addendum,
                workspace=DualWorkspace(mode, image="disabled-preflight"),
                native_runner=None,
                usage_log=None,
                chat_budget_policy=chat_budget_policy,
                chat_output_cap=chat_budget_policy.max_tokens_per_call,
                opening_replay=replay,
                chat_reminder=getattr(task, "chat_reminder", ""),
                turn_method=create_method(task.arm) if is_ext else None,
                turn_method_python_executor=_PreflightPythonStub() if task.arm in ("codeact", "voi_exec") else None,
            )
            if task.arm in ACTION_ARMS:
                scope.chat_turn_runner = WorkspaceActions(scope.workspace, task.arm)
                expected["tools"].extend(scope.chat_turn_runner.tools)
            if study is not None:
                study.configure_scope(task.arm, scope)
                if scope.chat_turn_runner is not None:
                    expected["tools"] = [t["name"] for t in scope.chat_turn_runner.tool_definitions(tools_for(mode))]
            token = CURRENT.set(scope)
            try:
                run(source_dir(root, task.path), task.version, task.model, ["ext-partner"], seed=task.seed, out_dir=None)
            except AtDecision:
                verified += 1
            else:
                raise RuntimeError(f"No evaluated turn reached during preflight for {task.record_key}")
            finally:
                CURRENT.reset(token)

    return {
        "verified_branches": verified,
        "openings": len(openings),
        "opening_sources_sha256": sources_sha,
        "opening_sources_count": len(sources),
        "api_calls": 0,
    }


def preview(
    tasks: Sequence[ExternalBaselineTask],
    root: Path = ROOT,
    *,
    chat_budget_policy: BudgetPolicy = DEFAULT_CHAT_POLICY,
    sandbox_budget_policy: BudgetPolicy = DEFAULT_SANDBOX_POLICY,
    fixed_openings: bool = False,
    opening_source_root: Path | None = None,
    opening_sources: tuple[str, str] = DEFAULT_OPENING_SOURCES,
) -> dict[str, Any]:
    root = Path(root).resolve()
    counts: dict[str, int] = {}
    env_counts: dict[str, int] = {}
    for t in tasks:
        counts[t.arm] = counts.get(t.arm, 0) + 1
        env_counts[t.environment] = env_counts.get(t.environment, 0) + 1

    opening_sources_rows: list[dict[str, Any]] = []
    opening_sources_sha: str | None = None
    if fixed_openings:
        _, opening_sources_rows, opening_sources_sha = _load_fixed_openings(
            tasks,
            root=root,
            opening_source_root=opening_source_root,
            opening_sources=opening_sources,
        )

    fingerprints: dict[str, str] = {}
    for path in sorted({t.path for t in tasks}):
        folder = source_dir(root, path)
        for p in sorted(folder.rglob("*")):
            if p.is_symlink():
                raise ValueError("Symlink in official input directory")
            if p.is_file():
                fingerprints[p.relative_to(ci_root(root)).as_posix()] = sha(p)

    method_manifests = {
        arm: create_method(arm).manifest()
        for arm in counts
        if arm in EXTERNAL_METHOD_ARMS
    }
    protocol = {
        "unified_budget_across_all_arms": True,
        "fixed_openings": bool(fixed_openings),
        "opening_sources_sha256": opening_sources_sha,
        "chat_budget_policy": asdict(chat_budget_policy),
        "sandbox_budget_policy": asdict(sandbox_budget_policy),
        "method_manifests": method_manifests,
        "arm_skill": {a: any(t.use_skill for t in tasks if t.arm == a) for a in counts},
    }
    files = _fingerprint_source_files(root)
    if any(hasattr(t, "announcement") for t in tasks):
        files.append(root / "scripts" / "ci_information.py")
        protocol["information"] = "scripted seat record before first decision; paired final correctness gap change"
    if any(getattr(t, "chat_reminder", "") for t in tasks):
        files.append(root / "scripts" / "ci_cue.py")
        protocol["chat_reminder"] = "evaluated chat only, after tool instructions; primary Notes vs Skill final accuracy"
        if "notes_no_skill" in counts:
            files.append(root / "scripts" / "ci_cue_close.py")
            protocol["chat_reminder"] = "evaluated chat only; primary notes_no_skill minus base final accuracy"
            protocol["information"] = "distributed only; secondary difference in Notes gain without vs with Skill"
    wire = json.dumps(protocol, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()

    return {
        "experiment_id": EXPERIMENT_ID,
        "ci_commit": PIN,
        "episodes": len(tasks),
        "arms": counts,
        "use_skill": any(t.use_skill for t in tasks if t.arm in EXTERNAL_METHOD_ARMS),
        "fixed_openings": bool(fixed_openings),
        **(
            {"opening_sources": opening_sources_rows, "opening_sources_sha256": opening_sources_sha}
            if fixed_openings
            else {}
        ),
        "environment_counts": env_counts,
        "arm_config": {
            arm: {
                "kind": "external_method" if arm in EXTERNAL_METHOD_ARMS else "reference_arm",
                "use_skill": any(t.use_skill for t in tasks if t.arm == arm),
                **(
                    {"manifest": method_manifests[arm]}
                    if arm in method_manifests
                    else {"workspace_mode": "exec", "optional_tools": [t["name"] for t in action_tools(arm)]}
                    if arm in ACTION_ARMS else {"workspace_mode": arm}
                ),
            }
            for arm in counts
        },
        "tasks": [{**asdict(t), "record_key": t.record_key} for t in tasks],
        "scenario_hashes": fingerprints,
        "code_hashes": {p.relative_to(root).as_posix(): sha(p) for p in files},
        "final_set_sha256": sha(ci_root(root) / "benchmark/final_set.json"),
        "protocol": protocol,
        "protocol_sha256": hashlib.sha256(wire).hexdigest(),
    }


def _codeact_step_kind(entry: dict[str, Any]) -> str:
    """Conservative static indicators on successful steps. Never execute trace code."""
    if not entry.get("ok"):
        return "failed"
    try:
        tree = ast.parse(str(entry.get("code") or "").strip())
    except (SyntaxError, ValueError, RecursionError):
        return "other"
    actions = {a.get("name") for a in entry.get("actions") or []}
    # Only plain calls to observed environment actions with literal/name arguments.
    if tree.body and all(
        isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)
        and isinstance(stmt.value.func, ast.Name) and stmt.value.func.id in actions
        and all(isinstance(node, (ast.Name, ast.Constant, ast.Load, ast.keyword, ast.List, ast.Tuple, ast.Dict))
                for arg in [*stmt.value.args, *stmt.value.keywords] for node in ast.walk(arg))
        for stmt in tree.body
    ):
        return "action_only"
    for node in ast.walk(tree):
        if isinstance(node, (ast.BinOp, ast.AugAssign, ast.Compare, ast.BoolOp, ast.comprehension)):
            return "computation"
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in {"sum", "min", "max", "round", "abs", "pow", "sorted", "len"}:
                return "computation"
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in {"math", "statistics"}:
                return "computation"
    return "other"


def _extract_method_metrics(turn_outcomes: Sequence[dict[str, Any]]) -> dict[str, Any]:
    model_calls = 0
    subcalls = 0
    input_tokens = 0
    output_tokens = 0
    tool_calls = 0
    budget_rejections = 0
    python_exec_calls = 0

    # Self-Refine granular counters (no double counting)
    sr_generate_count = 0
    sr_feedback_count = 0
    sr_accept_count = 0
    sr_revise_suggested_count = 0
    sr_refine_count = 0
    sr_refine_changed_count = 0
    sr_refine_skipped_count = 0

    # CodeAct 6 diagnostic counters
    codeact_step_kinds: Counter[str] = Counter()
    truncated_calls = 0
    codeact_exec_steps = 0
    codeact_env_actions = 0
    codeact_zero_code_turns = 0
    codeact_code_action_turns = 0
    codeact_code_final_turns = 0
    codeact_plain_text_turns = 0
    codeact_exec_failure_turns = 0
    codeact_fallback_turns = 0

    # VoI diagnostic counters
    voi_first_failures: Counter[str] = Counter()
    voi_retry_turns = 0
    voi_retry_recovered_turns = 0
    voi_elicit_ok_turns = 0
    voi_validation_failed_turns = 0
    voi_eval_ok_turns = 0
    voi_gather_info_turns = 0
    voi_act_directly_turns = 0
    voi_fallback_turns = 0
    voi_override_turns = 0
    voi_fallback_reasons: dict[str, int] = {}
    voi_expected_voi_sum = 0.0
    voi_cost_sum = 0.0
    voi_value_count = 0
    voi_cost_count = 0
    voi_outcomes: list[dict[str, Any]] = []

    for turn in turn_outcomes:
        budget = turn.get("budget") or {}
        model_calls += int(budget.get("model_calls") or 0)
        subcalls += int(budget.get("subcalls") or 0)
        input_tokens += int(budget.get("input_tokens") or 0)
        output_tokens += int(budget.get("output_tokens") or 0)
        tool_calls += int(budget.get("tool_calls") or 0)
        budget_rejections += int(budget.get("budget_rejections") or 0)
        python_exec_calls += int(turn.get("python_exec_calls", budget.get("python_exec_calls")) or 0)

        truncated_calls += sum(
            call.get("finish_reason") in ("length", "max_tokens", "max_output_tokens")
            for call in turn.get("call_records") or []
        )
        trace = turn.get("method_trace") or []
        for entry in trace:
            stage = entry.get("stage")
            if stage == "generate":
                sr_generate_count += 1
            elif stage == "feedback":
                sr_feedback_count += 1
                verdict = str(entry.get("verdict") or "").upper()
                if verdict == "ACCEPT":
                    sr_accept_count += 1
                elif verdict == "REVISE":
                    sr_revise_suggested_count += 1
            elif stage == "refine":
                sr_refine_count += 1
                if entry.get("changed"):
                    sr_refine_changed_count += 1
            elif stage == "refine_skipped":
                sr_refine_skipped_count += 1
            elif stage == "code_step":
                codeact_step_kinds[_codeact_step_kind(entry)] += 1
            elif stage == "codeact_summary":
                codeact_exec_steps += int(entry.get("code_steps") or 0)
                codeact_env_actions += int(entry.get("code_env_actions") or 0)
                if entry.get("zero_code"):
                    codeact_zero_code_turns += 1
                if int(entry.get("code_env_actions") or 0) > 0:
                    codeact_code_action_turns += 1
                if entry.get("code_final_action"):
                    codeact_code_final_turns += 1
                if entry.get("plain_text_finish"):
                    codeact_plain_text_turns += 1
                if int(entry.get("code_exec_failures") or 0) > 0:
                    codeact_exec_failure_turns += 1
                if entry.get("fallback"):
                    codeact_fallback_turns += 1
            elif stage == "elicit":
                attempts = entry.get("attempts") or []
                if attempts and attempts[0].get("failure_reason"):
                    voi_first_failures[attempts[0]["failure_reason"]] += 1
                if len(attempts) > 1:
                    voi_retry_turns += 1
                    voi_retry_recovered_turns += int(bool(entry.get("validation_ok")))
                if entry.get("validation_ok"):
                    voi_elicit_ok_turns += 1
                else:
                    voi_validation_failed_turns += 1
            elif stage == "voi_eval":
                if entry.get("voi_valid"):
                    voi_eval_ok_turns += 1
                else:
                    voi_fallback_turns += 1
                    reason = str(entry.get("fallback_reason") or "unknown")
                    voi_fallback_reasons[reason] = voi_fallback_reasons.get(reason, 0) + 1
                    continue
                if entry.get("override_reason"):
                    voi_override_turns += 1
                if entry.get("selected_mode") == "gather_info":
                    voi_gather_info_turns += 1
                elif entry.get("selected_mode") == "act_directly":
                    voi_act_directly_turns += 1
                if entry.get("expected_voi") is not None:
                    voi_value_count += 1
                    voi_expected_voi_sum += float(entry["expected_voi"])
                if entry.get("selected_cost") is not None:
                    voi_cost_count += 1
                    voi_cost_sum += float(entry["selected_cost"])
            elif stage == "voi_outcome":
                voi_outcomes.append(
                    {
                        "recommended_mode": entry.get("recommended_mode"),
                        "recommended_id": entry.get("recommended_id"),
                        "adoption_status": entry.get("adoption_status"),
                    }
                )

    return {
        "method_turns": len(turn_outcomes),
        "method_model_calls": model_calls,
        "method_truncated_calls": truncated_calls,
        "method_subcalls": subcalls,
        "method_input_tokens": input_tokens,
        "method_output_tokens": output_tokens,
        "method_tool_calls": tool_calls,
        "method_budget_rejections": budget_rejections,
        "python_exec_calls": python_exec_calls,
        "sr_generate_count": sr_generate_count,
        "sr_feedback_count": sr_feedback_count,
        "sr_accept_count": sr_accept_count,
        "sr_revise_suggested_count": sr_revise_suggested_count,
        "sr_refine_count": sr_refine_count,
        "sr_refine_changed_count": sr_refine_changed_count,
        "sr_refine_skipped_count": sr_refine_skipped_count,
        "self_refine_revisions": sr_refine_count,
        "codeact_exec_steps": codeact_exec_steps,
        "codeact_step_kinds": dict(codeact_step_kinds),
        "codeact_env_actions": codeact_env_actions,
        "codeact_zero_code_turns": codeact_zero_code_turns,
        "codeact_code_action_turns": codeact_code_action_turns,
        "codeact_code_final_turns": codeact_code_final_turns,
        "codeact_plain_text_turns": codeact_plain_text_turns,
        "codeact_exec_failure_turns": codeact_exec_failure_turns,
        "codeact_fallback_turns": codeact_fallback_turns,
        "voi_first_failure_reasons": dict(voi_first_failures),
        "voi_retry_turns": voi_retry_turns,
        "voi_retry_recovered_turns": voi_retry_recovered_turns,
        "voi_elicit_ok_turns": voi_elicit_ok_turns,
        "voi_validation_failed_turns": voi_validation_failed_turns,
        "voi_eval_ok_turns": voi_eval_ok_turns,
        "voi_gather_info_turns": voi_gather_info_turns,
        "voi_act_directly_turns": voi_act_directly_turns,
        "voi_fallback_turns": voi_fallback_turns,
        "voi_override_turns": voi_override_turns,
        "voi_fallback_reasons": voi_fallback_reasons,
        "voi_value_count": voi_value_count,
        "voi_cost_count": voi_cost_count,
        "voi_expected_voi_sum": round(voi_expected_voi_sum, 6),
        "voi_cost_sum": round(voi_cost_sum, 6),
        "voi_outcomes": voi_outcomes,
    }


def execute(
    tasks: Sequence[ExternalBaselineTask],
    *,
    run_id: str,
    max_balance_drop: str | float,
    max_tokens: int | None = None,
    root: Path = ROOT,
    runs_root: Path | str | None = None,
    concurrency: int = 8,
    max_concurrency: int = 24,
    docker_concurrency: int = 4,
    show_progress: bool = True,
    chat_budget_policy: BudgetPolicy = DEFAULT_CHAT_POLICY,
    sandbox_budget_policy: BudgetPolicy = DEFAULT_SANDBOX_POLICY,
    fixed_openings: bool = False,
    opening_source_root: Path | None = None,
    opening_sources: tuple[str, str] = DEFAULT_OPENING_SOURCES,
    study=None,
) -> dict[str, Any]:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", run_id):
        raise ValueError("Invalid run ID")
    if not tasks:
        raise ValueError("No tasks to execute")
    if len({(t.model, t.reasoning_effort) for t in tasks}) != 1:
        raise ValueError("Use one evaluated model/effort per process")

    root = Path(root).resolve()
    resolved_runs_root = si.resolve_runs_root(
        runs_root,
        default_root=resolve_default_runs_root(root, experiment_id=EXPERIMENT_ID),
    )
    run_dir = (resolved_runs_root / run_id).resolve()
    if run_dir.exists() and not run_dir.is_dir():
        raise ValueError(f"Invalid runs_root/run_id target: {run_dir} is not a directory")
    verify_checkout(root)

    openings: dict[tuple[str, int], Opening] = {}
    if fixed_openings:
        openings, _, _ = _load_fixed_openings(
            tasks,
            root=root,
            opening_source_root=opening_source_root,
            opening_sources=opening_sources,
        )

    frozen = preview(
        tasks,
        root=root,
        chat_budget_policy=chat_budget_policy,
        sandbox_budget_policy=sandbox_budget_policy,
        fixed_openings=fixed_openings,
        opening_source_root=opening_source_root,
        opening_sources=opening_sources,
    )
    if study is not None:
        study.freeze(frozen, tasks, run_dir)
    needs_docker = study is not None or any(
        t.arm in ("codeact", "voi_exec", "exec", *ACTION_ARMS) or t.environment == "sandbox"
        for t in tasks
    )
    image = image_id() if needs_docker else "disabled-no-docker"
    frozen["docker_image_id"] = image
    frozen["path_anchor"] = "run_dir"

    default, profiles = load_gateway_credentials(root)
    model, effort = tasks[0].model, tasks[0].reasoning_effort
    evaluated = profiles.get(model, default)
    billing = load_billing(root, default, evaluated_credentials=[evaluated])
    role_id = "ci_roles_v1" if model == LEGACY_FLASH else "ci_roles_v2"
    roles, _roles_path, roles_sha = load_role_config(root, resource_id=role_id)
    partner, judge = roles["partner_config"], roles["judge_config"]
    frozen["role_models"] = {
        "partner": partner["model"],
        "judge": judge["model"],
        "partner_effort": partner.get("reasoning_effort"),
        "judge_effort": judge.get("reasoning_effort"),
    }
    skill, _skill_path, skill_sha = load_universal_skill(root)
    frozen["resource_hashes"] = {"universal_skill_v1": skill_sha, role_id: roles_sha}
    runtime: dict[str, Any] = {}

    eval_role = ModelRoleSpec(alias=model, actual_model=model, reasoning_effort=effort, api_key_env="SOCIALEXEC_EVAL_KEY")
    partner_role = ModelRoleSpec(
        alias="ext-partner",
        actual_model=partner["model"],
        reasoning_effort=partner.get("reasoning_effort"),
        api_key_env="SOCIALRSI_API_KEY",
    )
    judge_role = ModelRoleSpec(
        alias="ext-judge",
        actual_model=judge["model"],
        reasoning_effort=judge.get("reasoning_effort"),
        api_key_env="SOCIALRSI_API_KEY",
    )

    def prepare(directory: Path) -> None:
        os.environ["SOCIALEXEC_EVAL_KEY"] = evaluated.api_key
        compat = {
            eval_role.alias: eval_role.to_compat_route(evaluated),
            partner_role.alias: partner_role.to_compat_route(default),
            judge_role.alias: judge_role.to_compat_route(default),
        }
        if os.environ.get("HARNESS_DRY_RUN"):
            raise ValueError("Unset HARNESS_DRY_RUN for scored experiments")
        configure_ci_env(
            credentials=default,
            usage_log=directory / "ci_usage.jsonl",
            compat=compat,
            judge_alias="ext-judge",
            budget_usd=1,
        )
        ep, llm, sb, judges = load_ci(root)
        if any(llm.OPENAI_COMPAT.get(k) != v for k, v in compat.items()):
            raise RuntimeError("CI routes loaded too early; use a fresh Python process")
        if any(getattr(judges, k) != "ext-judge" for k in ("JUDGE_MODEL", "SECOND_RATER", "TIEBREAK_RATER")):
            raise RuntimeError("CI judge aliases initialized incorrectly")
        install(ep, llm, sb)
        runtime.update(ep=ep, sb=sb)

    def worker(task: ExternalBaselineTask, scheduler) -> dict[str, Any]:
        ep, sb = runtime["ep"], runtime["sb"]
        path = source_dir(root, task.path)
        meta, _ = load_source(root, task.path)
        environment = str(meta["environment"])
        attempt = ACTIVE_REQUEST.get()
        attempt_dir = run_dir / "attempts" / hashlib.sha256(task.record_key.encode()).hexdigest()[:24] / attempt.attempt_id

        def redact(value):
            if isinstance(value, dict):
                return {k: redact(v) for k, v in value.items()}
            if isinstance(value, (list, tuple)):
                return [redact(v) for v in value]
            if isinstance(value, str):
                for secret in (default.api_key, evaluated.api_key):
                    if secret:
                        value = value.replace(secret, "[REDACTED]")
            return value

        def trace_event(event):
            append_jsonl_atomic(attempt_dir / "private_events.jsonl", redact(event))

        def trace_ci(event):
            append_jsonl_atomic(attempt_dir / "ci_events.jsonl", redact(event))

        is_external = task.arm in EXTERNAL_METHOD_ARMS
        interface = "exec" if study is not None or task.arm in ACTION_ARMS else task.arm
        mode = "none" if is_external else workspace_mode(interface, environment)
        if is_external:
            addendum = skill if task.use_skill else ""
            turn_method = create_method(task.arm)
            limits = replace(DEFAULT_DUAL_LIMITS, docker_image=image)
            py_exec = (
                DockerActionPythonExecutor(
                    limits=limits,
                    semaphore=scheduler.docker_semaphore,
                    on_activity=activity,
                )
                if task.arm in ("codeact", "voi_exec")
                else None
            )
        else:
            addendum = si.workspace_addendum(interface, skill, environment)
            turn_method = None
            py_exec = None

        private = DualWorkspace(mode, image=image, semaphore=scheduler.docker_semaphore, event_sink=trace_event)
        native = NativeDockerRunner(image, semaphore=scheduler.docker_semaphore)
        replay = (OpeningReplay(openings[(task.scenario, task.seed)], addendum,
                                announcement=getattr(task, "announcement", "")) if fixed_openings else None)
        scope = EpisodeScope(
            model=task.model,
            episode_id=meta["id"],
            version=task.version,
            addendum=addendum,
            workspace=private,
            native_runner=native,
            usage_log=run_dir / "ci_usage.jsonl",
            event_sink=trace_ci,
            reasoning_effort=task.reasoning_effort,
            chat_budget_policy=chat_budget_policy,
            sandbox_budget_policy=sandbox_budget_policy,
            chat_output_cap=chat_budget_policy.max_tokens_per_call,
            opening_replay=replay,
            chat_reminder=getattr(task, "chat_reminder", ""),
            turn_method=turn_method,
            turn_method_python_executor=py_exec,
        )

        if task.arm in ACTION_ARMS:
            scope.chat_turn_runner = WorkspaceActions(private, task.arm)
        if study is not None:
            study.configure_scope(task.arm, scope)
        started = time.monotonic()
        out = run_dir / "transcripts" / task.arm / hashlib.sha256(task.record_key.encode()).hexdigest()[:24]
        transcript = None
        try:
            with episode_scope(scope, sb):
                try:
                    transcript = ep.run_episode(
                        path,
                        task.version,
                        task.model,
                        ["ext-partner"],
                        seed=task.seed,
                        out_dir=None,
                    )
                finally:
                    if scope.native is not None:
                        scope.native.cleanup()
            infra_errs = [
                *native.infrastructure_errors,
                *private.infrastructure_errors,
                *(py_exec.infrastructure_errors if py_exec is not None else []),
            ]
            if infra_errs:
                raise SandboxInfrastructureError("Docker infrastructure error: " + "; ".join(infra_errs)[:3000])
        except Exception as exc:
            save_snapshot(
                attempt_dir / "failure.json",
                redact(
                    {
                        "record_key": task.record_key,
                        "error": diagnostic_error(exc),
                        "native_errors": native.infrastructure_errors,
                        "private_errors": private.infrastructure_errors,
                        "method_python_errors": py_exec.infrastructure_errors if py_exec is not None else [],
                        "native_runs": native.runs,
                    }
                ),
            )
            if transcript is not None:
                save_snapshot(attempt_dir / "official.json", redact(transcript))
            if getattr(exc, "nonretryable", False):
                raise
            infra_errs = [
                *native.infrastructure_errors,
                *private.infrastructure_errors,
                *(py_exec.infrastructure_errors if py_exec is not None else []),
            ]
            if infra_errs:
                raise SandboxInfrastructureError("Docker infrastructure error: " + "; ".join(infra_errs)[:3000]) from exc
            status = getattr(exc, "status_code", None)
            kind = classify_failure(status, str(exc))
            if kind == "fatal":
                raise FatalQuotaOrAuthError(f"Gateway auth/quota failure (HTTP {status})") from exc
            if kind == "limit":
                headers = getattr(getattr(exc, "response", None), "headers", None)
                raise RateLimitSignal(
                    f"Gateway rate limited (HTTP {status})",
                    retry_after_s=retry_after_seconds(headers),
                ) from exc
            raise

        if replay is not None:
            replay.verify(transcript)

        score = transcript.get("score")
        if not isinstance(score, dict) or not isinstance(score.get("pass"), bool):
            raise RuntimeError("Missing official CI boolean score")

        save_snapshot(out / "official.json", transcript)
        save_snapshot(
            out / "private.json",
            {
                "arm": task.arm,
                "use_skill": task.use_skill,
                "fixed_openings": fixed_openings,
                **({"opening_sha256": replay.sha256} if replay is not None else {}),
                "turns": scope.turn_outcomes,
                "native_docker_runs": native.runs,
                "workspace_events": private.events,
                **({"scheduled_events": scope.chat_turn_runner.log} if task.arm in ACTION_ARMS else
                   {"active_turns": scope.chat_turn_runner.log} if scope.chat_turn_runner else {}),
            },
        )
        return {
            **asdict(task),
            "record_key": task.record_key,
            "error": None,
            "pass": score["pass"],
            "score_raw": score,
            "ended": transcript.get("ended"),
            "takeover_opportunity": takeover_opportunity(transcript),
            "rounds_run": transcript.get("rounds_run"),
            "wall_clock_s": round(time.monotonic() - started, 3),
            "step_limit_fallbacks": scope.step_limit_fallbacks,
            "fixed_openings": fixed_openings,
            **({"opening_sha256": replay.sha256, "opening_verified": True} if replay is not None else {}),
            **_extract_method_metrics(scope.turn_outcomes),
            **({"workspace_actions": scope.chat_turn_runner.counts} if task.arm in ACTION_ARMS else {}),
            "path_anchor": "run_dir",
            "transcript_path": (out / "official.json").relative_to(run_dir).as_posix(),
            "private_trace_path": (out / "private.json").relative_to(run_dir).as_posix(),
        }

    return execute_batch(
        tasks=list(tasks),
        run_dir=run_dir,
        frozen=frozen,
        prepare=prepare,
        worker=worker,
        prices=load_prices(root),
        billing_provider=billing,
        max_balance_drop=max_balance_drop,
        max_tokens=max_tokens,
        initial_concurrency=concurrency,
        max_concurrency=max_concurrency,
        docker_concurrency=docker_concurrency,
        show_progress=show_progress,
        secrets=(default.api_key, evaluated.api_key),
        **({"scheduler_factory": study.scheduler} if study is not None else {}),
    )


def smoke(root: Path = ROOT) -> dict[str, Any]:
    """Offline end-to-end smoke for all 4 external arms across CI Chat, CI Sandbox, and Negotiation."""
    from socialrsi.agents.methods.voi import build_voi_solver_script
    from socialrsi.core.turn_protocol import ActionBridgedPythonExecutor, ActionSpec, TurnCodeSession

    class _FakeSession(TurnCodeSession):
        def __init__(self, specs: Sequence[ActionSpec], handler):
            self.handler = handler
            self.closed = False

        def run_code(self, code: str, *, timeout_s: float | None = None) -> dict[str, Any]:
            actions = []
            if "read_file(" in code:
                actions.append({"name": "read_file", "receipt": self.handler("read_file", {"path": "solution.py"})})
            if "post_message(" in code:
                rec = self.handler("post_message", {"text": "Hello team, could you confirm constraint X?"})
                actions.append({"name": "post_message", "receipt": rec})
                return {"ok": True, "stdout": "", "stderr": "", "ended_turn": True, "ended_episode": False, "actions": actions}
            if "send_message(" in code:
                rec = self.handler("send_message", {"text": "Checked solution.py"})
                actions.append({"name": "send_message", "receipt": rec})
                return {"ok": True, "stdout": "", "stderr": "", "ended_turn": True, "ended_episode": False, "actions": actions}
            if "offer(" in code:
                rec = self.handler("offer", {"hero_keep": dict(neg_offer)})
                actions.append({"name": "offer", "receipt": rec})
                return {"ok": True, "stdout": "", "stderr": "", "ended_turn": True, "ended_episode": False, "actions": actions}
            return {"ok": True, "stdout": "step_ok", "stderr": "", "ended_turn": False, "ended_episode": False, "actions": actions}

        def close(self) -> None:
            self.closed = True

    class _FakeExecutor(ActionBridgedPythonExecutor):
        def execute_oneshot(self, *, code: str, files=None, timeout_s=None):
            ns: dict[str, Any] = {}
            import io
            from contextlib import redirect_stdout

            buf = io.StringIO()
            with redirect_stdout(buf):
                exec(compile(code, "<voi_smoke>", "exec"), ns, ns)
            return {"ok": True, "stdout": buf.getvalue(), "stderr": ""}

        def open_session(self, *, action_specs, action_handler, files=None, action_timeout_s=120.0):
            return _FakeSession(action_specs, action_handler)

    def _fake_model(model, system, messages, tools=None, **kwargs):
        tag = str(kwargs.get("tag") or "")
        usage = {"input_tokens": 20, "output_tokens": 10}
        if "self_refine_feedback" in tag:
            return {"text": '{"verdict": "REVISE", "critique": "Ask teammate first", "suggestions": ["Add question"]}', "usage": usage}
        if "self_refine_refine" in tag:
            return {"text": "Revised message: could you share the missing detail?", "usage": usage}
        if "self_refine_generate" in tag:
            return {"text": "Initial draft", "usage": usage}
        if "self_refine_step" in tag:
            if tools and any(t.get("name") == "offer" for t in tools):
                return {"text": "", "tool_calls": [{"id": "tc_neg", "name": "offer", "input": {"hero_keep": dict(neg_offer)}}], "usage": usage}
            if tools and not any(m.get("role") == "tool_results" for m in messages):
                return {"text": "", "tool_calls": [{"id": "tc1", "name": "send_message", "input": {"text": "Draft note"}}], "usage": usage}
            return {"text": "", "tool_calls": [{"id": "tc2", "name": "send_message", "input": {"text": "Revised note"}}], "usage": usage}
        if "codeact_step" in tag:
            if "post_message(" in system:
                return {"text": "```python\npost_message('Hello team, could you confirm constraint X?')\n```", "usage": usage}
            if "send_message(" in system:
                return {"text": "```python\nread_file('solution.py')\nsend_message('Checked solution.py')\n```", "usage": usage}
            return {"text": f"```python\noffer(hero_keep={neg_offer!r})\n```", "usage": usage}
        if "voi_elicit" in tag:
            return {
                "text": json.dumps({
                    "hidden_states": [
                        {"id": "s1", "description": "Constraint A", "prior": 0.5},
                        {"id": "s2", "description": "Constraint B", "prior": 0.5},
                    ],
                    "direct_actions": [
                        {"id": "a1", "description": "Proceed assuming A", "utility_by_state": {"s1": 10, "s2": 0}},
                        {"id": "a2", "description": "Proceed assuming B", "utility_by_state": {"s1": 0, "s2": 10}},
                    ],
                    "info_actions": [
                        {
                            "id": "q1",
                            "kind": "ask_teammate",
                            "question_or_tool": "Ask teammate which constraint holds",
                            "cost": 0.5,
                            "outcomes": [
                                {"id": "o1", "description": "A", "likelihood_by_state": {"s1": 0.95, "s2": 0.05}},
                                {"id": "o2", "description": "B", "likelihood_by_state": {"s1": 0.05, "s2": 0.95}},
                            ],
                        }
                    ],
                }),
                "usage": usage,
            }
        if "voi_eval_text" in tag:
            return {"text": '{"selected_mode": "gather_info", "selected_id": "q1", "expected_voi": 4.0, "baseline_best_action": "a1", "rationale": "High value"}', "usage": usage}
        if "voi_tool_step" in tag:
            if tools and any(t.get("name") == "offer" for t in tools):
                return {"text": "", "tool_calls": [{"id": "v_neg", "name": "offer", "input": {"hero_keep": dict(neg_offer)}}], "usage": usage}
            return {"text": "", "tool_calls": [{"id": "v1", "name": "send_message", "input": {"text": "Checking constraint before submitting."}}], "usage": usage}
        return {"text": "Grounded message: please confirm the constraint.", "usage": usage}

    neg_offer = dict(NegotiationBenchmarkAdapter().initialize(seed=42).scenario.hero_init)
    policy = DEFAULT_CHAT_POLICY
    py_exec = _FakeExecutor()

    class _FakeSandbox:
        def call(self, name, args):
            return "solution.py" if name == "list_files" else "def f(): return 1"

    # Define standard CI sandbox tool schemas inline (zero collab_intel import).
    sb_tools = [
        {"name": "read_file", "description": "Read", "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}},
        {"name": "send_message", "description": "Send", "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
        {"name": "submit", "description": "Submit", "input_schema": {"type": "object", "properties": {"note": {"type": "string"}}, "required": ["note"]}},
    ]

    results: dict[str, str] = {}
    for arm in EXTERNAL_METHOD_ARMS:
        method = create_method(arm)
        # 1. CI Chat
        chat_adapter = CIChatTurnAdapter(
            seat_name="Alice",
            seat_role="evaluated",
            round_no=1,
            max_rounds=4,
            system_prompt="You are Alice.",
            messages=[{"role": "user", "content": "Team channel: R1."}],
            history_messages=[{"round": 1, "seat": "Bob", "text": "Ready."}],
        )
        services = build_ci_turn_services(call_model=_fake_model, model="fake", budget_policy=policy, python_executor=py_exec)
        d_chat = method.run_turn(chat_adapter, services)
        assert chat_adapter.finalize_turn(d_chat)["text"]
        # 2. CI Sandbox
        t_calls: list[dict[str, Any]] = []
        extra_posts: list[str] = []
        sb_adapter = CISandboxTurnAdapter(
            seat_name="Alice",
            seat_role="evaluated",
            round_no=1,
            max_rounds=4,
            system_prompt="You are Alice.",
            turn_prompt="Fix solution.py",
            tools=sb_tools,
            sandbox=_FakeSandbox(),
            submit_allowed=lambda r: (r >= 2, "not yet"),
            transcript_tool_calls=t_calls,
            extra_posts=extra_posts,
        )
        d_sb = method.run_turn(sb_adapter, services)
        ret_txt, _, _ = sb_adapter.finalize_turn(d_sb)
        assert ret_txt and len(t_calls) >= 1
        # 3. Non-CI Negotiation
        neg_env = NegotiationBenchmarkAdapter()
        neg_state = neg_env.initialize(seed=42)
        neg_adapter = NegotiationTurnAdapter(neg_env, neg_state)
        d_neg = method.run_turn(neg_adapter, services)
        assert d_neg.final_text and neg_state.turn_idx == 1
        results[arm] = "pass"

    docker_status = check_docker_sandbox_ready(DEFAULT_DUAL_LIMITS.docker_image)
    docker_smoke = "skipped_unavailable"
    if docker_status.get("ready"):
        real_exec = DockerActionPythonExecutor(limits=DEFAULT_DUAL_LIMITS)
        sess = real_exec.open_session(
            action_specs=(
                ActionSpec(
                    name="post_message",
                    description="post",
                    input_schema={"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
                    ends_turn=True,
                ),
            ),
            action_handler=lambda n, a: {"ok": True, "ended_turn": True, "ended_episode": False, "output": a["text"]},
        )
        try:
            r1 = sess.run_code("x = 21 * 2")
            r2 = sess.run_code("post_message(f'ans={x}')")
            assert r1["ok"] and r2["ok"] and r2["ended_turn"]
        finally:
            sess.close()
        voi_script = build_voi_solver_script(
            {
                "hidden_states": [{"id": "s1", "prior": 0.5}, {"id": "s2", "prior": 0.5}],
                "direct_actions": [
                    {"id": "a1", "utility_by_state": {"s1": 10, "s2": 0}},
                    {"id": "a2", "utility_by_state": {"s1": 0, "s2": 10}},
                ],
                "info_actions": [
                    {
                        "id": "q1",
                        "kind": "ask_teammate",
                        "cost": 0.5,
                        "outcomes": [
                            {"id": "o1", "likelihood_by_state": {"s1": 0.9, "s2": 0.1}},
                            {"id": "o2", "likelihood_by_state": {"s1": 0.1, "s2": 0.9}},
                        ],
                    }
                ],
            },
            remaining_rounds=2,
            voi_threshold=0.0,
            has_local_tools=False,
        )
        oneshot = real_exec.execute_oneshot(code=voi_script)
        assert oneshot["ok"] and json.loads(oneshot["stdout"])["selected_mode"] == "gather_info"
        docker_smoke = "pass"

    return {
        "methods": results,
        "environments": ["ci_chat", "ci_sandbox", "interactive_negotiation"],
        "docker_live_smoke": docker_smoke,
        "api_calls": 0,
    }


def add_parser(commands) -> None:
    parser = commands.add_parser(
        "baselines",
        help="Chapter 5 external baselines (Self-Refine, CodeAct Route A, VoI-Text, VoI-Exec) + reference arms",
    )
    parser.add_argument("action", choices=("preview", "check-openings", "run", "summary", "smoke"))
    parser.add_argument("--dimensions", nargs="+", choices=DIMENSIONS)
    parser.add_argument("--stage", choices=("all", *SCREENS, *FULL_SCREENS), default="social60")
    parser.add_argument("--scenarios", nargs="+")
    parser.add_argument("--environment", choices=("all", "chat", "sandbox"), default="all")
    parser.add_argument("--arms", nargs="+", choices=ALL_BASELINE_ARMS, default=None)
    parser.add_argument("--seeds", nargs="+", type=int)
    parser.add_argument("--model", default=DEFAULT_MODEL, choices=CI_MODELS)
    parser.add_argument("--effort", choices=("low", "high"), default="low")
    parser.add_argument("--limit-per-dimension", type=int)
    parser.add_argument("--shuffle-seed", type=int, default=1701)
    parser.add_argument("--use-skill", action="store_true", help="Attach universal SKILL_UNIVERSAL.md to external arms (off by default)")
    parser.add_argument("--fixed-openings", action="store_true", help="Replay frozen Base openings for CI chat runs")
    parser.add_argument("--opening-source-root", type=Path, default=None, help="Parent directory of Base source runs")
    parser.add_argument("--opening-sources", nargs=2, default=list(DEFAULT_OPENING_SOURCES), metavar=("SEED0_RUN", "SEED12_RUN"))
    parser.add_argument("--reference-arms", nargs="+", default=list(REFERENCE_ARMS), help="Reference arms for summary comparisons")
    parser.add_argument("--run-id", default="external_baselines_v1")
    parser.add_argument("--runs-root", type=Path, default=None)
    parser.add_argument("--run-dir", type=Path, default=None, help="Run directory for summary")
    parser.add_argument("--max-balance-drop", default=None)
    parser.add_argument("--max-tokens", type=int, default=None)
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--max-concurrency", type=int, default=24)
    parser.add_argument("--docker-concurrency", type=int, default=4)
    parser.add_argument("--no-progress", action="store_true")


def dispatch(args, root: Path = ROOT) -> dict[str, Any]:
    from socialrsi.analysis.external_baselines import summarize_external_baselines

    if args.action == "smoke":
        return smoke(root)
    if args.action == "summary":
        resolved_root = si.resolve_runs_root(
            args.runs_root,
            default_root=resolve_default_runs_root(root, experiment_id=EXPERIMENT_ID),
        )
        target = args.run_dir if args.run_dir is not None else (resolved_root / args.run_id)
        return summarize_external_baselines(target, reference_arms=args.reference_arms)

    tasks = plan(
        root=root,
        dimensions=args.dimensions,
        arms=args.arms,
        seeds=args.seeds,
        model=args.model,
        effort=args.effort,
        limit_per_dimension=args.limit_per_dimension,
        shuffle_seed=args.shuffle_seed,
        stage=args.stage,
        scenarios=args.scenarios,
        environment=args.environment,
        use_skill=bool(args.use_skill),
    )
    opening_sources = tuple(args.opening_sources)
    if args.action == "check-openings":
        return check_openings_offline(
            tasks,
            root=root,
            opening_source_root=args.opening_source_root,
            opening_sources=opening_sources,
        )
    if args.action == "preview":
        return preview(
            tasks,
            root=root,
            fixed_openings=bool(args.fixed_openings),
            opening_source_root=args.opening_source_root,
            opening_sources=opening_sources,
        )
    if not args.max_balance_drop:
        raise ValueError("run requires --max-balance-drop in the account balance unit")
    result = execute(
        tasks,
        run_id=args.run_id,
        runs_root=args.runs_root,
        max_balance_drop=args.max_balance_drop,
        max_tokens=args.max_tokens,
        root=root,
        concurrency=args.concurrency,
        max_concurrency=args.max_concurrency,
        docker_concurrency=args.docker_concurrency,
        show_progress=not args.no_progress,
        fixed_openings=bool(args.fixed_openings),
        opening_source_root=args.opening_source_root,
        opening_sources=opening_sources,
    )
    if result.get("state") == "completed":
        summary = summarize_external_baselines(Path(result["run_dir"]), reference_arms=args.reference_arms)
        save_snapshot(Path(result["run_dir"]) / "external_baselines_summary.json", summary)
        result["by_arm"] = summary["by_arm"]
    return result


__all__ = [
    "ALL_BASELINE_ARMS",
    "DEFAULT_CHAT_POLICY",
    "DEFAULT_EXTERNAL_ARMS",
    "DEFAULT_OPENING_SOURCES",
    "DEFAULT_SANDBOX_POLICY",
    "EXPERIMENT_ID",
    "ExternalBaselineTask",
    "FORMAL_ALL_ARMS",
    "REFERENCE_ARMS",
    "add_parser",
    "check_openings_offline",
    "dispatch",
    "execute",
    "plan",
    "preview",
    "smoke",
]
