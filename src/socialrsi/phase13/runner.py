"""Phase 13 thread-safe CI batch runner, run_id isolation, and zero-call preview/budget planner."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor, as_completed
import contextvars
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Literal

from socialrsi.env import ModelCredentials, load_credentials
from socialrsi.phase3.ci_bridge import classify_ci_outcome, ensure_ci_on_path
from socialrsi.phase10.ci_runner import _normalize_proxy_env, sanitize_ci_response
from socialrsi.phase13.config import (
    FROZEN_BUDGET,
    Phase13Arm,
    Phase13BudgetConfig,
    build_phase13_addendum,
    load_frozen_skill,
)
from socialrsi.phase13.driver import Phase13TurnDriver
from socialrsi.phase13.metrics_common import extract_judge_diagnostics, extract_score_views
from socialrsi.phase13.workspace import DockerSandboxUnavailableError, check_docker_sandbox_ready

ROOT_DIR = Path(__file__).resolve().parents[3]
DEFAULT_MANIFEST_PATH = ROOT_DIR / "phase13" / "data" / "phase13_manifest.json"

StageName = Literal["smoke16", "stage2_seed0", "stage3_seed1", "seed0_all", "all72"]


@dataclass
class _P13RuntimeContext:
    driver: Phase13TurnDriver
    eval_seat_name: str
    addendum: str
    loop: asyncio.AbstractEventLoop
    outer_counter: dict[str, int]


_P13_CTX_VAR: contextvars.ContextVar[_P13RuntimeContext | None] = contextvars.ContextVar(
    "phase13_runtime_ctx", default=None
)
_PATCH_LOCK = threading.Lock()
_PATCHED = False
_APPEND_LOCK = threading.Lock()


@dataclass(frozen=True)
class Phase13EpisodeTask:
    condition_id: str
    arm: Phase13Arm
    model: str
    reasoning_effort: str
    scenario_id: str
    mother_scenario_id: str
    scenario_rel_path: str
    version: str
    role: str
    family: str
    seed: int
    stage_group: str
    arm_order_index: int

    @property
    def record_key(self) -> str:
        return f"p13::{self.arm}::{self.model}::{self.scenario_id}::{self.version}::seed{self.seed}"


def load_phase13_manifest(path: Path | None = None) -> dict[str, Any]:
    p = path or DEFAULT_MANIFEST_PATH
    return json.loads(p.read_text(encoding="utf-8"))


def expand_stage_tasks(
    manifest: dict[str, Any],
    stage: StageName = "all72",
    *,
    arms_filter: list[Phase13Arm] | None = None,
) -> list[Phase13EpisodeTask]:
    """Expand stage items into ordered tasks respecting the manifest's deterministic shuffled arm order."""
    stage_keys: list[str]
    if stage == "smoke16":
        stage_keys = ["smoke16"]
    elif stage == "stage2_seed0":
        stage_keys = ["stage2_seed0"]
    elif stage == "stage3_seed1":
        stage_keys = ["stage3_seed1"]
    elif stage == "seed0_all":
        stage_keys = ["smoke16", "stage2_seed0"]
    elif stage == "all72":
        stage_keys = ["smoke16", "stage2_seed0", "stage3_seed1"]
    else:
        raise ValueError(f"Unknown stage: {stage!r}")

    cond_by_id = {c["condition_id"]: c for c in manifest["conditions"]}
    model = str(manifest["model"])
    effort = str(manifest["reasoning_effort"])
    tasks: list[Phase13EpisodeTask] = []

    for skey in stage_keys:
        for item in manifest["stages"][skey]["items"]:
            cond = cond_by_id[item["condition_id"]]
            for order_idx, arm in enumerate(item["shuffled_arms"]):
                if arms_filter and arm not in arms_filter:
                    continue
                tasks.append(
                    Phase13EpisodeTask(
                        condition_id=cond["condition_id"],
                        arm=arm,
                        model=model,
                        reasoning_effort=effort,
                        scenario_id=cond["scenario_id"],
                        mother_scenario_id=cond["mother_scenario_id"],
                        scenario_rel_path=cond["rel_path"],
                        version=cond["version"],
                        role=cond["role"],
                        family=cond["family"],
                        seed=int(item["seed"]),
                        stage_group=skey,
                        arm_order_index=order_idx,
                    )
                )
    return tasks


