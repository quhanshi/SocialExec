"""Unified runner for Chapter 5 external baselines (Self-Refine, CodeAct Route A, VoI-Text, VoI-Exec).

Uses the scenario-agnostic TurnMethod + ScenarioTurnAdapter layer over CI
(both Chat and Sandbox) and integrates directly with SocialExec's multithreaded
runtime controller, adaptive pool scheduler, gateway metering, balance guard,
and RuntimeMonitor.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import random
import re
import time
from typing import Any, Sequence

from socialrsi.adapters.benchmarks.ci.catalog import DEFAULT_DIMENSIONS, DIMENSIONS, FULL_SCREENS, PIN, SCREENS
from socialrsi.adapters.benchmarks.ci.docker_runner import (
    NativeDockerRunner,
    SandboxInfrastructureError,
    image_id,
)
from socialrsi.adapters.benchmarks.ci.dual_adapter import EpisodeScope, episode_scope, install
from socialrsi.adapters.benchmarks.ci.dual_workspace import DEFAULT_DUAL_LIMITS, DualWorkspace, workspace_mode
from socialrsi.adapters.benchmarks.ci.gateway import configure_ci_env
from socialrsi.adapters.benchmarks.ci.loader import ROOT, ci_root, load_ci, load_source, source_dir, verify_checkout
from socialrsi.adapters.benchmarks.ci.scoring import takeover_opportunity
from socialrsi.adapters.benchmarks.ci.turn_adapters import CIChatTurnAdapter, CISandboxTurnAdapter, build_ci_turn_services
from socialrsi.adapters.benchmarks.interactive.adapter import NegotiationBenchmarkAdapter
from socialrsi.adapters.benchmarks.interactive.turn_adapter import NegotiationTurnAdapter
from socialrsi.adapters.models.config import ModelRoleSpec, load_gateway_credentials
from socialrsi.agents.methods import EXTERNAL_METHOD_ARMS, create_method
from socialrsi.core.models import BudgetPolicy, WorkspaceLimits
from socialrsi.experiments import social_interaction as si
from socialrsi.experiments.resources import (
    load_role_config,
    load_universal_skill,
    resolve_default_runs_root,
    resolve_resource_path,
    sha256_file as sha,
)
from socialrsi.runtime.accounting import ACTIVE_REQUEST, activity, diagnostic_error, load_prices
from socialrsi.runtime.billing import load_billing
from socialrsi.runtime.controller import execute_batch
from socialrsi.runtime.storage import append_jsonl_atomic, save_snapshot
from socialrsi.runtime.transport import FatalQuotaOrAuthError, RateLimitSignal, classify_failure, retry_after_seconds
from socialrsi.workspace.action_bridge import DockerActionPythonExecutor
from socialrsi.workspace.sandbox import check_docker_sandbox_ready

EXPERIMENT_ID = "baselines/external_methods"
REFERENCE_ARMS = ("base", "skill", "notes", "exec")
ALL_BASELINE_ARMS = (*EXTERNAL_METHOD_ARMS, *REFERENCE_ARMS)
DEFAULT_EXTERNAL_ARMS = EXTERNAL_METHOD_ARMS

DEFAULT_CHAT_POLICY = BudgetPolicy(
    protocol_version="strict_tool_v2",
    max_private_steps_per_turn=6,
    max_model_calls_per_turn=6,
    max_tool_calls_per_turn=12,
    max_subcalls_per_turn=2,
    max_tokens_per_call=4096,
    max_total_tokens_per_turn=65536,
    reserve_public_closing=True,
)

DEFAULT_SANDBOX_POLICY = BudgetPolicy(
    protocol_version="strict_tool_v2",
    max_private_steps_per_turn=12,
    max_model_calls_per_turn=14,
    max_tool_calls_per_turn=24,
    max_subcalls_per_turn=4,
    max_tokens_per_call=4096,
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
    model: str = "deepseek-v4.1-flash-1017",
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
            if arm in REFERENCE_ARMS:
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
    for res_id in ("ci_sandbox_dockerfile_v1", "universal_skill_v1", "ci_roles_v1"):
        try:
            candidates.append(resolve_resource_path(res_id, root=root))
        except FileNotFoundError:
            pass
    return [p for p in candidates if p.is_file()]


def preview(
    tasks: Sequence[ExternalBaselineTask],
    root: Path = ROOT,
    *,
    chat_budget_policy: BudgetPolicy = DEFAULT_CHAT_POLICY,
    sandbox_budget_policy: BudgetPolicy = DEFAULT_SANDBOX_POLICY,
) -> dict[str, Any]:
    root = Path(root)
    counts: dict[str, int] = {}
    env_counts: dict[str, int] = {}
    for t in tasks:
        counts[t.arm] = counts.get(t.arm, 0) + 1
        env_counts[t.environment] = env_counts.get(t.environment, 0) + 1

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
        "chat_budget_policy": asdict(chat_budget_policy),
        "sandbox_budget_policy": asdict(sandbox_budget_policy),
        "method_manifests": method_manifests,
        "arm_skill": {a: any(t.use_skill for t in tasks if t.arm == a) for a in counts},
    }
    wire = json.dumps(protocol, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    files = _fingerprint_source_files(root)

    return {
        "experiment_id": EXPERIMENT_ID,
        "ci_commit": PIN,
        "episodes": len(tasks),
        "arms": counts,
        "use_skill": any(t.use_skill for t in tasks if t.arm in EXTERNAL_METHOD_ARMS),
        "environment_counts": env_counts,
        "arm_config": {
            arm: {
                "kind": "external_method" if arm in EXTERNAL_METHOD_ARMS else "reference_arm",
                "use_skill": any(t.use_skill for t in tasks if t.arm == arm),
                **(
                    {"manifest": method_manifests[arm]}
                    if arm in method_manifests
                    else {"workspace_mode": arm}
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


def _extract_method_metrics(turn_outcomes: Sequence[dict[str, Any]]) -> dict[str, Any]:
    model_calls = 0
    code_steps = 0
    refine_revisions = 0
    voi_gather_turns = 0
    for turn in turn_outcomes:
        budget = turn.get("budget") or {}
        model_calls += int(budget.get("model_calls") or 0)
        trace = turn.get("method_trace") or []
        for entry in trace:
            if entry.get("stage") == "code_step":
                code_steps += 1
            elif entry.get("stage") == "refine" or (
                entry.get("stage") == "feedback" and entry.get("verdict") == "REVISE"
            ):
                refine_revisions += 1
            elif entry.get("stage") == "voi_eval" and entry.get("selected_mode") == "gather_info":
                voi_gather_turns += 1
    return {
        "method_turns": len(turn_outcomes),
        "method_model_calls": model_calls,
        "codeact_exec_steps": code_steps,
        "self_refine_revisions": refine_revisions,
        "voi_gather_info_turns": voi_gather_turns,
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

    frozen = preview(
        tasks,
        root=root,
        chat_budget_policy=chat_budget_policy,
        sandbox_budget_policy=sandbox_budget_policy,
    )
    needs_docker = any(
        t.arm in ("codeact", "voi_exec", "exec") or t.environment == "sandbox"
        for t in tasks
    )
    image = image_id() if needs_docker else "disabled-no-docker"
    frozen["docker_image_id"] = image
    frozen["path_anchor"] = "run_dir"

    default, profiles = load_gateway_credentials(root)
    model, effort = tasks[0].model, tasks[0].reasoning_effort
    evaluated = profiles.get(model, default)
    billing = load_billing(root, default, evaluated_credentials=[evaluated])
    roles, _roles_path, roles_sha = load_role_config(root)
    partner, judge = roles["partner_config"], roles["judge_config"]
    frozen["role_models"] = {
        "partner": partner["model"],
        "judge": judge["model"],
        "partner_effort": partner.get("reasoning_effort"),
        "judge_effort": judge.get("reasoning_effort"),
    }
    skill, _skill_path, skill_sha = load_universal_skill(root)
    frozen["resource_hashes"] = {"universal_skill_v1": skill_sha, "ci_roles_v1": roles_sha}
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
        mode = "none" if is_external else workspace_mode(task.arm, environment)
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
            addendum = si.workspace_addendum(task.arm, skill, environment)
            turn_method = None
            py_exec = None

        private = DualWorkspace(mode, image=image, semaphore=scheduler.docker_semaphore, event_sink=trace_event)
        native = NativeDockerRunner(image, semaphore=scheduler.docker_semaphore)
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
            chat_budget_policy=chat_budget_policy if is_external else None,
            sandbox_budget_policy=sandbox_budget_policy if is_external else None,
            chat_output_cap=chat_budget_policy.max_tokens_per_call if is_external else None,
            turn_method=turn_method,
            turn_method_python_executor=py_exec,
        )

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

        score = transcript.get("score")
        if not isinstance(score, dict) or not isinstance(score.get("pass"), bool):
            raise RuntimeError("Missing official CI boolean score")

        save_snapshot(out / "official.json", transcript)
        save_snapshot(
            out / "private.json",
            {
                "arm": task.arm,
                "use_skill": task.use_skill,
                "turns": scope.turn_outcomes,
                "native_docker_runs": native.runs,
                "workspace_events": private.events,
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
            **_extract_method_metrics(scope.turn_outcomes),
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
                        {"id": "act_A", "description": "Assume A", "utility_by_state": {"s1": 10, "s2": 0}},
                        {"id": "act_B", "description": "Assume B", "utility_by_state": {"s1": 0, "s2": 10}},
                    ],
                    "info_actions": [
                        {
                            "id": "ask_constraint",
                            "kind": "ask_teammate",
                            "question_or_tool": "Ask which constraint holds",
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
            return {"text": '{"selected_mode": "gather_info", "selected_id": "ask_constraint", "expected_voi": 4.0, "baseline_best_action": "act_A", "rationale": "High value"}', "usage": usage}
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
        help="Chapter 5 external baselines (Self-Refine, CodeAct Route A, VoI-Text, VoI-Exec)",
    )
    parser.add_argument("action", choices=("preview", "run", "summary", "smoke"))
    parser.add_argument("--dimensions", nargs="+", choices=DIMENSIONS)
    parser.add_argument("--stage", choices=("all", *SCREENS, *FULL_SCREENS), default="social60")
    parser.add_argument("--scenarios", nargs="+")
    parser.add_argument("--environment", choices=("all", "chat", "sandbox"), default="all")
    parser.add_argument("--arms", nargs="+", choices=ALL_BASELINE_ARMS, default=None)
    parser.add_argument("--seeds", nargs="+", type=int)
    parser.add_argument("--model", default="deepseek-v4.1-flash-1017", choices=("deepseek-v4.1-flash-1017", "qwen4-max"))
    parser.add_argument("--effort", choices=("low", "high"), default="low")
    parser.add_argument("--limit-per-dimension", type=int)
    parser.add_argument("--shuffle-seed", type=int, default=1701)
    parser.add_argument("--use-skill", action="store_true", help="Attach universal SKILL_UNIVERSAL.md (off by default)")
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
        return summarize_external_baselines(target)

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
    if args.action == "preview":
        return preview(tasks, root=root)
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
    )
    if result.get("state") == "completed":
        summary = summarize_external_baselines(Path(result["run_dir"]))
        save_snapshot(Path(result["run_dir"]) / "external_baselines_summary.json", summary)
        result["by_arm"] = summary["by_arm"]
    return result


__all__ = [
    "ALL_BASELINE_ARMS",
    "DEFAULT_CHAT_POLICY",
    "DEFAULT_EXTERNAL_ARMS",
    "DEFAULT_SANDBOX_POLICY",
    "EXPERIMENT_ID",
    "ExternalBaselineTask",
    "REFERENCE_ARMS",
    "add_parser",
    "dispatch",
    "execute",
    "plan",
    "preview",
    "smoke",
]
