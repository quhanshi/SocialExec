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

from socialrsi.env import load_gateway_credentials
from socialrsi.phase13.workspace import DockerSandboxUnavailableError, check_docker_sandbox_ready
from socialrsi.phase14 import runner as ci
from socialrsi.phase14.config import FROZEN_BUDGET
from socialrsi.phase14.scheduler import AdaptivePoolScheduler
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
        rel = (root / block.scenario_rel_path).resolve()
        allowed = ("external/collaborative-intelligence/benchmark/scenarios", "phase4/data/evidence_shift")
        if not any(rel.is_relative_to((root / prefix).resolve()) for prefix in allowed):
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
                                     if not (root / t.scenario_rel_path / "episode.yaml").is_file()}),
        "estimate_usd_legacy_unvalidated": round(sum(t.est_cost_usd for t in tasks), 4),
        "budget_per_turn": asdict(budget),
        "tasks": [asdict(t) | {"record_key": t.record_key} for t in tasks],
    }


@contextmanager
def run_lock(run_dir):
    lock = run_dir / ".run.lock"
    try:
        lock.mkdir()
    except FileExistsError as exc:
        raise ValueError(f"Run is locked: {lock}. Remove it only if the prior process is gone.") from exc
    try:
        yield
    finally:
        lock.rmdir()


def verify_ci_tasks(tasks, root):
    # Preflight runs before gateway setup. Do not import CI here: its llm and
    # judges modules read the gateway/rater environment at import time.
    seen = {}
    for t in tasks:
        key = (t.scenario_rel_path, t.version)
        if key in seen:
            continue
        folder = root / t.scenario_rel_path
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


def record_attempt_error(run_dir, item, exc, *, secrets=(), show_progress=True):
    """Persist errors immediately, including retries; redact configured keys."""
    task = item["task"]

    def redact(value):
        for secret in secrets:
            if secret:
                value = value.replace(secret, "[REDACTED]")
        return value

    message = redact(str(exc))
    record = {
        "ts": time.time(),
        "record_key": task.record_key,
        "model": task.model,
        "reasoning_effort": task.reasoning_effort,
        "arm": task.arm,
        "attempt": item.get("_attempts", 0) + 1,
        "error_type": type(exc).__name__,
        "status_code": getattr(exc, "status_code", None),
        "error": message,
        "traceback": redact(traceback.format_exc()),
    }
    ci.append_jsonl_atomic(run_dir / "attempt_errors.jsonl", record)
    if show_progress:
        # tqdm.write serializes terminal writes from concurrent workers.
        tqdm.write(f"[Phase16 {run_dir.name}] {task.record_key} attempt={record['attempt']} "
                   f"{record['error_type']}: {message[:400]}", file=sys.stderr)


