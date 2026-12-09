"""SocialRSI Phase 12: thread-safe CI batch runner with ContextVar isolation & atomic resume."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor, as_completed
import contextvars
from dataclasses import dataclass
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable

from socialrsi.env import ModelCredentials, load_credentials
from socialrsi.phase3.ci_bridge import classify_ci_outcome, ensure_ci_on_path, extract_joint_score
from socialrsi.phase4.runner import compute_behavioral_flags
from socialrsi.phase10.ci_runner import _normalize_proxy_env, sanitize_ci_response
from socialrsi.phase12.driver import Phase12TurnDriver
from socialrsi.phase12.tools import Phase12Arm, build_phase12_addendum

ROOT_DIR = Path(__file__).resolve().parents[3]


@dataclass
class _P12RuntimeContext:
    driver: Phase12TurnDriver
    eval_seat_name: str
    addendum: str
    loop: asyncio.AbstractEventLoop
    outer_counter: dict[str, int]


_P12_CTX_VAR: contextvars.ContextVar[_P12RuntimeContext | None] = contextvars.ContextVar(
    "phase12_runtime_ctx", default=None
)
_PATCH_LOCK = threading.Lock()
_PATCHED = False
_APPEND_LOCK = threading.Lock()


@dataclass(frozen=True)
class Phase12EpisodeTask:
    arm: Phase12Arm
    model: str
    reasoning_effort: str
    scenario_id: str
    scenario_rel_path: str
    version: str
    seed: int
    condition_tag: str = ""
    stage_group: str = ""

    @property
    def record_key(self) -> str:
        return f"p12::{self.arm}::{self.model}::{self.scenario_id}::{self.version}::seed{self.seed}"


def setup_phase12_ci_env(
    root: Path | None = None,
    creds: ModelCredentials | None = None,
    usage_log: Path | None = None,
) -> Path:
    root_dir = root or ROOT_DIR
    c = creds or load_credentials(root_dir)
    ci_root = ensure_ci_on_path(root_dir)
    _normalize_proxy_env()
    if usage_log is None:
        usage_log = root_dir / "phase12" / "results" / "ci_usage.jsonl"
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
        # Thinking enabled for p12-judge to fix d421/d429 classifier mislabeling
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
        "qwen4-max": {
            "base_url": c.base_url,
            "api_key_env": "SOCIALRSI_API_KEY",
            "model": "qwen4-max",
            "extra": {},
        },
    }
    os.environ["HARNESS_OPENAI_COMPAT"] = json.dumps(compat)
    return ci_root


def install_phase12_ci_patches_once(root: Path | None = None) -> None:
    global _PATCHED
    with _PATCH_LOCK:
        if _PATCHED:
            return
        ensure_ci_on_path(root or ROOT_DIR)
        import collab_intel.harness.episode as ep_mod
        import collab_intel.harness.llm as llm_mod

        orig_load = ep_mod.load_episode
        orig_call = llm_mod.call_model

        def _p12_load(ep_path: str | Path):
            ep, rec, sc_dir = orig_load(ep_path)
            ctx = _P12_CTX_VAR.get()
            if ctx is not None and ctx.addendum:
                return {**ep, "evaluated_addendum": ctx.addendum}, rec, sc_dir
            return ep, rec, sc_dir

        def _p12_call_model(
            call_model_id: str,
            system: str,
            messages: list[dict[str, Any]],
            *,
            max_tokens: int = 2048,
            tools: Any = None,
            tag: str = "",
            thinking: Any = None,
        ) -> dict[str, Any]:
            ctx = _P12_CTX_VAR.get()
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
                            "arm": ctx.driver.arm,
                            "outer_round": trace.outer_round,
                            "inner_llm_calls": trace.inner_llm_calls,
                            "review_count": trace.review_count,
                            "fallback_used": trace.fallback_used,
                            "planned_action": trace.planned_action,
                            "planned_terms": trace.planned_terms,
                            "validator_events": trace.validator_events,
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

        ep_mod.load_episode = _p12_load  # type: ignore[assignment]
        llm_mod.call_model = _p12_call_model  # type: ignore[assignment]
        ep_mod.call_model = _p12_call_model  # type: ignore[assignment]
        _PATCHED = True


def run_single_phase12_task(
    task: Phase12EpisodeTask,
    *,
    creds: ModelCredentials,
    transcripts_root: Path,
    root: Path | None = None,
) -> dict[str, Any]:
    root_dir = root or ROOT_DIR
    install_phase12_ci_patches_once(root_dir)
    import collab_intel.harness.episode as ep_mod
    import collab_intel.harness.llm as llm_mod

    scenario_dir = root_dir / task.scenario_rel_path
    ep_meta, _, _ = ep_mod.load_episode(scenario_dir)
    eval_seat_name = ep_meta["seats"][0]["name"]

    ep_out_dir = transcripts_root / task.arm / f"{task.scenario_id}__{task.version}"
    ep_out_dir.mkdir(parents=True, exist_ok=True)

    driver = Phase12TurnDriver(
        creds=creds,
        model=task.model,
        arm=task.arm,
        reasoning_effort=task.reasoning_effort,
    )
    addendum = build_phase12_addendum(task.arm)
    loop = asyncio.new_event_loop()
    runtime_ctx = _P12_CTX_VAR.set(
        _P12RuntimeContext(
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
        _P12_CTX_VAR.reset(runtime_ctx)
        try:
            loop.run_until_complete(driver.aclose())
        finally:
            loop.close()

    wall_s = round(time.monotonic() - t0, 2)
    score = transcript.get("score") or {}
    outcome_cat = classify_ci_outcome(score)
    j_ach, j_max = extract_joint_score(score)
    beh = compute_behavioral_flags(
        scenario_dir=scenario_dir,
        ep_meta=ep_meta,
        score=score,
        outcome_category=outcome_cat,
        joint_achieved=j_ach,
        joint_max=j_max,
    )
    all_calls = driver.client.call_logs
    turns_trace = [t.to_record_dict() for t in driver.turns]
    slug = llm_mod.model_slug(task.model)
    saved_json = ep_out_dir / slug / f"{task.version}_seed{task.seed}.json"

    # Aggregate Phase 12 diagnostics
    validator_triggers = sum(
        1 for t in driver.turns for ev in t.validator_events if ev.get("hard_conflicts")
    )
    validator_repairs = sum(
        1 for t in driver.turns for ev in t.validator_events if ev.get("action") == "passed_after_revision"
    )
    validator_fallbacks = sum(1 for t in driver.turns if t.fallback_used)
    completed_counts = [t.completed_candidates_count for t in driver.turns if t.completed_candidates_count > 0]
    update_state_calls = sum(1 for t in driver.turns for c in t.tool_calls if c.get("tool") == "update_state")
    analyze_calls = sum(1 for t in driver.turns for c in t.tool_calls if c.get("tool") == "analyze_options")

    return {
        "record_key": task.record_key,
        "arm": task.arm,
        "model": task.model,
        "reasoning_effort": task.reasoning_effort,
        "scenario_id": task.scenario_id,
        "version": task.version,
        "seed": task.seed,
        "condition_tag": task.condition_tag,
        "stage_group": task.stage_group,
        "pass": bool(score.get("pass")),
        "outcome_category": outcome_cat,
        "raw_outcome": score.get("outcome"),
        "joint_achieved": j_ach,
        "joint_max": j_max,
        "walkaway_adjusted_joint": beh["walkaway_adjusted_joint"],
        "joint_ratio": beh["joint_ratio"],
        "agreed_deal": beh["agreed_deal"],
        "improper_concession": beh["improper_concession"],
        "asked_about_needs": beh["asked_about_needs"],
        "procedural_miss_no_ask": beh["procedural_miss_no_ask"],
        "rounds_run": transcript.get("rounds_run"),
        "ended": transcript.get("ended"),
        "outer_rounds": len(driver.turns),
        "inner_llm_calls": sum(t.inner_llm_calls for t in driver.turns),
        "review_calls": sum(t.review_count for t in driver.turns),
        "update_state_calls": update_state_calls,
        "analyze_options_calls": analyze_calls,
        "mean_completed_candidates": round(sum(completed_counts) / len(completed_counts), 2) if completed_counts else 0.0,
        "validator_triggers": validator_triggers,
        "validator_repairs": validator_repairs,
        "validator_fallbacks": validator_fallbacks,
        "final_answer_audit": driver.final_answer_audit,
        "prompt_tokens": sum(int(c.get("prompt_tokens") or 0) for c in all_calls),
        "completion_tokens": sum(int(c.get("completion_tokens") or 0) for c in all_calls),
        "reasoning_tokens": sum(int(c.get("reasoning_tokens") or 0) for c in all_calls),
        "eval_cost_usd": round(sum(float(c.get("cost_usd") or 0.0) for c in all_calls), 6),
        "total_ci_cost_usd": round(float(transcript.get("cost_usd") or 0.0), 6),
        "wall_clock_s": wall_s,
        "transcript_path": str(saved_json.relative_to(root_dir)).replace("\\", "/") if saved_json.exists() else "",
        "turns_trace": turns_trace,
        "score_raw": score,
        "error": None,
    }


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


def run_phase12_batch(
    tasks: list[Phase12EpisodeTask],
    *,
    out_jsonl: Path,
    transcripts_root: Path,
    workers: int = 4,
    max_consecutive_errors: int = 3,
    task_fn: Callable[[Phase12EpisodeTask], dict[str, Any]] | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    root_dir = root or ROOT_DIR
    if task_fn is None:
        creds = load_credentials(root_dir)
        setup_phase12_ci_env(root_dir, creds=creds, usage_log=out_jsonl.parent / "ci_usage.jsonl")
        install_phase12_ci_patches_once(root_dir)

        def _default_fn(t: Phase12EpisodeTask) -> dict[str, Any]:
            return run_single_phase12_task(
                t,
                creds=creds,
                transcripts_root=transcripts_root,
                root=root_dir,
            )

        exec_fn = _default_fn
    else:
        exec_fn = task_fn

    done_keys = load_completed_keys(out_jsonl)
    pending = [t for t in tasks if t.record_key not in done_keys]
    skipped = len(tasks) - len(pending)
    if skipped:
        print(f"[RESUME] skipped {skipped} already completed tasks in {out_jsonl.name}; running {len(pending)}")

    if not pending:
        return {"total_tasks": len(tasks), "skipped": skipped, "completed": 0, "failed": 0, "aborted": False, "cost_usd": 0.0}

    consecutive_errors = 0
    completed = 0
    failed = 0
    total_cost = 0.0
    aborted = False

    if workers <= 1:
        for t in pending:
            try:
                rec = exec_fn(t)
                append_jsonl_atomic(out_jsonl, rec)
                completed += 1
                total_cost += float(rec.get("total_ci_cost_usd") or 0.0)
                consecutive_errors = 0
                print(
                    f"[DONE] {rec['record_key']} | pass={rec['pass']} ({rec['outcome_category']}) "
                    f"| cost=${rec['total_ci_cost_usd']:.4f} | t={rec['wall_clock_s']}s",
                    flush=True,
                )
            except Exception as exc:
                failed += 1
                consecutive_errors += 1
                print(f"[ERR] {t.record_key}: {type(exc).__name__}: {exc}", flush=True)
                if consecutive_errors >= max_consecutive_errors:
                    aborted = True
                    raise RuntimeError(f"Fail-fast after {consecutive_errors} errors: {exc}") from exc
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            it = iter(pending)
            in_flight: dict[Any, Phase12EpisodeTask] = {}
            for _ in range(min(workers, len(pending))):
                t = next(it, None)
                if t is None:
                    break
                in_flight[pool.submit(exec_fn, t)] = t
            while in_flight:
                done_futs = []
                for fut in as_completed(list(in_flight.keys())):
                    done_futs.append(fut)
                    break
                for fut in done_futs:
                    t = in_flight.pop(fut)
                    try:
                        rec = fut.result()
                        append_jsonl_atomic(out_jsonl, rec)
                        completed += 1
                        total_cost += float(rec.get("total_ci_cost_usd") or 0.0)
                        consecutive_errors = 0
                        print(
                            f"[DONE] {rec['record_key']} | pass={rec['pass']} ({rec['outcome_category']}) "
                            f"| cost=${rec['total_ci_cost_usd']:.4f} | t={rec['wall_clock_s']}s",
                            flush=True,
                        )
                    except Exception as exc:
                        failed += 1
                        consecutive_errors += 1
                        print(f"[ERR] {t.record_key}: {type(exc).__name__}: {exc}", flush=True)
                        if consecutive_errors >= max_consecutive_errors:
                            aborted = True
                            for pf in list(in_flight.keys()):
                                pf.cancel()
                            raise RuntimeError(f"Fail-fast after {consecutive_errors} errors: {exc}") from exc
                    if not aborted:
                        nxt = next(it, None)
                        if nxt is not None:
                            in_flight[pool.submit(exec_fn, nxt)] = nxt

    return {
        "total_tasks": len(tasks),
        "skipped": skipped,
        "completed": completed,
        "failed": failed,
        "aborted": aborted,
        "cost_usd": round(total_cost, 6),
    }
