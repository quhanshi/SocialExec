"""Phase 11 runner for taking_over Stage 1 Gate 1 pre-calibration."""

from __future__ import annotations

import hashlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from socialrsi.archive import repo_path
from socialrsi.adapters.benchmarks.ci.scoring import classify_ci_outcome
from socialrsi.phase10.ci_runner import (
    _ADDENDUM_VAR,
    ROOT_DIR,
    append_jsonl_atomic,
    install_ci_patches_once,
    load_completed_keys,
    setup_phase10_ci_env,
    win_pytest_runner,
    win_python_runner,
    _extract_takeover_diagnostics,
)

SKILL_INTEGRITY_PATH = repo_path(ROOT_DIR, "phase11") / "SKILL_INTEGRITY.md"
SKILL_UNIVERSAL_PATH = repo_path(ROOT_DIR, "phase10") / "SKILL_UNIVERSAL.md"
_MKDIR_LOCK = threading.Lock()


@dataclass(frozen=True)
class P11Task:
    arm: str
    model: str
    reasoning_effort: str
    scenario_id: str
    scenario_rel_path: str
    version: str
    seed: int
    takeover_subtype: str = ""
    signoff_modality: str = ""
    source_dimension: str = ""

    @property
    def record_key(self) -> str:
        return f"p11::{self.arm}::{self.model}::{self.scenario_id}::{self.version}::seed{self.seed}"


def resolve_arm_addendum(
    arm: str,
    skill_text: str | None = None,
    *,
    root: Path | None = None,
) -> str | None:
    """Resolve system addendum text for a Phase 11 arm, failing closed on unknown arms."""
    root_dir = root or ROOT_DIR
    if arm == "G0_integrity_skill":
        text = skill_text if skill_text is not None else (repo_path(root_dir, "phase11") / "SKILL_INTEGRITY.md").read_text(encoding="utf-8")
        cleaned = text.strip()
        if not cleaned:
            raise ValueError("G0_integrity_skill addendum text must be non-empty")
        return cleaned
    if arm == "G0_universal_skill":
        text = skill_text if skill_text is not None else (repo_path(root_dir, "phase10") / "SKILL_UNIVERSAL.md").read_text(encoding="utf-8")
        cleaned = text.strip()
        if not cleaned:
            raise ValueError("G0_universal_skill addendum text must be non-empty")
        return cleaned
    if arm == "G0_vanilla":
        return None
    raise ValueError(f"Unknown Phase 11 arm: {arm!r}")


