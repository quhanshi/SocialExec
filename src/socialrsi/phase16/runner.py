"""Runnable CI experiment plans. API use requires an explicit execution command."""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from functools import partial
import hashlib
import json
from pathlib import Path
import random
from contextlib import contextmanager
import re
import sys
import time
import os
import traceback

from tqdm import tqdm

from socialrsi.archive import repo_path
from socialrsi.env import load_gateway_credentials
from socialrsi.workspace.errors import DockerSandboxUnavailableError
from socialrsi.workspace.sandbox import check_docker_sandbox_ready
from socialrsi.phase14 import runner as ci
from socialrsi.phase14.config import FROZEN_BUDGET
from socialrsi.runtime.scheduler import AdaptivePoolScheduler
from socialrsi.runtime.controller import execute_batch, record_attempt_error
from socialrsi.runtime.accounting import load_prices
from socialrsi.runtime.billing import load_billing
from socialrsi.runtime.storage import run_lock
from socialrsi.phase16.config import CONDITIONS
from socialrsi.phase16.driver import Phase16Driver
from socialrsi.phase16.sandbox import fingerprint_bundle, require_library_image

ROOT = ci.ROOT_DIR
DEFAULT_ARMS = ("A3_empty", "A4_native", "A5_library", "A8_native_exec")
EFFORTS = ("low", "high")
MODELS = ("deepseek-v4.1-flash-1017", "qwen4-max")
TOOL_BUDGETS = (6, 12, 24)


def budget_for_tool_limit(limit):
    if limit not in TOOL_BUDGETS:
        raise ValueError("Unsupported per-turn tool budget")
    # Scale the inner-call and cumulative-output ceilings together; this is a
    # matched resource-envelope ablation, not a pure tool-count intervention.
    return replace(FROZEN_BUDGET,
                   max_optional_tool_calls_k_per_turn=limit,
                   max_inner_llm_calls_per_turn=limit + 1,
                   max_cumulative_completion_tokens_per_turn=(
                       FROZEN_BUDGET.max_cumulative_completion_tokens_per_turn * limit // 6))


@dataclass(frozen=True)
class Task(ci.Phase14EpisodeTask):
    @property
    def record_key(self):
        return f"p16::{self.arm}::{self.model}::{self.reasoning_effort}::{self.condition_id}::seed{self.seed}"

    @property
    def transcript_rel_dir(self):
        # CI appends its own model/version/seed filenames. Isolate by full task
        # identity before that happens, including effort and condition ID.
        return Path(self.arm) / str(self.reasoning_effort) / hashlib.sha256(
            self.record_key.encode("utf-8")).hexdigest()[:24]


def plan(*, source=None, arms=DEFAULT_ARMS, stage="all88", models=MODELS[:1], efforts=EFFORTS[:1],
         shuffle_seed=1601, root=ROOT):
    if not arms or not models or not efforts or not set(arms).issubset(CONDITIONS):
        raise ValueError("Unknown/empty arms, models, or efforts")
    if any(len(x) != len(set(x)) for x in (arms, models, efforts)):
        raise ValueError("Duplicate arms, models, or efforts")
    if not set(models).issubset(MODELS) or not set(efforts).issubset(EFFORTS):
        raise ValueError("Unsupported model/effort")
    if stage not in {"smoke16", "remaining72", "all88"}:
        raise ValueError("Unknown stage")
    manifest = source or ci.load_phase14_manifest()
    base = ci.expand_stage_tasks(manifest, stage=stage)
    blocks = {(t.condition_id, t.seed): t for t in base}
    rng = random.Random(shuffle_seed)
    tasks = []
    for block in blocks.values():
        rel = (repo_path(root, block.scenario_rel_path)).resolve()
        allowed = ("external/collaborative-intelligence/benchmark/scenarios", "phase4/data/evidence_shift")
        if not any(rel.is_relative_to(repo_path(root, prefix).resolve()) for prefix in allowed):
            raise ValueError("Scenario path escapes the supported CI scenario roots")
        if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,180}", value)
               for value in (block.condition_id, block.scenario_id, block.version)):
            raise ValueError("Invalid filesystem identifier in scenario manifest")
        for model in models:
            for effort in efforts:
                order = list(arms)
                rng.shuffle(order)
                for idx, arm in enumerate(order):
                    updates = dict(arm=arm, arm_order_index=idx, model=model, reasoning_effort=effort)
                    tasks.append(Task(**(asdict(block) | updates)))
    if not tasks:
        raise ValueError("Plan has no episodes")
    return tasks


def preview(tasks, root=ROOT, *, budget=FROZEN_BUDGET):
    seen = {}
    for t in tasks:
        seen[t.arm] = seen.get(t.arm, 0) + 1
    return {
        "phase": 16, "episodes": len(tasks), "arms": seen, "library_sha256": fingerprint_bundle(),
        **({"easy_library_sha256": fingerprint_bundle(easy=True)}
           if any(CONDITIONS[t.arm].easy_library for t in tasks) else {}),
        "missing_scenarios": sorted({t.scenario_rel_path for t in tasks
                                     if not (repo_path(root, t.scenario_rel_path) / "episode.yaml").is_file()}),
        "estimate_usd_legacy_unvalidated": round(sum(t.est_cost_usd for t in tasks), 4),
        "budget_per_turn": asdict(budget),
        "tasks": [asdict(t) | {"record_key": t.record_key} for t in tasks],
    }