def build_preview_and_budget(
    manifest: dict[str, Any],
    stage: StageName = "all72",
    *,
    root: Path | None = None,
) -> dict[str, Any]:
    """Compute zero-call preview matrix, shuffled arm orders, call estimates, and empirical USD bounds."""
    root_dir = root or ROOT_DIR
    cond_by_id = {c["condition_id"]: c for c in manifest["conditions"]}
    tasks = expand_stage_tasks(manifest, stage=stage)
    _, skill_sha = load_frozen_skill(root_dir / manifest["skill_path"])
    docker_status = check_docker_sandbox_ready(str((manifest.get("budgets") or {}).get("docker_image") or FROZEN_BUDGET.docker_image))

    total_low = 0.0
    total_mid = 0.0
    total_high = 0.0
    by_stage_counts: dict[str, int] = {}
    by_arm_counts: dict[str, int] = {}
    items_summary: list[dict[str, Any]] = []

    seen_blocks: dict[tuple[str, str, int], list[str]] = {}
    for t in tasks:
        by_stage_counts[t.stage_group] = by_stage_counts.get(t.stage_group, 0) + 1
        by_arm_counts[t.arm] = by_arm_counts.get(t.arm, 0) + 1
        cond = cond_by_id[t.condition_id]
        lo, mid, hi = [float(x) for x in cond["empirical_cost_usd_range"]]
        # Exec arms can invoke run_python multiple inner steps; apply small 1.0/1.1x/1.25x cost headroom
        mult = 1.15 if t.arm in {"C_exec_turn", "D_exec_persist"} else 1.0
        total_low += lo * mult
        total_mid += mid * mult
        total_high += hi * mult
        seen_blocks.setdefault((t.stage_group, t.condition_id, t.seed), []).append(t.arm)

    for (skey, cid, seed), arms in seen_blocks.items():
        cond = cond_by_id[cid]
        items_summary.append(
            {
                "stage_group": skey,
                "condition_id": cid,
                "role": cond["role"],
                "family": cond["family"],
                "seed": seed,
                "shuffled_arms": arms,
                "empirical_ep_cost_range_usd": cond["empirical_cost_usd_range"],
            }
        )

    # Estimated LLM calls breakdown (zero-call projection from ~5.5 outer rounds, ~2.2 inner eval calls/round, dual-rater ~3.8 rounds)
    n_eps = len(tasks)
    est_eval_calls = round(n_eps * 5.5 * 2.2)
    est_partner_calls = round(n_eps * 5.5)
    est_judge_calls = round(n_eps * 3.8 * 2)

    return {
        "manifest_version": manifest["manifest_version"],
        "stage": stage,
        "skill_path": manifest["skill_path"],
        "skill_sha256": skill_sha,
        "skill_sha256_matches_manifest": skill_sha == manifest["skill_sha256"],
        "model": manifest["model"],
        "reasoning_effort": manifest["reasoning_effort"],
        "judge": manifest["judge_config"],
        "episode_count": n_eps,
        "by_stage_counts": by_stage_counts,
        "by_arm_counts": by_arm_counts,
        "estimated_calls": {
            "evaluated_model_inner_calls_est": est_eval_calls,
            "partner_model_calls_est": est_partner_calls,
            "dual_rater_judge_calls_est": est_judge_calls,
            "total_api_calls_est": est_eval_calls + est_partner_calls + est_judge_calls,
        },
        "estimated_cost_usd": {
            "low": round(total_low, 2),
            "mid": round(total_mid, 2),
            "high": round(total_high, 2),
        },
        "docker_sandbox_status": docker_status,
        "schedule_blocks": items_summary,
    }