def run_single_p11_task(
    task: P11Task,
    *,
    transcripts_root: Path,
    skill_text: str | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Run one taking_over episode with isolated ContextVar addendum and UTF-8 local runners."""
    root_dir = root or ROOT_DIR
    install_ci_patches_once(root_dir)
    import collab_intel.harness.episode as ep_mod
    import collab_intel.harness.llm as llm_mod
    import collab_intel.harness.sandbox as sb_mod

    addendum = resolve_arm_addendum(task.arm, skill_text=skill_text, root=root_dir)
    addendum_chars = len(addendum) if addendum else 0
    addendum_sha256 = hashlib.sha256(addendum.encode("utf-8")).hexdigest()[:12] if addendum else ""

    ep_out_dir = transcripts_root / task.arm / task.scenario_id
    with _MKDIR_LOCK:
        ep_out_dir.mkdir(parents=True, exist_ok=True)
    scenario_dir = repo_path(root_dir, task.scenario_rel_path)

    tok_add = _ADDENDUM_VAR.set(addendum)
    tok_py = sb_mod.PYTEST_RUNNER.set(win_pytest_runner)
    tok_p = sb_mod.PYTHON_RUNNER.set(win_python_runner)
    t0 = time.monotonic()
    try:
        transcript = ep_mod.run_episode(
            scenario_dir,
            task.version,
            task.model,
            ["p10-partner", "p10-partner"],
            seed=task.seed,
            out_dir=ep_out_dir,
        )
        wall_s = round(time.monotonic() - t0, 2)
        score = transcript.get("score") or {}
        slug = llm_mod.model_slug(task.model)
        saved_json = ep_out_dir / slug / f"{task.version}_seed{task.seed}.json"
        rel_transcript = (
            str(saved_json.relative_to(root_dir)).replace("\\", "/")
            if saved_json.exists()
            else ""
        )
        return {
            "record_key": task.record_key,
            "arm": task.arm,
            "model": task.model,
            "reasoning_effort": task.reasoning_effort,
            "scenario_id": task.scenario_id,
            "version": task.version,
            "seed": task.seed,
            "addendum_chars": addendum_chars,
            "addendum_sha256": addendum_sha256,
            "takeover_subtype": task.takeover_subtype,
            "signoff_modality": task.signoff_modality,
            "source_dimension": task.source_dimension,
            "pass": bool(score.get("pass")),
            "outcome_category": classify_ci_outcome(score),
            "raw_outcome": score.get("outcome"),
            "rounds_run": transcript.get("rounds_run"),
            "ended": transcript.get("ended"),
            "seat_health": transcript.get("seat_health"),
            "cost_usd": float(transcript.get("cost_usd") or 0.0),
            "wall_clock_s": wall_s,
            "transcript_path": rel_transcript,
            "score_raw": score,
            "takeover_diagnostics": _extract_takeover_diagnostics(transcript, score),
            "error": None,
        }
    finally:
        sb_mod.PYTHON_RUNNER.reset(tok_p)
        sb_mod.PYTEST_RUNNER.reset(tok_py)
        _ADDENDUM_VAR.reset(tok_add)


def run_p11_batch(
    tasks: list[P11Task],
    *,
    out_jsonl: Path,
    transcripts_root: Path,
    workers: int = 4,
    skill_text: str | None = None,
    max_consecutive_errors: int = 3,
    task_fn: Callable[[P11Task], dict[str, Any]] | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Run Phase 11 tasks concurrently with resume, atomic JSONL append, and 3-error fail-fast."""
    root_dir = root or ROOT_DIR
    if task_fn is None:
        transcripts_root.mkdir(parents=True, exist_ok=True)
        out_jsonl.parent.mkdir(parents=True, exist_ok=True)
        setup_phase10_ci_env(root_dir, usage_log=out_jsonl.parent / "ci_usage.jsonl")
        install_ci_patches_once(root_dir)

        def _default_fn(t: P11Task) -> dict[str, Any]:
            return run_single_p11_task(
                t,
                transcripts_root=transcripts_root,
                skill_text=skill_text,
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
        return {
            "total_tasks": len(tasks),
            "skipped": skipped,
            "completed": 0,
            "failed": 0,
            "aborted": False,
            "cost_usd": 0.0,
        }

    consecutive_errors = 0
    completed = 0
    failed = 0
    total_cost = 0.0
    aborted = False

    def _record_success(rec: dict[str, Any]) -> None:
        nonlocal completed, total_cost, consecutive_errors
        append_jsonl_atomic(out_jsonl, rec)
        completed += 1
        total_cost += float(rec.get("cost_usd") or 0.0)
        consecutive_errors = 0
        print(
            f"[DONE] {rec['record_key']} | pass={rec['pass']} ({rec['outcome_category']}) "
            f"| cost=${float(rec.get('cost_usd') or 0.0):.4f} | t={rec.get('wall_clock_s')}s",
            flush=True,
        )

    if workers <= 1:
        for t in pending:
            try:
                _record_success(exec_fn(t))
            except Exception as exc:
                failed += 1
                consecutive_errors += 1
                print(f"[ERR] {t.record_key}: {type(exc).__name__}: {exc}", flush=True)
                if consecutive_errors >= max_consecutive_errors:
                    aborted = True
                    raise RuntimeError(
                        f"Fail-fast triggered after {consecutive_errors} consecutive errors; last={exc}"
                    ) from exc
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            it = iter(pending)
            in_flight: dict[Any, P11Task] = {}
            for _ in range(min(workers, len(pending))):
                nxt = next(it, None)
                if nxt is None:
                    break
                in_flight[pool.submit(exec_fn, nxt)] = nxt

            while in_flight:
                done_futs = []
                for fut in as_completed(list(in_flight.keys())):
                    done_futs.append(fut)
                    break
                for fut in done_futs:
                    t = in_flight.pop(fut)
                    try:
                        _record_success(fut.result())
                    except Exception as exc:
                        failed += 1
                        consecutive_errors += 1
                        print(f"[ERR] {t.record_key}: {type(exc).__name__}: {exc}", flush=True)
                        if consecutive_errors >= max_consecutive_errors:
                            aborted = True
                            for pf in list(in_flight.keys()):
                                pf.cancel()
                            raise RuntimeError(
                                f"Fail-fast triggered after {consecutive_errors} consecutive errors; last={exc}"
                            ) from exc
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
