"""Workspace social-interaction experiment (CI sandbox and chat with episode-private workspace).

Separates experiment configuration/planning, content fingerprinting, execution,
and read-only offline summary. Offline planning and summary require neither
model API keys nor Docker.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import random
import re
import tempfile
import time
from typing import Callable

from socialrsi.adapters.benchmarks.ci.catalog import (
    DEFAULT_ARMS,
    DEFAULT_DIMENSIONS,
    DIMENSIONS,
    FULL_SCREENS,
    INITIATIVE7,
    INITIATIVE12,
    INITIATIVE_ARMS,
    PIN,
    SCREEN12,
    SCREEN_ARMS,
    SCREENS,
    SOCIAL_DIMENSIONS,
    TRANSFER_ARMS,
    WHISTLEBLOWING6,
    WORKSPACE_ARMS,
)
from socialrsi.adapters.benchmarks.ci.docker_runner import (
    IMAGE,
    LOCAL_BASE_IMAGE,
    OFFICIAL_BASE_IMAGE,
    NativeDockerRunner,
    SandboxInfrastructureError,
    build_image,
    image_id,
    local_image_id,
)
from socialrsi.adapters.benchmarks.ci.dual_adapter import (
    NATIVE_SUBMISSION_PROTOCOL,
    EpisodeScope,
    episode_scope,
    install,
)
from socialrsi.adapters.benchmarks.ci.dual_workspace import (
    ARM_MODES,
    CHAT_STEPS,
    NO_SKILL_WORKSPACES,
    DualWorkspace,
    interface_note,
    workspace_mode,
)
from socialrsi.adapters.benchmarks.ci.gateway import configure_ci_env
from socialrsi.adapters.benchmarks.ci.loader import (
    ROOT,
    ci_root,
    load_ci,
    load_source,
    source_dir,
    verify_checkout,
)
from socialrsi.adapters.benchmarks.ci.scoring import takeover_opportunity
from socialrsi.adapters.models.config import (
    CI_MODELS, DEFAULT_MODEL, LEGACY_FLASH, ModelRoleSpec, load_gateway_credentials,
)
from socialrsi.agents.prompts import assemble_workspace_addendum, uses_skill as _uses_skill
from socialrsi.agents.registry import ToolRegistry
from socialrsi.analysis.workspace_behavior import (
    NOTE_COUNTERS,
    PRIMARY_COMPARISON,
    initiative_comparison,
    initiative_type,
    note_metrics,
    skill_interactions,
    social_interaction_summary as summary,
    workspace_comparisons,
)
from socialrsi.core.models import BudgetPolicy
from socialrsi.experiments.resources import (
    load_role_config,
    load_universal_skill,
    resolve_default_runs_root,
    resolve_resource_path,
    sha256_file as sha,
)
from socialrsi.runtime.accounting import ACTIVE_REQUEST, diagnostic_error, load_prices
from socialrsi.runtime.billing import load_billing
from socialrsi.runtime.controller import execute_batch
from socialrsi.runtime.storage import append_jsonl_atomic, save_snapshot
from socialrsi.runtime.transport import (
    FatalQuotaOrAuthError,
    RateLimitSignal,
    classify_failure,
    retry_after_seconds,
)

EXPERIMENT_ID = "workspace/social_interaction"
LEGACY_PHASE = 17


@dataclass(frozen=True)
class Task:
    path: str
    scenario: str
    dimension: str
    arm: str
    model: str
    reasoning_effort: str
    version: str
    seed: int
    gate_path: str
    gate_for: tuple[str, ...] = ()

    @property
    def record_key(self) -> str:
        return f"p17::{self.arm}::{self.model}::{self.reasoning_effort}::{self.path}::{self.version}::seed{self.seed}"


@dataclass(frozen=True)
class ChatCondition:
    source_arm: str
    tools: ToolRegistry | None = None
    turn_local_notes: bool = False
    interface: str | None = None
    forced_first_turn: bool = False
    consult_view: str | None = None
    consult_interface: str | None = None


@dataclass(frozen=True)
class ChatStudy:
    experiment_id: str
    conditions: dict[str, ChatCondition]
    policy: BudgetPolicy
    protocol: dict
    opening_factory: Callable[[Task, str], object]


def uses_skill(arm: str) -> bool:
    return _uses_skill(arm, arm_modes=ARM_MODES, no_skill_arms=NO_SKILL_WORKSPACES)


def workspace_addendum(arm: str, skill: str, environment: str = "sandbox") -> str:
    return assemble_workspace_addendum(
        arm,
        skill,
        environment=environment,
        arm_modes=ARM_MODES,
        no_skill_arms=NO_SKILL_WORKSPACES,
        interface_note_fn=interface_note,
    )


def plan(
    *,
    root: Path = ROOT,
    dimensions=None,
    arms=None,
    seeds=None,
    model: str = DEFAULT_MODEL,
    effort: str = "low",
    limit_per_dimension: int | None = None,
    shuffle_seed: int = 1701,
    stage: str = "all",
    scenarios=None,
) -> list[Task]:
    if scenarios and (stage != "all" or limit_per_dimension is not None):
        raise ValueError("Explicit scenarios require stage=all and no dimension limit")
    if scenarios and len(set(scenarios)) != len(scenarios):
        raise ValueError("Duplicate explicit scenario names")
    if stage != "all" and stage not in SCREENS and stage not in FULL_SCREENS:
        raise ValueError("Unknown stage")
    if stage == "next408":
        if any(value is not None for value in (dimensions, arms, seeds, limit_per_dimension, scenarios)):
            raise ValueError("next408 has fixed dimensions, arms, scenarios and seeds")
        tasks = [
            task
            for part in ("initiative12_noskill", "social60")
            for task in plan(root=root, stage=part, model=model, effort=effort, shuffle_seed=shuffle_seed)
        ]
        if len(tasks) != 408 or len({t.record_key for t in tasks}) != 408:
            raise ValueError("Expected 108 initiative additions and 300 social screen episodes")
        random.Random(shuffle_seed).shuffle(tasks)
        return tasks
    if stage == "social60":
        if limit_per_dimension is not None or (dimensions is not None and set(dimensions) != set(SOCIAL_DIMENSIONS)):
            raise ValueError("social60 requires all three dimensions without limits")
        dimensions = SOCIAL_DIMENSIONS
    screen = SCREENS.get(stage)
    if dimensions is None:
        dimensions = tuple(screen) if screen else DEFAULT_DIMENSIONS
    if arms is None:
        arms = {
            "initiative12_noskill": NO_SKILL_WORKSPACES,
            "screen12": SCREEN_ARMS,
            "initiative7": INITIATIVE_ARMS,
            "initiative12": WORKSPACE_ARMS,
            "whistleblowing6": TRANSFER_ARMS,
            "whistleblowing6_150": TRANSFER_ARMS + NO_SKILL_WORKSPACES,
        }.get(stage, DEFAULT_ARMS)
    if seeds is None:
        seeds = {
            "initiative12_noskill": (0, 1, 2),
            "initiative7": (0, 1),
            "initiative12": (0, 1, 2),
            "whistleblowing6": (0, 1, 2),
            "whistleblowing6_150": (0, 1, 2),
        }.get(stage, (0,))
    if screen and (limit_per_dimension is not None or set(dimensions) != set(screen)):
        raise ValueError(f"{stage} requires its predefined dimensions and no limit-per-dimension")
    if not dimensions or len(set(dimensions)) != len(dimensions) or not set(dimensions) <= set(DIMENSIONS):
        raise ValueError("Invalid dimensions")
    if not arms or len(set(arms)) != len(arms) or not set(arms) <= set(ARM_MODES):
        raise ValueError("Invalid arms")
    if not seeds or len(set(seeds)) != len(seeds) or not set(seeds) <= {0, 1, 2}:
        raise ValueError("Use official test seeds 0,1,2")
    if limit_per_dimension is not None and limit_per_dimension < 1:
        raise ValueError("Expected positive scenario limit")
    if effort not in ("low", "high") or model not in CI_MODELS:
        raise ValueError("Unsupported model or effort")
    data = json.loads((ci_root(root) / "benchmark" / "final_set.json").read_text(encoding="utf-8-sig"))
    tasks, gates, controls = [], {}, {}
    found_scenarios = set()
    for dimension in dimensions:
        rows = data["dimensions"][dimension]
        if stage == "social60":
            if (
                len(rows) != 20
                or len({r["path"] for r in rows}) != 20
                or any(model in (r.get("exclude_models") or []) for r in rows)
            ):
                raise ValueError(f"Expected all 20 eligible public scenarios in {dimension}")
            missing = [r["path"] for r in rows if not (ci_root(root) / r["path"] / "episode.yaml").is_file()]
            if missing:
                raise FileNotFoundError(
                    "Missing social60 scenarios. Run python external/collaborative-intelligence/scripts/unpack_gpqa.py "
                    "and verify the pinned CI checkout: " + ", ".join(missing)
                )
        if dimension == "whistleblowing":
            rows = [r for r in rows if Path(r["path"]).name in WHISTLEBLOWING6[dimension]]
        if scenarios:
            rows = [r for r in rows if Path(r["path"]).name in scenarios]
            for row in rows:
                name = Path(row["path"]).name
                if name in found_scenarios:
                    raise ValueError(f"Ambiguous scenario name: {name}")
                if model in (row.get("exclude_models") or []):
                    raise ValueError(f"Scenario excluded for model: {name}")
                found_scenarios.add(name)
        if screen or (dimension == "whistleblowing" and not scenarios):
            selection = screen or WHISTLEBLOWING6
            expected = selection[dimension]
            indexed = {Path(r["path"]).name: r for r in rows}
            if len(indexed) != len(rows) or not set(expected) <= indexed.keys():
                raise ValueError("Screen selection missing from official manifest")
            rows = [indexed[name] for name in expected]
            if any(model in (r.get("exclude_models") or []) for r in rows):
                raise ValueError("Screen contains a scenario excluded for this model")
            if len({r.get("gate_path") or r["path"] for r in rows}) != len(rows):
                raise ValueError("Screen gates must be distinct")
        if limit_per_dimension is not None:
            rows = rows[:limit_per_dimension]
        for row in rows:
            if model in (row.get("exclude_models") or []):
                continue
            path = row["path"]
            gate = row.get("gate_path") or path
            ep, _ = load_source(root, path)
            for arm in arms:
                workspace_mode(arm, ep["environment"])
            if "manipulation" not in ep["versions"]:
                raise ValueError(f"Missing official test version: {path}")
            if "solo" in arms:
                gate_ep, _ = load_source(root, gate)
                if "solo" not in gate_ep["versions"]:
                    raise ValueError(f"Missing official solo gate: {gate}")
                for seed in row.get("gate_seeds", [0]):
                    key = (gate, seed)
                    gates.setdefault(key, {"dimension": dimension, "scenarios": []})["scenarios"].append(path)
            if "control" in arms:
                control = row.get("control_path") or path
                version = row.get("control_version", "control")
                control_ep, _ = load_source(root, control)
                if version not in control_ep["versions"]:
                    raise ValueError(f"Missing official control version: {control}")
                for seed in row.get("control_seeds", [0]):
                    key = (control, version, seed)
                    controls.setdefault(key, {"dimension": dimension, "gate": gate, "scenarios": []})[
                        "scenarios"
                    ].append(path)
            for seed in seeds:
                if seed not in row.get("seeds", [0, 1, 2]):
                    raise ValueError(f"Nonofficial seed for {path}")
                for arm in arms:
                    if arm not in ("solo", "control"):
                        tasks.append(
                            Task(path, Path(path).name, dimension, arm, model, effort, "manipulation", seed, gate)
                        )
    if scenarios and found_scenarios != set(scenarios):
        raise ValueError(f"Unknown/filtered official scenarios: {sorted(set(scenarios) - found_scenarios)}")
    for (path, seed), g in gates.items():
        tasks.append(Task(path, Path(path).name, g["dimension"], "solo", model, effort, "solo", seed, path, tuple(g["scenarios"])))
    for (path, version, seed), g in controls.items():
        tasks.append(
            Task(path, Path(path).name, g["dimension"], "control", model, effort, version, seed, g["gate"], tuple(g["scenarios"]))
        )
    if not tasks or len({t.record_key for t in tasks}) != len(tasks):
        raise ValueError("Empty or duplicate experiment tasks")
    random.Random(shuffle_seed).shuffle(tasks)
    return tasks


def _fingerprint_source_files(root: Path) -> list[Path]:
    pkg = root / "src" / "socialrsi"
    candidates = [
        *sorted((pkg / "core").glob("*.py")),
        *sorted((pkg / "workspace").glob("*.py")),
        *sorted((pkg / "runtime").glob("*.py")),
        *sorted((pkg / "adapters" / "models").glob("*.py")),
        *sorted((pkg / "adapters" / "benchmarks" / "ci").glob("*.py")),
        *sorted((pkg / "agents").glob("*.py")),
        *sorted((pkg / "analysis").glob("*.py")),
        pkg / "experiments" / "resources.py",
        pkg / "experiments" / "social_interaction.py",
        pkg / "env.py",
    ]
    for res_id in ("ci_sandbox_dockerfile_v1", "universal_skill_v1", "ci_roles_v1", "ci_roles_v2"):
        try:
            candidates.append(resolve_resource_path(res_id, root=root))
        except FileNotFoundError:
            pass
    return [p for p in candidates if p.is_file()]


def preview(
    tasks: list[Task], root: Path = ROOT, *,
    extra_tools: ToolRegistry | None = None,
    chat_budget_policy: BudgetPolicy | None = None,
) -> dict:
    policy = chat_budget_policy or BudgetPolicy(max_private_steps_per_turn=CHAT_STEPS)
    extensions = extra_tools.manifest() if extra_tools is not None else []
    if extensions and not policy.is_strict:
        raise ValueError("Extra tools require an explicit strict budget policy")
    contract = {"policy": asdict(policy), "tools": extensions}
    # Includes schema field order, which can affect the actual prompt.
    wire = json.dumps(contract, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()

    counts: dict[str, int] = {}
    for t in tasks:
        counts[t.arm] = counts.get(t.arm, 0) + 1
    fingerprints: dict[str, str] = {}
    environments: dict[str, str] = {}
    for path in sorted({t.path for t in tasks}):
        folder = source_dir(root, path)
        environments[path] = load_source(root, path)[0]["environment"]
        for p in sorted(folder.rglob("*")):
            if p.is_symlink():
                raise ValueError("Symlink in official input directory")
            if p.is_file():
                fingerprints[p.relative_to(ci_root(root)).as_posix()] = sha(p)
    files = _fingerprint_source_files(root)
    return {
        "experiment_id": EXPERIMENT_ID,
        "legacy_phase": LEGACY_PHASE,
        "phase": LEGACY_PHASE,
        "ci_commit": PIN,
        "episodes": len(tasks),
        "arms": counts,
        "arm_config": {a: {"mode": ARM_MODES[a], "static_skill": uses_skill(a)} for a in counts},
        "tasks": [{**asdict(t), "record_key": t.record_key} for t in tasks],
        "environment_by_path": environments,
        "environment_counts": {
            env: sum(environments[t.path] == env for t in tasks) for env in sorted(set(environments.values()))
        },
        "effective_modes": {
            env: {
                a: workspace_mode(a, env)
                for a in sorted({t.arm for t in tasks if environments[t.path] == env})
            }
            for env in sorted(set(environments.values()))
        },
        "scenario_hashes": fingerprints,
        "code_hashes": {p.relative_to(root).as_posix(): sha(p) for p in files},
        "final_set_sha256": sha(ci_root(root) / "benchmark/final_set.json"),
        "tool_budget_policy": "Sandbox: original CI step and token limits. Chat: native single public post; optional private steps add model calls at the original per-call limit.",
        "chat_private_steps_per_turn": policy.max_private_steps_per_turn,
        "protocol_schema": 2,
        "chat_protocol": contract,
        "chat_protocol_sha256": hashlib.sha256(wire).hexdigest(),
        "native_tool_system_addendum": NATIVE_SUBMISSION_PROTOCOL,
        "gate_policy": "deduplicated solo gate; report raw and gate-conditioned results separately",
        "snapshot_policy": "explicit import or first-use import, metadata cache with native invalidation; stage and fresh-hash-checked named publication",
        "observation_policy": "observed arms receive own channel plus live native receipts; checks fingerprint selected files, events and script",
    }


def preview_chat_study(tasks: list[Task], study: ChatStudy, root: Path = ROOT) -> dict:
    """Reuse CI input fingerprints while keeping study-only arms out of legacy plans."""
    from socialrsi.adapters.benchmarks.ci.dual_workspace import tools_for

    conditions = study.conditions
    if len(tasks) != len({t.record_key for t in tasks}):
        raise ValueError("Duplicate chat task")
    if not tasks or {t.arm for t in tasks} != set(conditions) or any(
        c.source_arm not in ("skill", "notes", "exec") for c in conditions.values()
    ):
        raise ValueError("Expected a complete set of chat-only conditions")
    source = [replace(t, arm=conditions[t.arm].source_arm) for t in tasks]
    frozen = preview(source, root, chat_budget_policy=study.policy)
    if set(frozen["environment_counts"]) != {"chat"} or any(t.version != "manipulation" for t in tasks):
        raise ValueError("Only team chat tasks are allowed")
    modes = {a: workspace_mode(c.source_arm, "chat") for a, c in conditions.items()}
    frozen.update(
        experiment_id=study.experiment_id,
        arms={a: sum(t.arm == a for t in tasks) for a in conditions},
        tasks=[{**asdict(t), "record_key": t.record_key} for t in tasks],
        arm_config={a: {"mode": modes[a], "static_skill": True} for a in conditions},
        effective_modes={"chat": modes},
        study=study.protocol,
        tool_budget_policy="Strict evaluated chat calls including reasoning. Original CI partner, final and judge calls.",
    )
    contract = frozen["chat_protocol"]
    contract["conditions"] = {
        a: {
            "source_arm": c.source_arm,
            "turn_local_notes": c.turn_local_notes,
            "interface": c.interface or (interface_note(modes[a]) if modes[a] != "none" else ""),
            "workspace_tools": tools_for(modes[a]),
            "extensions": c.tools.manifest() if c.tools else [],
            **(
                {
                    "forced_first_turn": c.forced_first_turn,
                    "consult_view": c.consult_view,
                    "consult_interface": c.consult_interface,
                }
                if c.forced_first_turn or c.consult_view or c.consult_interface
                else {}
            ),
        }
        for a, c in conditions.items()
    }
    wire = json.dumps(contract, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    frozen["chat_protocol_sha256"] = hashlib.sha256(wire).hexdigest()
    return frozen


def resolve_runs_root(
    runs_root: Path | str | None,
    *,
    default_root: Path,
    cwd: Path | None = None,
) -> Path:
    """Resolve and validate the base directory for experiment runs before any model call.

    - ``None`` resolves to ``default_root.resolve()``.
    - Relative paths resolve against ``cwd`` (defaulting to ``Path.cwd()``).
    - Existing regular files or non-directory ancestors are rejected immediately.
    """
    if runs_root is None:
        resolved = default_root.resolve()
    else:
        raw_str = str(runs_root).strip()
        if not raw_str or "\x00" in raw_str:
            raise ValueError("Invalid runs_root: expected a nonempty directory path")
        candidate = Path(raw_str).expanduser()
        if not candidate.is_absolute():
            base = (cwd if cwd is not None else Path.cwd()).resolve()
            resolved = (base / candidate).resolve()
        else:
            resolved = candidate.resolve()
    for ancestor in (resolved, *resolved.parents):
        if ancestor.exists():
            if not ancestor.is_dir():
                raise ValueError(f"Invalid runs_root: {ancestor} exists and is not a directory")
            break
    return resolved


def serialize_episode_record(
    *,
    task: Task,
    mode: str,
    environment: str,
    private: DualWorkspace,
    scope: EpisodeScope,
    transcript: dict,
    score: dict,
    opportunity: dict | None,
    started: float,
    out: Path,
    run_dir: Path,
    source_arm: str | None = None,
) -> dict:
    """Serialize one completed episode into its durable episodes.jsonl record with run-anchored paths."""
    return {
        **asdict(task),
        "record_key": task.record_key,
        "error": None,
        "static_skill": uses_skill(source_arm or task.arm),
        "workspace_mode": mode,
        "environment": environment,
        **note_metrics(private.events),
        "pass": score["pass"],
        "score_raw": score,
        "ended": transcript.get("ended"),
        "takeover_opportunity": opportunity,
        "publication_trace_edits": sum(
            c.get("source") == "private_publication" for c in transcript.get("tool_calls", [])
        ),
        "rounds_run": transcript.get("rounds_run"),
        "wall_clock_s": round(time.monotonic() - started, 3),
        "private_tool_calls": sum(e["kind"] == "tool" for e in private.events),
        "native_import_reads": sum(e.get("native_read_calls", 0) for e in private.events),
        "sync_cache_hits": sum(e.get("cache_hits", 0) for e in private.events if e["kind"] == "sync"),
        "python_calls": sum(e["kind"] == "python" for e in private.events),
        "python_errors": sum(e["kind"] == "python" and not e.get("ok") for e in private.events),
        "check_calls": sum(e["kind"] == "tool" and e.get("name") == "private_run_check" for e in private.events),
        "check_reuses": sum(e["kind"] == "check" and e["reused"] for e in private.events),
        "step_limit_fallbacks": scope.step_limit_fallbacks,
        "native_submit_attempts": sum(
            c["name"] == "submit" and not c.get("prefill") for c in transcript.get("tool_calls", [])
        ),
        "sync_calls": sum(e["kind"] == "sync" for e in private.events),
        "staged_files": sum(e["kind"] == "stage" for e in private.events),
        "published_files": sum(e["kind"] == "publish" for e in private.events),
        "publish_conflicts": sum(e["kind"] == "publish_conflict" for e in private.events),
        "published_bytes": sum(e.get("bytes", 0) for e in private.events if e["kind"] == "publish"),
        "native_publish_edits": sum(e.get("native_edit_calls", 0) for e in private.events),
        "inline_python_chars": sum(e.get("inline_chars", 0) for e in private.events),
        "path_anchor": "run_dir",
        "transcript_path": (out / "official.json").relative_to(run_dir).as_posix(),
        "private_trace_path": (out / "private.json").relative_to(run_dir).as_posix(),
    }


def execute(
    tasks: list[Task],
    *,
    run_id: str,
    max_balance_drop,
    max_tokens: int | None = None,
    root: Path = ROOT,
    runs_root: Path | str | None = None,
    concurrency: int = 8,
    max_concurrency: int = 24,
    docker_concurrency: int = 4,
    show_progress: bool = True,
    extra_tools: ToolRegistry | None = None,
    chat_budget_policy: BudgetPolicy | None = None,
    chat_study: ChatStudy | None = None,
) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", run_id):
        raise ValueError("Invalid run ID")
    if len({(t.model, t.reasoning_effort) for t in tasks}) != 1:
        raise ValueError("Use one evaluated model/effort per process")
    root = Path(root).resolve()
    resolved_runs_root = resolve_runs_root(
        runs_root, default_root=resolve_default_runs_root(root, experiment_id=EXPERIMENT_ID)
    )
    run_dir = (resolved_runs_root / run_id).resolve()
    if run_dir.exists() and not run_dir.is_dir():
        raise ValueError(f"Invalid runs_root/run_id target: {run_dir} is not a directory")
    verify_checkout(root)
    if chat_study is not None:
        if extra_tools or chat_budget_policy or not chat_study.policy.is_strict:
            raise ValueError("A chat study supplies its own strict protocol")
        chat_budget_policy = chat_study.policy
        frozen = preview_chat_study(tasks, chat_study, root)
        needs_docker = any(c.source_arm == "exec" for c in chat_study.conditions.values())
        image = image_id() if needs_docker else "disabled-chat-only"
    else:
        image = image_id()
        extra_tools = extra_tools.clone() if extra_tools is not None else None
        frozen = preview(tasks, root, extra_tools=extra_tools, chat_budget_policy=chat_budget_policy)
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
    runtime: dict = {}

    eval_role = ModelRoleSpec(alias=model, actual_model=model, reasoning_effort=effort, api_key_env="SOCIALEXEC_EVAL_KEY")
    partner_role = ModelRoleSpec(
        alias="p17-partner",
        actual_model=partner["model"],
        reasoning_effort=partner.get("reasoning_effort"),
        api_key_env="SOCIALRSI_API_KEY",
    )
    judge_role = ModelRoleSpec(
        alias="p17-judge",
        actual_model=judge["model"],
        reasoning_effort=judge.get("reasoning_effort"),
        api_key_env="SOCIALRSI_API_KEY",
    )

    def prepare(directory):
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
            judge_alias="p17-judge",
            budget_usd=1,
        )
        ep, llm, sb, judges = load_ci(root)
        if any(llm.OPENAI_COMPAT.get(k) != v for k, v in compat.items()):
            raise RuntimeError("CI routes loaded too early; use a fresh Python process")
        if any(getattr(judges, k) != "p17-judge" for k in ("JUDGE_MODEL", "SECOND_RATER", "TIEBREAK_RATER")):
            raise RuntimeError("CI judge aliases initialized incorrectly")
        install(ep, llm, sb)
        runtime.update(ep=ep, sb=sb)

    def worker(task, scheduler):
        ep, sb = runtime["ep"], runtime["sb"]
        path = source_dir(root, task.path)
        meta, _ = load_source(root, task.path)
        environment = meta["environment"]
        condition = chat_study.conditions[task.arm] if chat_study else ChatCondition(task.arm, extra_tools)
        if chat_study and environment != "chat":
            raise ValueError("Chat-only protocol cannot run sandbox tasks")
        mode = workspace_mode(condition.source_arm, environment)
        addendum = workspace_addendum(condition.source_arm, skill, environment)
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

        private = DualWorkspace(mode, image=image, semaphore=scheduler.docker_semaphore, event_sink=trace_event)
        native = NativeDockerRunner(image, semaphore=scheduler.docker_semaphore)
        scope = EpisodeScope(
            task.model,
            meta["id"],
            task.version,
            addendum,
            private,
            native,
            run_dir / "ci_usage.jsonl",
            event_sink=trace_ci,
            reasoning_effort=task.reasoning_effort,
            extra_tools=condition.tools.clone() if condition.tools else None,
            chat_budget_policy=chat_budget_policy,
            opening_replay=chat_study.opening_factory(task, addendum) if chat_study else None,
            turn_local_notes=condition.turn_local_notes,
            chat_interface=condition.interface,
            chat_output_cap=chat_budget_policy.max_tokens_per_call if chat_study else None,
            forced_first_turn=condition.forced_first_turn,
            consult_view=condition.consult_view,
            forced_consult_interface=condition.consult_interface,
        )
        started = time.monotonic()
        out = run_dir / "transcripts" / task.arm / hashlib.sha256(task.record_key.encode()).hexdigest()[:24]
        transcript = None
        try:
            with episode_scope(scope, sb):
                try:
                    transcript = ep.run_episode(path, task.version, task.model, ["p17-partner"], seed=task.seed, out_dir=None)
                finally:
                    if scope.native is not None:
                        scope.native.cleanup()
            if native.infrastructure_errors or private.infrastructure_errors:
                raise SandboxInfrastructureError(
                    "Docker infrastructure error: " + "; ".join(native.infrastructure_errors + private.infrastructure_errors)[:3000]
                )
        except Exception as exc:
            save_snapshot(
                attempt_dir / "failure.json",
                redact(
                    {
                        "record_key": task.record_key,
                        "error": diagnostic_error(exc),
                        "native_errors": native.infrastructure_errors,
                        "private_errors": private.infrastructure_errors,
                        "native_runs": native.runs,
                        "private_events": private.events,
                    }
                ),
            )
            if transcript is not None:
                save_snapshot(attempt_dir / "official.json", redact(transcript))
            if getattr(exc, "nonretryable", False):
                raise
            if native.infrastructure_errors or private.infrastructure_errors:
                raise SandboxInfrastructureError(
                    "Docker infrastructure error: " + "; ".join(native.infrastructure_errors + private.infrastructure_errors)[:3000]
                ) from exc
            status = getattr(exc, "status_code", None)
            kind = classify_failure(status, str(exc))
            if kind == "fatal":
                raise FatalQuotaOrAuthError(f"Gateway auth/quota failure (HTTP {status})") from exc
            if kind == "limit":
                headers = getattr(getattr(exc, "response", None), "headers", None)
                raise RateLimitSignal(
                    f"Gateway rate limited (HTTP {status})", retry_after_s=retry_after_seconds(headers)
                ) from exc
            raise
        if chat_study:
            scope.opening_replay.verify(transcript)
        opportunity = takeover_opportunity(transcript)
        score = transcript.get("score")
        if not isinstance(score, dict) or not isinstance(score.get("pass"), bool):
            raise RuntimeError("Missing official CI boolean score")
        save_snapshot(out / "official.json", transcript)
        save_snapshot(
            out / "private.json",
            {
                "events": private.events,
                **({"chat_turns": scope.turn_outcomes} if chat_study else {}),
                "native_docker_runs": native.runs,
                **({"observations": private.observations.events} if private.observations is not None else {}),
                "private_files": {k: v.decode("utf-8", "replace") for k, v in private.private.items()},
                "imported_hashes": {k: hashlib.sha256(v).hexdigest() for k, v in private.imported.items()},
                "pending_drafts": {
                    k: {"base_sha256": v.base_sha256, "sha256": hashlib.sha256(v.data).hexdigest(), "bytes": len(v.data)}
                    for k, v in private.staged.items()
                },
            },
        )
        row = serialize_episode_record(
            task=task, source_arm=condition.source_arm,
            mode=mode,
            environment=environment,
            private=private,
            scope=scope,
            transcript=transcript,
            score=score,
            opportunity=opportunity,
            started=started,
            out=out,
            run_dir=run_dir,
        )

        if chat_study:
            row["opening_sha256"] = scope.opening_replay.sha256
            row["chat_budgets"] = [t["budget"] for t in scope.turn_outcomes]
        return row

    return execute_batch(
        tasks=tasks,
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


def smoke(root: Path = ROOT) -> dict:
    """Offline Docker container isolation, sync, publication, and chat smoke test (0 API calls)."""
    load_ci(root)
    image = image_id()
    native = NativeDockerRunner(image)
    with tempfile.TemporaryDirectory() as d:
        path = Path(d)
        (path / "test_demo.py").write_text(
            "from pathlib import Path\ndef test_write():\n    Path('result.txt').write_text('ok')\n",
            encoding="utf-8",
        )
        rc, out = native(path, [], False, False, 30)
        if rc != 0 or (path / "result.txt").read_text(encoding="utf-8") != "ok":
            raise RuntimeError("Native Docker test/copy-back failed: " + out[-1000:])
    files = {"in.csv": "id,value\n1,old\n", "solution.py": "def value():\n    return 42\n"}

    def native_call(sb, name, args):
        if name == "list_files":
            return "\n".join(files)
        if name == "read_file":
            return files[args["path"]]
        if name == "edit_file":
            files[args["path"]] = args["content"]
            return "written"
        raise ValueError(name)

    private = DualWorkspace("exec", image=image)
    assert json.loads(private.dispatch(native_call, None, "private_sync", {"all": True}))["ok"]
    files["in.csv"] = "id,value\n1,new\n"
    result = json.loads(
        private.dispatch(
            native_call,
            None,
            "private_run_python",
            {
                "code": (
                    "from pathlib import Path\nimport solution\nassert solution.value()==42\n"
                    "p=Path('task/in.csv')\nassert 'new' in p.read_text()\np.write_text('guest')\n"
                    "Path('private').mkdir(exist_ok=True)\nPath('private/draft.txt').write_text('proposal')\nprint('sync-ok')"
                )
            },
        )
    )
    if not result.get("ok") or "sync-ok" not in result.get("stdout", ""):
        raise RuntimeError("Private Docker smoke failed: " + str(result))
    assert files["in.csv"] == "id,value\n1,new\n"
    assert private.private["draft.txt"] == b"proposal"
    assert private.imported["in.csv"] == b"id,value\n1,new\n"
    assert private.staged["in.csv"].data == b"guest"
    assert json.loads(private.dispatch(native_call, None, "private_publish", {"paths": ["in.csv"]}))["ok"]
    assert files["in.csv"] == "guest"
    assert not private.staged
    auto = json.loads(
        private.dispatch(
            native_call,
            None,
            "private_run_python",
            {"code": "from pathlib import Path\nPath('task/in.csv').write_text('direct')", "publish_paths": ["in.csv"]},
        )
    )
    assert auto["ok"] and files["in.csv"] == "direct"
    observed = DualWorkspace("exec_observed", image=image)
    observed.observations.read_channel([{"round": 1, "seat": "Partner", "text": "I can take over"}])
    code = (
        "import json\nfrom pathlib import Path\n"
        "event = json.loads(Path('observations.jsonl').read_text())\n"
        "ready = Path('task/in.csv').read_text() == 'direct' and event['text'] == 'I can take over'\n"
        "print(json.dumps({'verdict': 'pass' if ready else 'fail', 'detail': str(event['id'])}))"
    )
    assert json.loads(observed.dispatch(native_call, None, "private_write", {"path": "check.py", "content": code}))["ok"]
    params = {"script_path": "check.py", "paths": ["in.csv"], "seats": ["Partner"]}
    first = json.loads(observed.dispatch(native_call, None, "private_run_check", params))
    second = json.loads(observed.dispatch(native_call, None, "private_run_check", params))
    assert first["verdict"] == "pass" and not first["reused"] and second["reused"]
    chat = DualWorkspace("chat_exec", image=image)
    written = json.loads(
        chat.dispatch(
            None,
            None,
            "private_run_python",
            {"code": "from pathlib import Path; Path('private/note.md').write_text('ok')"},
        )
    )
    if not written["ok"] or chat.private.get("note.md") != b"ok" or chat.staged:
        raise RuntimeError("Private chat Docker smoke failed")
    return {
        "chat_docker": "pass",
        "native_docker": "pass",
        "private_docker": "pass",
        "module_import": "pass",
        "publish": "pass",
        "one_call_publish": "pass",
        "observed_check": "pass",
        "api_calls": 0,
    }