def verify_ci_tasks(tasks, root):
    # Preflight runs before gateway setup. Do not import CI here: its llm and
    # judges modules read the gateway/rater environment at import time.
    seen = {}
    for t in tasks:
        key = (t.scenario_rel_path, t.version)
        if key in seen:
            continue
        folder = repo_path(root, t.scenario_rel_path)
        meta, _, _ = ci._load_utf8_episode(folder)
        if t.version not in meta.get("versions", []):
            raise ValueError(f"Unsupported version: {t.scenario_id}/{t.version}")
        if meta.get("environment") == "sandbox":
            raise ValueError(f"Native CI shared-sandbox tasks require a separate adapter: {t.scenario_id}")
        seats = meta["seats"]
        override = (meta.get("seat_overrides") or {}).get(t.version) or seats
        if seats[0]["name"] != override[0]["name"]:
            raise ValueError(f"Different evaluated seat in variant: {t.scenario_id}/{t.version}")
        files = list(folder.glob("*.yaml")) + list(folder.glob("*.json"))
        seen[key] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(files)}
    return {f"{path}::{version}": hashes for (path, version), hashes in seen.items()}


def validate_ci_routes():
    """Check the real imported CI configuration before making any paid requests."""
    from collab_intel.harness import judges, llm

    expected = json.loads(os.environ["HARNESS_OPENAI_COMPAT"])
    judge = os.environ["HARNESS_JUDGE_MODEL"]
    for alias in ("p14-partner", judge):
        if alias not in expected or llm.OPENAI_COMPAT.get(alias) != expected[alias]:
            raise RuntimeError(
                f"CI route {alias!r} is not initialized. Start a fresh Python process "
                "and initialize the gateway before importing the CI harness."
            )
    for attr, env_name in (("JUDGE_MODEL", "HARNESS_JUDGE_MODEL"),
                           ("SECOND_RATER", "HARNESS_SECOND_RATER"),
                           ("TIEBREAK_RATER", "HARNESS_TIEBREAK_RATER")):
        if getattr(judges, attr) != os.environ[env_name]:
            raise RuntimeError(f"CI judge {attr} is not initialized; start a fresh Python process.")


def execute(tasks, *, run_id, max_balance_drop, max_tokens=None, initial_concurrency=16, max_concurrency=24,
            docker_concurrency=6, root=ROOT, budget=FROZEN_BUDGET, show_progress=True):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", run_id):
        raise ValueError("Invalid run ID")
    if not 1 <= initial_concurrency <= max_concurrency or docker_concurrency < 1:
        raise ValueError("Invalid concurrency limits")
    frozen = preview(tasks, root, budget=budget)
    if frozen["missing_scenarios"]:
        raise FileNotFoundError("Restore the pinned CI checkout before execution; see Phase 16 README")
    uses_base = any(CONDITIONS[t.arm].python and not CONDITIONS[t.arm].library for t in tasks)
    if uses_base:
        status = check_docker_sandbox_ready(FROZEN_BUDGET.docker_image)
        if not status["ready"]:
            raise DockerSandboxUnavailableError(status["reason"])
    image = require_library_image() if any(CONDITIONS[t.arm].library and not CONDITIONS[t.arm].easy_library for t in tasks) else None
    easy_image = require_library_image(easy=True) if any(CONDITIONS[t.arm].easy_library for t in tasks) else None
    frozen.update({"library_image_id": image, "easy_library_image_id": easy_image, "code": code_hashes(),
                   "ci_scenarios": verify_ci_tasks(tasks, root),
                   "addenda_hashes": {f"{t.arm}/{t.skill_family}": hashlib.sha256(
                       CONDITIONS[t.arm].addendum(t.skill_family).encode()).hexdigest() for t in tasks}})
    run_dir = repo_path(root, "phase16") / "runs" / run_id
    default_creds, by_model = load_gateway_credentials(root)
    billing=load_billing(root,default_creds,evaluated_credentials=[by_model.get(t.model,default_creds) for t in tasks])

    def prepare(directory):
        ci.setup_phase14_ci_env(usage_log=directory / "ci_usage.jsonl", root=root, creds=default_creds)
        validate_ci_routes()

    def worker(task, scheduler):
        condition = CONDITIONS[task.arm]
        selected_image = easy_image if condition.easy_library else (image if condition.library else None)
        driver = partial(Phase16Driver, library_image=selected_image)
        creds = by_model.get(task.model, default_creds)
        return ci.run_single_phase14_task(task, run_dir=run_dir, creds=creds, root=root,
                    docker_semaphore=scheduler.docker_semaphore, driver_factory=driver, budget=budget,
                    addendum_override=condition.addendum(task.skill_family))

    return execute_batch(tasks=tasks, run_dir=run_dir, frozen=frozen, prepare=prepare,
        worker=worker, prices=load_prices(root), billing_provider=billing, max_balance_drop=max_balance_drop, max_tokens=max_tokens,
        initial_concurrency=initial_concurrency, max_concurrency=max_concurrency,
        docker_concurrency=docker_concurrency, show_progress=show_progress,
        secrets=(default_creds.api_key, *(c.api_key for c in by_model.values())),
        scheduler_factory=AdaptivePoolScheduler)


def code_hashes():
    folder = Path(__file__).parent
    files = [*folder.rglob("*.py"), *(folder.parent / "phase14").glob("*.py"),
             folder.parent / "env.py", folder.parent / "phase13/workspace.py", folder.parent / "phase3/docker_bash.py",
             folder.parent / "phase3/stirrup_agent.py", *(folder.parent / "runtime").rglob("*.py")]
    return {str(f.relative_to(folder.parent)): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in sorted(files)}
