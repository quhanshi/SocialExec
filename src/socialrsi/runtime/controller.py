"""Reusable experiment controller: freeze plans, resume, progress, pause and budget.

Workers implement task semantics only. The controller owns execution, persistence
and operational APIs. Budget is a dispatch ceiling over known accounted costs,
not a guarantee about unreported charges or already in-flight requests.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import nullcontext
import json
import math
import os
from pathlib import Path
import sys
import time
import traceback

from tqdm import tqdm

from socialrsi.runtime.accounting import UsageJournal, usage_report
from socialrsi.runtime.scheduler import AdaptivePoolScheduler
from socialrsi.runtime.storage import append_jsonl_atomic, load_completed_keys, read_jsonl, run_lock, save_snapshot, repair_jsonl_tail


def query_progress(run_dir: Path) -> dict:
    run_dir = Path(run_dir)
    manifest_path = run_dir / "frozen_manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"No experiment manifest at {run_dir}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    tasks = manifest.get("tasks", [])
    planned = {str(t["record_key"]) for t in tasks if t.get("record_key")}
    completed = load_completed_keys(run_dir / "episodes.jsonl")
    if planned:
        completed &= planned
    count = manifest.get("episodes", 0)
    total = len(planned) if planned else (count if isinstance(count, int) else 0)
    live_path = run_dir / "progress.json"
    live = json.loads(live_path.read_text(encoding="utf-8")) if live_path.is_file() else {}
    age = max(0.0, time.time()-live["updated_at"]) if live.get("updated_at") else None
    state = live.get("state", "legacy_or_not_started")
    if total and len(completed) == total:
        state = "completed"
    elif state in ("running","draining") and age is not None and age > 15:
        state = "stale_or_interrupted"
    failed = {str(r["record_key"]) for r in read_jsonl(run_dir / "episodes.jsonl")
              if r.get("error") is not None and r.get("record_key")}
    groups = defaultdict(lambda: {"total": 0, "completed": 0})
    for task in tasks:
        if not task.get("record_key"):
            continue
        label = "/".join(str(task.get(k, "unknown")) for k in ("model", "reasoning_effort", "arm"))
        groups[label]["total"] += 1
        groups[label]["completed"] += int(str(task["record_key"]) in completed)
    return {**live, "state": state, "run_dir": str(run_dir), "total": total,
            "by_condition": dict(groups),
            "completed": len(completed), "remaining": max(0,total-len(completed)),
            "unresolved_error_keys": len(failed-completed),
            "pause_requested": (run_dir / ".pause.request").exists(),
            "snapshot_age_s": age, "usage": usage_report(run_dir)}


def query_task(run_dir: Path, record_key: str) -> dict:
    run_dir = Path(run_dir)
    progress = query_progress(run_dir)
    manifest = json.loads((run_dir / "frozen_manifest.json").read_text(encoding="utf-8"))
    task = next((t for t in manifest.get("tasks", []) if t.get("record_key") == record_key), None)
    if task is None:
        raise ValueError("Unknown task key in frozen manifest")
    records = [r for r in read_jsonl(run_dir / "episodes.jsonl") if r.get("record_key") == record_key]
    errors = [r for r in read_jsonl(run_dir / "attempt_errors.jsonl") if r.get("record_key") == record_key]
    requests = [r for r in read_jsonl(run_dir / "requests.jsonl") if r.get("record_key") == record_key]
    success = next((r for r in reversed(records) if r.get("error") is None), None)
    active = progress["state"] in ("running","draining") and record_key in progress.get("active_keys", [])
    state = "completed" if success is not None else ("active" if active else ("retry_pending_or_failed" if errors or records else "pending"))
    return {"task": task, "state": state, "result": success,
            "request_count": len(requests), "accounted_usd": sum(r.get("cost_usd") or 0 for r in requests),
            "unpriced_requests": sum(r.get("cost_origin") == "unknown" for r in requests),
            "recent_requests": requests[-10:], "recent_errors": errors[-5:]}


def request_pause(run_dir: Path):
    run_dir = Path(run_dir)
    info = query_progress(run_dir)
    if not (run_dir / "progress.json").exists():
        raise ValueError("This run predates the runtime controller; pause it in its own terminal")
    if info["state"] not in ("running","draining"):
        return {"requested": False, "state": info["state"]}
    (run_dir / ".pause.request").touch()
    return {"requested": True, "state": info["state"], "mode": "drain_inflight_episodes"}


def record_attempt_error(run_dir, item, exc, *, secrets=(), show_progress=True):
    def redact(value):
        for secret in secrets:
            if secret:
                value = value.replace(secret, "[REDACTED]")
        return value
    task = item["task"]
    message = redact(str(exc))
    row = dict(ts=time.time(), record_key=item.get("key", getattr(task,"record_key",None)), attempt=item.get("_attempts",0)+1,
               model=getattr(task,"model",None), arm=getattr(task,"arm",None),
               reasoning_effort=getattr(task,"reasoning_effort",None),
               status_code=getattr(exc,"status_code",None), error_type=type(exc).__name__,
               error=message, traceback=redact(traceback.format_exc()))
    append_jsonl_atomic(run_dir / "attempt_errors.jsonl", row)
    if show_progress:
        tqdm.write(f"[{run_dir.name}] {item['key']} attempt={row['attempt']} "
                   f"{row['error_type']}: {message[:400]}", file=sys.stderr)


def execute_batch(*, tasks, run_dir, frozen, prepare, worker, prices,
                  max_budget_usd, initial_concurrency=16, max_concurrency=24,
                  docker_concurrency=6, show_progress=True, secrets=(),
                  allow_unpriced=False, scheduler_factory=AdaptivePoolScheduler):
    """prepare(run_dir) configures transports; worker(task, scheduler) returns a result."""
    if not math.isfinite(max_budget_usd) or max_budget_usd <= 0:
        raise ValueError("Expected finite positive budget")
    if not 1 <= initial_concurrency <= max_concurrency or docker_concurrency < 1:
        raise ValueError("Invalid concurrency limits")
    run_dir = Path(run_dir)
    with run_lock(run_dir):
        manifest = run_dir / "frozen_manifest.json"
        if manifest.exists():
            if json.loads(manifest.read_text(encoding="utf-8")) != json.loads(json.dumps(frozen, default=str)):
                raise ValueError("Run ID already has a different frozen experiment; use a new run ID")
        else:
            save_snapshot(manifest, frozen)
        (run_dir / ".pause.request").unlink(missing_ok=True)
        out = run_dir / "episodes.jsonl"
        for name in ("episodes.jsonl", "requests.jsonl", "attempt_errors.jsonl", "scheduling.jsonl", "ci_usage.jsonl"):
            repair_jsonl_tail(run_dir / name)
        completed = load_completed_keys(out)
        pending = [t for t in tasks if t.record_key not in completed]
        resumed = len(tasks)-len(pending)
        journal = UsageJournal(run_dir, prices)
        scheduler = scheduler_factory(initial_concurrency=initial_concurrency,
                     max_concurrency=max_concurrency, docker_max_concurrency=docker_concurrency,
                     max_budget_usd=max_budget_usd)
        pause_reason = None
        last_refresh = 0.0
        last_write = 0.0
        live = {}
        started = time.time()

        def stop_reason():
            nonlocal pause_reason
            if pause_reason:
                return pause_reason
            if (run_dir / ".pause.request").exists():
                pause_reason = "operator_pause"
            elif journal.snapshot()["accounted_usd"] >= max_budget_usd:
                pause_reason = "accounted_budget_reached"
            elif not allow_unpriced and journal.snapshot()["unpriced_successes"] > 0:
                # Prior unknown charges also require explicit acknowledgement.
                pause_reason = "unpriced_requests"
            return pause_reason

        def publish(snapshot, *, state=None, force=False):
            nonlocal last_write, live
            now = time.time()
            live = {**snapshot, "total": len(tasks), "completed": resumed+snapshot["completed"],
                    "state": state or ("draining" if pause_reason else "running"),
                    "stop_reason": pause_reason, "pid": os.getpid(), "started_at": started,
                    "updated_at": now, "budget_cap_usd": max_budget_usd,
                    "budget_policy": "dispatch_ceiling_not_hard_cap",
                    "usage": journal.snapshot()}
            if force or now-last_write >= 1:
                save_snapshot(run_dir / "progress.json", live)
                last_write = now

        def wrapped(item):
            task = item["task"]
            with journal.scope(record_key=item["key"], attempt=item["_attempts"]+1,
                               evaluated_model=getattr(task,"model","unknown")):
                try:
                    rec = worker(task, scheduler)
                    if rec.get("record_key") != item["key"] or rec.get("error") is not None:
                        raise ValueError("Worker did not return a completed record for this task")
                    append_jsonl_atomic(out, rec)
                    return rec
                except Exception as exc:
                    record_attempt_error(run_dir, item, exc, secrets=secrets,
                                         show_progress=show_progress)
                    raise

        initial = dict(completed=0, errors=0, active=0, pending=len(pending),
                       retries=0, rate_limits=0, pools={}, elapsed_s=0)
        publish(initial, force=True)
        try:
            if pending and not stop_reason():
                prepare(run_dir)
            items = [{"key": t.record_key, "pool": "shared_gateway", "est_cost_usd": 0.0, "task": t}
                     for t in pending]
            progress = tqdm(total=len(tasks), initial=resumed, desc=run_dir.name, unit="ep",
                            dynamic_ncols=True, file=sys.stderr) if show_progress else nullcontext(None)
            with progress as bar:
                def update(snapshot):
                    nonlocal last_refresh
                    stop_reason()
                    publish(snapshot)
                    if bar is not None:
                        usage = journal.snapshot()
                        target = sum(p["target"] for p in snapshot["pools"].values() if not p["paused"])
                        bar.set_postfix_str(
                            f"done={resumed+snapshot['completed']}, err={snapshot['errors']}, "
                            f"active={snapshot['active']}/{target}, queue={snapshot['pending']}, "
                            f"retry={snapshot['retries']}, 429={snapshot['rate_limits']}, "
                            f"cost={usage['accounted_usd']:.2f}, unknown={usage['unpriced_requests']}"
                            + (f", {pause_reason}" if pause_reason else ""), refresh=False)
                        bar.update(resumed+snapshot["completed"]-bar.n)
                        if time.monotonic()-last_refresh >= 1:
                            bar.refresh()
                            last_refresh = time.monotonic()
                result = scheduler.run_all(items, wrapped, on_progress=update,
                                           should_stop=stop_reason, account_result_cost=False)
            def redact_record(value):
                if isinstance(value, dict):
                    return {k: redact_record(v) for k, v in value.items()}
                if isinstance(value, (list, tuple)):
                    return [redact_record(v) for v in value]
                if isinstance(value, str):
                    for secret in secrets:
                        if secret:
                            value = value.replace(secret, "[REDACTED]")
                return value
            for err in result["errors"]:
                append_jsonl_atomic(out, redact_record({"record_key": err["key"], "error": err["error"]}))
            telemetry = redact_record({k: v for k,v in result.items() if k != "results"})
            append_jsonl_atomic(run_dir / "scheduling.jsonl", telemetry)
            final = dict(completed=result["completed_count"], errors=result["error_count"], active=0, active_keys=[],
                         pending=len(tasks)-resumed-result["completed_count"],
                         retries=live.get("retries",0), rate_limits=live.get("rate_limits",0),
                         pools=live.get("pools",{}), elapsed_s=time.time()-started)
            if not pause_reason and any(p.get('paused_fatal_reason') for p in result.get('pools', {}).values()):
                pause_reason = 'gateway_auth_or_quota'
            state = "completed" if final["pending"] == 0 else ("paused" if pause_reason else "incomplete")
            publish(final, state=state, force=True)
            return {"completed_now": result["completed_count"], "error_count": result["error_count"],
                    "pending": final["pending"], "state": state, "stop_reason": pause_reason,
                    "run_dir": str(run_dir), "usage": journal.snapshot()}
        except BaseException:
            # Completed episodes and billed requests are already durable.
            snapshot = {**initial, "completed": len(load_completed_keys(out))-resumed,
                        "active": 0, "active_keys": [], "elapsed_s": time.time()-started}
            snapshot["pending"] = len(tasks)-resumed-snapshot["completed"]
            publish(snapshot, state="interrupted", force=True)
            raise