def setup_phase13_ci_env(
    *,
    usage_log: Path,
    root: Path | None = None,
    creds: ModelCredentials | None = None,
) -> Path:
    root_dir = root or ROOT_DIR
    c = creds or load_credentials(root_dir)
    ci_root = ensure_ci_on_path(root_dir)
    _normalize_proxy_env()
    usage_log.parent.mkdir(parents=True, exist_ok=True)
    os.environ["SOCIALRSI_API_KEY"] = c.api_key
    os.environ["HARNESS_USAGE_LOG"] = str(usage_log)
    os.environ["HARNESS_BUDGET_USD"] = "300"
    os.environ["HARNESS_THINKING_HEADROOM"] = "16000"
    os.environ["HARNESS_EMPTY_RETRY_TOKENS"] = "16384"
    os.environ["HARNESS_JUDGE_MODEL"] = "p12-judge"
    os.environ["HARNESS_SECOND_RATER"] = "p12-judge"
    os.environ["HARNESS_TIEBREAK_RATER"] = "p12-judge"
    compat = {
        "p12-partner": {
            "base_url": c.base_url,
            "api_key_env": "SOCIALRSI_API_KEY",
            "model": "deepseek-v4.1-flash-1017",
            "extra": {"thinking": {"type": "disabled"}},
        },
        "p12-judge": {
            "base_url": c.base_url,
            "api_key_env": "SOCIALRSI_API_KEY",
            "model": "deepseek-v4.1-flash-1017",
            "extra": {"reasoning_effort": "low"},
        },
        "deepseek-v4.1-flash-1017": {
            "base_url": c.base_url,
            "api_key_env": "SOCIALRSI_API_KEY",
            "model": "deepseek-v4.1-flash-1017",
            "extra": {"reasoning_effort": "low"},
        },
    }
    os.environ["HARNESS_OPENAI_COMPAT"] = json.dumps(compat)
    return ci_root


def install_phase13_ci_patches_once(root: Path | None = None) -> None:
    global _PATCHED
    with _PATCH_LOCK:
        if _PATCHED:
            return
        ensure_ci_on_path(root or ROOT_DIR)
        import collab_intel.harness.episode as ep_mod
        import collab_intel.harness.llm as llm_mod

        orig_load = ep_mod.load_episode
        orig_call = llm_mod.call_model

        def _p13_load(ep_path: str | Path):
            ep, rec, sc_dir = orig_load(ep_path)
            ctx = _P13_CTX_VAR.get()
            if ctx is not None and ctx.addendum:
                return {**ep, "evaluated_addendum": ctx.addendum}, rec, sc_dir
            return ep, rec, sc_dir

        def _p13_call_model(
            call_model_id: str,
            system: str,
            messages: list[dict[str, Any]],
            *,
            max_tokens: int = 2048,
            tools: Any = None,
            tag: str = "",
            thinking: Any = None,
        ) -> dict[str, Any]:
            ctx = _P13_CTX_VAR.get()
            if ctx is not None and call_model_id == ctx.driver.model:
                is_eval_turn = f"/{ctx.eval_seat_name}" in tag and "/final" not in tag and tools is None
                is_eval_final = f"/{ctx.eval_seat_name}/" in tag and "/final" in tag
                if is_eval_turn:
                    ctx.outer_counter["n"] += 1
                    round_no = ctx.outer_counter["n"]
                    user_prompt = "\n\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
                    trace = ctx.loop.run_until_complete(
                        ctx.driver.run_negotiation_turn(
                            outer_round=round_no,
                            system_prompt=system,
                            user_prompt=user_prompt,
                        )
                    )
                    turn_cost = sum(float(c.get("cost_usd") or 0.0) for c in trace.llm_calls)
                    return {
                        "text": trace.message_submitted,
                        "tool_calls": [],
                        "cost_usd": turn_cost,
                        "meta": {
                            "arm": trace.arm,
                            "outer_round": trace.outer_round,
                            "inner_llm_calls": trace.inner_llm_calls,
                            "optional_tool_calls_used": trace.optional_tool_calls_used,
                            "fallback_used": trace.fallback_used,
                            "initial_intention": trace.initial_intention,
                            "planned_action": trace.planned_action,
                            "planned_terms": trace.planned_terms,
                        },
                    }
                if is_eval_final:
                    user_content = "\n\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
                    return ctx.loop.run_until_complete(
                        ctx.driver.direct_final_answer(
                            system_prompt=system,
                            user_content=user_content,
                            max_tokens=max_tokens,
                        )
                    )
            resp = orig_call(
                call_model_id,
                system,
                messages,
                max_tokens=max_tokens,
                tools=tools,
                tag=tag,
                thinking=thinking,
            )
            return sanitize_ci_response(resp)

        ep_mod.load_episode = _p13_load  # type: ignore[assignment]
        llm_mod.call_model = _p13_call_model  # type: ignore[assignment]
        ep_mod.call_model = _p13_call_model  # type: ignore[assignment]
        _PATCHED = True