def execute(tasks, *, run_id, max_budget_usd, initial_concurrency=16, max_concurrency=24,
            docker_concurrency=6, root=ROOT, budget=FROZEN_BUDGET, show_progress=True):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", run_id):
        raise ValueError("Invalid run ID")
    if not max_budget_usd > 0 or max_budget_usd == float("inf"):
        raise ValueError("An explicit finite positive budget is required")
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
    run_dir = root / "phase16" / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    with run_lock(run_dir):
        freeze_path = run_dir / "frozen_manifest.json"
        manifest_text = json.dumps(frozen, indent=2, sort_keys=True, ensure_ascii=False)
        try:
            with freeze_path.open("x", encoding="utf-8") as f:
                f.write(manifest_text)
        except FileExistsError:
            if freeze_path.read_text(encoding="utf-8") != manifest_text:
                raise ValueError("Run ID already has a different frozen experiment; use a new run ID")
        out = run_dir / "episodes.jsonl"
        completed = ci.load_completed_keys(out)
        pending = [t for t in tasks if t.record_key not in completed]
        if not pending:
            return {"completed_now": 0, "pending": 0}
        # Count already billed requests before resuming. Scheduler reservations remain estimates,
        # and in-flight actual charges may exceed them. Configure a gateway budget for a hard limit.
        usage = run_dir / "ci_usage.jsonl"
        spent = 0.0
        if usage.exists():
            for line in usage.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    spent += float(json.loads(line).get("cost_usd") or 0.0)
        remaining = max_budget_usd - spent
        if remaining <= 0:
            return {"completed_now": 0, "pending": len(pending), "budget_already_spent_usd": spent,
                    "run_dir": str(run_dir)}
        default_creds, by_model = load_gateway_credentials(root)
        ci.setup_phase14_ci_env(usage_log=usage, root=root, creds=default_creds)
        validate_ci_routes()
        scheduler = AdaptivePoolScheduler(
            initial_concurrency=initial_concurrency, max_concurrency=max_concurrency,
            docker_max_concurrency=docker_concurrency, max_budget_usd=remaining,
        )

        def worker(item):
            task = item["task"]
            condition = CONDITIONS[task.arm]
            selected_image = easy_image if condition.easy_library else (image if condition.library else None)
            driver = partial(Phase16Driver, library_image=selected_image)
            creds = by_model.get(task.model, default_creds)
            try:
                rec = ci.run_single_phase14_task(task, run_dir=run_dir, creds=creds, root=root,
                    docker_semaphore=scheduler.docker_semaphore, driver_factory=driver, budget=budget,
                    addendum_override=condition.addendum(task.skill_family))
            except Exception as exc:
                record_attempt_error(run_dir, item, exc,
                    secrets=(default_creds.api_key, *(c.api_key for c in by_model.values())),
                    show_progress=show_progress)
                raise
            ci.append_jsonl_atomic(out, rec)
            return rec

        # Keep a shared quota pool: roles other than the evaluated seat still share the default gateway.
        items = [{"key": t.record_key, "pool": "shared_gateway", "est_cost_usd": t.est_cost_usd, "task": t}
                 for t in pending]
        if show_progress:
            resumed = len(tasks) - len(pending)
            with tqdm(total=len(tasks), initial=resumed, desc=f"Phase16 {run_id}", unit="ep",
                      dynamic_ncols=True, mininterval=0.5, file=sys.stderr) as bar:
                last_heartbeat = time.monotonic()

                def update_progress(snapshot):
                    nonlocal last_heartbeat
                    done = resumed + snapshot["completed"]
                    errors = snapshot["errors"]
                    pools = snapshot["pools"]
                    target = sum(pool["target"] for pool in pools.values() if not pool["paused"])
                    cooldown = max((pool["cooldown_s"] for pool in pools.values()), default=0.0)
                    bar.set_postfix_str(
                        f"done={done}, err={errors}, active={snapshot['active']}/{target}, "
                        f"queue={snapshot['pending']}, retry={snapshot['retries']}, "
                        f"429={snapshot['rate_limits']}, cooldown={cooldown:.0f}s",
                        refresh=False,
                    )
                    # Errors are resolved for this invocation, not successful episodes.
                    bar.update(done + errors - bar.n)
                    # Heartbeat during long episodes and cooldowns; avoid terminal spam.
                    now = time.monotonic()
                    if now - last_heartbeat >= 1.0:
                        bar.refresh()
                        last_heartbeat = now
                result = scheduler.run_all(items, worker, on_progress=update_progress)
                bar.refresh()
        else:
            result = scheduler.run_all(items, worker)
        for err in result["errors"]:
            ci.append_jsonl_atomic(out, {"record_key": err["key"], "error": err["error"]})
        telemetry = {k: v for k, v in result.items() if k not in {"results", "completed"}}
        with (run_dir / "scheduling.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(telemetry, ensure_ascii=False, default=str) + "\n")
        return {"completed_now": result["completed_count"], "error_count": result["error_count"],
                "run_dir": str(run_dir)}


def code_hashes():
    folder = Path(__file__).parent
    files = [*folder.rglob("*.py"), *(folder.parent / "phase14").glob("*.py"),
             folder.parent / "env.py", folder.parent / "phase13/workspace.py", folder.parent / "phase3/docker_bash.py"]
    return {str(f.relative_to(folder.parent)): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in sorted(files)}
