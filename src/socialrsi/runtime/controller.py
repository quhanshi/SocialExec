"""Reusable experiment controller: freeze plans, resume, progress, pause and budget.

Workers implement task semantics only. The controller owns execution, persistence
and operational APIs. Budget is a dispatch ceiling over known accounted costs,
not a guarantee about unreported charges or already in-flight requests.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import ExitStack
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Callable
import json
import math
import os
from pathlib import Path
import sys
import threading
import time
import traceback

from tqdm import tqdm
from socialrsi.runtime.monitor import RuntimeMonitor
from socialrsi.runtime.accounting import UsageJournal, usage_report, ACTIVE_REQUEST, RequestWriteError
from socialrsi.runtime.billing import BalanceBudget, BudgetStop, budget_cause
from socialrsi.runtime.scheduler import AdaptivePoolScheduler
from socialrsi.runtime.storage import (ResultWriteError, _is_transient_permission_error, append_jsonl_atomic,
                                       load_completed_keys, read_jsonl, run_lock, save_snapshot, repair_jsonl_tail)


@dataclass(frozen=True)
class SharedBatchResources:
    """Owned by the queue, borrowed by each experiment controller."""
    balance: BalanceBudget
    slots: threading.BoundedSemaphore
    docker: threading.BoundedSemaphore
    interrupted: threading.Event
    manifests: dict[Path, dict]
    slot_target: Callable[[Path, int], int]


SHARED_BATCH: ContextVar[SharedBatchResources | None] = ContextVar("shared_batch", default=None)


def check_balance_owner(run_dir: Path, shared_path: Path | None) -> None:
    marker = run_dir / "shared_balance.json"
    requests = run_dir / "requests.jsonl"
    progress = run_dir / "progress.json"
    prior = json.loads(progress.read_bytes()) if progress.is_file() else {}
    seen_requests = (prior.get("usage") or {}).get("requests") or 0
    if seen_requests and not requests.is_file():
        raise ValueError("Missing previous request journal, restore the original run")
    if seen_requests or (requests.is_file() and requests.stat().st_size):
        if not (run_dir / "frozen_manifest.json").is_file():
            raise ValueError("Missing original frozen manifest for recorded requests")
        if not marker.is_file() and not (run_dir / "balance.json").is_file():
            raise ValueError("Missing original balance ledger for recorded requests")
    if marker.exists():
        owner = Path(json.loads(marker.read_text(encoding="utf-8"))["path"])
        if owner != shared_path or not owner.is_file():
            raise ValueError(f"Resume {run_dir} with its original shared balance at {owner}")
    if shared_path is not None and (run_dir / "balance.json").exists():
        raise ValueError(f"Cannot replace an independent balance at {run_dir}")


def frozen_with_transport(frozen: dict) -> dict:
    from socialrsi.runtime.transport import retry_stream_disconnect_enabled

    streaming = os.environ.get("SOCIALEXEC_STREAM", "1").lower() not in ("0","false","no","off")
    result = {**frozen, "transport_streaming": streaming}
    # Preserve the original manifest format for default runs. Enabling an
    # extra, potentially billable retry must change the resume identity.
    if streaming and retry_stream_disconnect_enabled():
        result["transport_retry_stream_disconnect"] = True
    else:
        result.pop("transport_retry_stream_disconnect", None)
    return result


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
    elif state == "completed" and total:
        state = "incomplete"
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
                  billing_provider, max_balance_drop, max_tokens=None, initial_concurrency=16, max_concurrency=24,
                  docker_concurrency=6, show_progress=True, secrets=(),
                  scheduler_factory=AdaptivePoolScheduler):
    """prepare(run_dir) configures transports; worker(task, scheduler) returns a result."""
    if max_tokens is not None and (isinstance(max_tokens,bool) or not isinstance(max_tokens,int) or max_tokens<=0):
        raise ValueError("Token budget must be a positive integer or omitted")
    if not 1 <= initial_concurrency <= max_concurrency or docker_concurrency < 1:
        raise ValueError("Invalid concurrency limits")
    run_dir = Path(run_dir)
    shared = SHARED_BATCH.get()
    frozen = frozen_with_transport(frozen)
    streaming = frozen["transport_streaming"]
    with run_lock(run_dir), ExitStack() as stack:
        check_balance_owner(run_dir, shared.balance.path if shared else None)
        if shared and shared.manifests.get(run_dir.resolve()) != frozen:
            raise ValueError(f"Experiment changed after queue preflight: {run_dir}")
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
        journal = UsageJournal(run_dir, prices, streaming=streaming)
        # The scheduler publishes counts only after the corresponding fsync.
        # Older progress can lag the files, but cannot legitimately be ahead.
        progress_path = run_dir / "progress.json"
        if progress_path.is_file():
            prior = json.loads(progress_path.read_bytes())
            before = prior.get("usage") or {}
            now = journal.snapshot()
            if any(now[k] < (before.get(k) or 0) for k in ("requests", "input_tokens", "output_tokens")):
                raise ValueError("Request journal behind durable progress, restore the original run")
            if resumed < (prior.get("completed") or 0):
                raise ValueError("Episode journal behind durable progress, restore the original run")
        if shared:
            balance = shared.balance
            if (billing_provider.url != balance.provider.url or
                    getattr(billing_provider, "api_key", None) != getattr(balance.provider, "api_key", None)):
                raise ValueError("Shared batch requires a single billing account")
            save_snapshot(run_dir / "shared_balance.json", {"path": str(balance.path)})
        else:
            balance = stack.enter_context(BalanceBudget(run_dir,billing_provider,max_balance_drop))
        write_failure = None

        def hard_stop():
            if journal.write_failed:
                return RequestWriteError.reason
            if write_failure:
                return write_failure
            reason=balance.stop_reason()
            if reason:
                return reason
            usage=journal.snapshot()
            if max_tokens is not None and usage["input_tokens"]+usage["output_tokens"]>=max_tokens:
                return "token_budget_reached"
            return None
        journal.admission=hard_stop
        scheduler = scheduler_factory(initial_concurrency=initial_concurrency,
                     max_concurrency=max_concurrency, docker_max_concurrency=docker_concurrency,
                     max_budget_usd=None, **({"shared_slots": shared.slots} if shared else {}))
        if shared:
            scheduler.docker_semaphore = shared.docker
        pause_reason = None
        monitor = RuntimeMonitor(run_dir.name,tasks,enabled=show_progress)
        journal.observer = monitor.event
        last_write = 0.0
        live = {}
        started = time.time()

        def stop_reason():
            nonlocal pause_reason
            if pause_reason:
                return pause_reason
            if monitor.interrupt_requested or (shared and shared.interrupted.is_set()):
                pause_reason = "keyboard_interrupt"
            elif (run_dir / ".pause.request").exists():
                pause_reason = "operator_pause"
            else:
                pause_reason = hard_stop()
            return pause_reason

        def publish(snapshot, *, state=None, force=False):
            nonlocal last_write, live
            now = time.time()
            live = {**snapshot, "total": len(tasks), "completed": resumed+snapshot["completed"],
                    "state": state or ("draining" if pause_reason else "running"),
                    "stop_reason": pause_reason, "pid": os.getpid(), "started_at": started,
                    "updated_at": now, "balance": balance.snapshot(), "token_budget": max_tokens,
                    "budget_policy": "account_drawdown_admission_stop",
                    "usage": journal.snapshot(),
                    "active_status": monitor.active_status(snapshot.get("active_keys",[]))}
            if force or now-last_write >= 1:
                try:
                    save_snapshot(run_dir / "progress.json", live)
                    last_write = now
                except OSError as exc:
                    if force or not _is_transient_permission_error(exc):
                        raise

        def wrapped(item):
            nonlocal write_failure
            task = item["task"]
            with journal.scope(record_key=item["key"], attempt=item["_attempts"]+1,
                               evaluated_model=getattr(task,"model","unknown")):
                try:
                    rec = worker(task, scheduler)
                    if ACTIVE_REQUEST.get().blocked_reason:
                        raise BudgetStop(ACTIVE_REQUEST.get().blocked_reason)
                    if rec.get("record_key") != item["key"] or rec.get("error") is not None:
                        raise ValueError("Worker did not return a completed record for this task")
                    try:
                        append_jsonl_atomic(out, rec)
                    except (OSError, TypeError, ValueError) as error:
                        raise ResultWriteError("Cannot confirm episode write. Check episodes.jsonl before resuming.") from error
                    return rec
                except Exception as exc:
                    blocked=ACTIVE_REQUEST.get().blocked_reason
                    stop = budget_cause(exc)
                    failure = exc if isinstance(exc, ResultWriteError) else stop
                    if isinstance(failure, (ResultWriteError, RequestWriteError)):
                        write_failure = failure.reason
                    elif blocked or stop:
                        raise BudgetStop(blocked or str(stop)) from exc
                    try:
                        record_attempt_error(run_dir, item, failure or exc, secrets=secrets, show_progress=False)
                    except OSError as error:
                        write_failure = write_failure or "attempt_log_write_failed"
                        raise BudgetStop(write_failure) from error
                    if show_progress:
                        monitor.log(f"{item['key']} failed: {type(exc).__name__}")
                    if write_failure:
                        raise BudgetStop(write_failure) from exc
                    raise

        initial = dict(completed=0, errors=0, active=0, pending=len(pending),
                       retries=0, rate_limits=0, pools={}, elapsed_s=0)
        publish(initial, force=True)
        try:
            if pending and not stop_reason():
                prepare(run_dir)
            items = [{"key": t.record_key, "pool": "shared_gateway", "est_cost_usd": 0.0, "task": t}
                     for t in pending]
            with monitor:
                def update(snapshot):
                    stop_reason()
                    if shared:
                        demand = snapshot["active"] + (0 if pause_reason else snapshot["pending"])
                        target = shared.slot_target(run_dir.resolve(), demand)
                        if snapshot["pending"] and not pause_reason:
                            scheduler.borrow_slots("shared_gateway", target, snapshot["elapsed_s"])
                    publish(snapshot)
                    monitor.update(snapshot, journal.snapshot(), resumed, pause_reason, balance=balance.snapshot(), token_limit=max_tokens)
                result = scheduler.run_all(items, wrapped, on_progress=update,
                                           should_stop=stop_reason, account_result_cost=False)
            journal.observer = None
            if not shared:
                balance.close()
            stop_reason()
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
            pause_reason = (RequestWriteError.reason if journal.write_failed else write_failure) or pause_reason or result.get("stop_reason")
            state = "completed" if final["pending"] == 0 else ("paused" if pause_reason else "incomplete")
            publish(final, state=state, force=True)
            return {"completed_now": result["completed_count"], "error_count": result["error_count"],
                    "pending": final["pending"], "state": state, "stop_reason": pause_reason,
                    "run_dir": str(run_dir), "usage": journal.snapshot(), "balance": balance.snapshot(), "token_budget": max_tokens}
        except BaseException:
            if not shared:
                balance.close()
            # Completed episodes and billed requests are already durable.
            snapshot = {**initial, "completed": len(load_completed_keys(out))-resumed,
                        "active": 0, "active_keys": [], "elapsed_s": time.time()-started}
            snapshot["pending"] = len(tasks)-resumed-snapshot["completed"]
            try:
                publish(snapshot, state="interrupted", force=True)
            except OSError:
                pass
            raise