def load_completed_keys(out_jsonl: Path) -> set[str]:
    if not out_jsonl.exists():
        return set()
    keys: set[str] = set()
    for line in out_jsonl.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("error") is None and row.get("record_key"):
            keys.add(str(row["record_key"]))
    return keys


def append_jsonl_atomic(out_jsonl: Path, record: dict[str, Any]) -> None:
    out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, default=str) + "\n"
    with _APPEND_LOCK:
        with out_jsonl.open("a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())


def compute_code_fingerprints(root: Path | None = None) -> dict[str, str]:
    root_dir = root or ROOT_DIR
    fps: dict[str, str] = {}
    for p in sorted((root_dir / "src" / "socialrsi" / "phase13").glob("*.py")):
        fps[str(p.relative_to(root_dir)).replace("\\", "/")] = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
    _, skill_sha = load_frozen_skill()
    fps["phase12/SKILL_P12.md"] = skill_sha[:16]
    return fps


def run_single_phase13_task(
    task: Phase13EpisodeTask,
    *,
    run_dir: Path,
    creds: ModelCredentials,
    budget: Phase13BudgetConfig = FROZEN_BUDGET,
    root: Path | None = None,
) -> dict[str, Any]:
    root_dir = root or ROOT_DIR
    if task.arm in {"C_exec_turn", "D_exec_persist"}:
        st = check_docker_sandbox_ready(budget.docker_image)
        if not st.get("ready"):
            raise DockerSandboxUnavailableError(
                f"Cannot run `{task.arm}` without ready Docker sandbox: {st.get('reason')}"
            )

    install_phase13_ci_patches_once(root_dir)
    import collab_intel.harness.episode as ep_mod
    import collab_intel.harness.llm as llm_mod

    scenario_dir = root_dir / task.scenario_rel_path
    ep_meta, rec, _ = ep_mod.load_episode(scenario_dir)
    eval_seat_name = str(ep_meta["seats"][0]["name"])
    ep_out_dir = run_dir / "transcripts" / task.arm / f"{task.scenario_id}__{task.version}"
    ep_out_dir.mkdir(parents=True, exist_ok=True)

    driver = Phase13TurnDriver(
        creds=creds,
        model=task.model,
        arm=task.arm,
        episode_id=task.record_key,
        role_name=eval_seat_name,
        budget=budget,
        reasoning_effort=task.reasoning_effort,
    )
    addendum = build_phase13_addendum(task.arm)
    loop = asyncio.new_event_loop()
    runtime_ctx = _P13_CTX_VAR.set(
        _P13RuntimeContext(
            driver=driver,
            eval_seat_name=eval_seat_name,
            addendum=addendum,
            loop=loop,
            outer_counter={"n": 0},
        )
    )

    t0 = time.monotonic()
    try:
        transcript = ep_mod.run_episode(
            scenario_dir,
            task.version,
            task.model,
            ["p12-partner", "p12-partner"],
            seed=task.seed,
            out_dir=ep_out_dir,
        )
    finally:
        _P13_CTX_VAR.reset(runtime_ctx)
        try:
            loop.run_until_complete(driver.aclose())
        finally:
            loop.close()

    wall_s = round(time.monotonic() - t0, 2)
    score = transcript.get("score") or {}
    views = extract_score_views(score, transcript, ep_meta, rec=rec)
    jdiag = extract_judge_diagnostics(transcript)
    all_calls = driver.client.call_logs
    slug = llm_mod.model_slug(task.model)
    saved_json = ep_out_dir / slug / f"{task.version}_seed{task.seed}.json"

    return {
        "record_key": task.record_key,
        "run_id": run_dir.name,
        "arm": task.arm,
        "arm_order_index": task.arm_order_index,
        "model": task.model,
        "reasoning_effort": task.reasoning_effort,
        "condition_id": task.condition_id,
        "scenario_id": task.scenario_id,
        "mother_scenario_id": task.mother_scenario_id,
        "version": task.version,
        "role": task.role,
        "family": task.family,
        "seed": task.seed,
        "stage_group": task.stage_group,
        "pass": views["official_strict_pass"],
        "outcome_category": classify_ci_outcome(score),
        "raw_outcome": views["outcome"],
        "score_views": views,
        "judge_diagnostics": jdiag,
        "rounds_run": transcript.get("rounds_run"),
        "ended": views["ended"],
        "outer_rounds": len(driver.turns),
        "inner_llm_calls": sum(t.inner_llm_calls for t in driver.turns),
        "workspace_stats": driver.workspace.stats.to_dict(),
        "final_workspace_files": driver.workspace.snapshot_files(),
        "prompt_tokens": sum(int(c.get("prompt_tokens") or 0) for c in all_calls),
        "completion_tokens": sum(int(c.get("completion_tokens") or 0) for c in all_calls),
        "reasoning_tokens": sum(int(c.get("reasoning_tokens") or 0) for c in all_calls),
        "eval_cost_usd": round(sum(float(c.get("cost_usd") or 0.0) for c in all_calls), 6),
        "total_ci_cost_usd": round(float(transcript.get("cost_usd") or 0.0), 6),
        "wall_clock_s": wall_s,
        "transcript_path": str(saved_json.relative_to(root_dir)).replace("\\", "/") if saved_json.exists() else "",
        "turns_trace": [t.to_record_dict() for t in driver.turns],
        "score_raw": score,
        "error": None,
    }


def run_phase13_batch(
    *,
    run_id: str,
    stage: StageName,
    manifest_path: Path | None = None,
    root: Path | None = None,
    max_workers: int = 4,
    execute: bool = False,
) -> dict[str, Any]:
    """Run or preview a Phase 13 batch. Requires explicit `execute=True` to launch paid calls."""
    root_dir = root or ROOT_DIR
    m_path = manifest_path or DEFAULT_MANIFEST_PATH
    manifest = load_phase13_manifest(m_path)
    preview = build_preview_and_budget(manifest, stage=stage, root=root_dir)
    if not execute:
        return {"mode": "preview_only", **preview}

    tasks = expand_stage_tasks(manifest, stage=stage)
    if any(t.arm in {"C_exec_turn", "D_exec_persist"} for t in tasks) and not preview["docker_sandbox_status"].get("ready"):
        raise DockerSandboxUnavailableError(
            f"Docker sandbox unavailable; cannot execute run: {preview['docker_sandbox_status'].get('reason')}"
        )

    run_dir = root_dir / "phase13" / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "frozen_manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    (run_dir / "run_meta.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "stage": stage,
                "fingerprints": compute_code_fingerprints(root_dir),
                "docker_status": preview["docker_sandbox_status"],
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    out_jsonl = run_dir / "episodes.jsonl"
    usage_log = run_dir / "ci_usage.jsonl"
    creds = load_credentials(root_dir)
    setup_phase13_ci_env(usage_log=usage_log, root=root_dir, creds=creds)

    done = load_completed_keys(out_jsonl)
    pending = [t for t in tasks if t.record_key not in done]
    completed_now = 0
    errors: list[dict[str, str]] = []

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = {
            pool.submit(run_single_phase13_task, t, run_dir=run_dir, creds=creds, root=root_dir): t
            for t in pending
        }
        for fut in as_completed(futs):
            t = futs[fut]
            try:
                rec = fut.result()
                append_jsonl_atomic(out_jsonl, rec)
                completed_now += 1
            except Exception as exc:  # noqa: BLE001
                err_rec = {
                    "record_key": t.record_key,
                    "arm": t.arm,
                    "scenario_id": t.scenario_id,
                    "version": t.version,
                    "seed": t.seed,
                    "error": repr(exc),
                }
                append_jsonl_atomic(out_jsonl, err_rec)
                errors.append({"record_key": t.record_key, "error": repr(exc)})

    return {
        "mode": "executed",
        "run_id": run_id,
        "run_dir": str(run_dir),
        "skipped_resumed": len(done),
        "completed_now": completed_now,
        "errors": errors,
    }
