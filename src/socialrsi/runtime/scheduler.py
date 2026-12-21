"""Shared adaptive experiment scheduler, independent of any benchmark."""

from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
import re
import threading
import time
from typing import Any, Callable, TypeVar

T = TypeVar("T")


from socialrsi.runtime.transport import RateLimitSignal, FatalQuotaOrAuthError, classify_failure


def parse_retry_after_seconds(msg: str) -> float | None:
    m = re.search(r"retry[-_\s]?after[:=\s]+(\d+(?:\.\d+)?)", msg or "", re.IGNORECASE)
    return float(m.group(1)) if m else None


def is_explicit_rate_limit_error(exc: BaseException) -> bool:
    if isinstance(exc, RateLimitSignal):
        return True
    txt = str(exc).lower()
    return any(
        tok in txt
        for tok in (
            "429",
            "rate limit",
            "rate_limit",
            "too many requests",
            "rpm limit",
            "tpm limit",
            "concurrency limit",
        )
    )


def is_fatal_auth_or_balance_error(exc: BaseException) -> bool:
    if isinstance(exc, FatalQuotaOrAuthError):
        return True
    txt = str(exc).lower()
    return any(
        tok in txt
        for tok in (
            "401",
            "402",
            "403",
            "invalid api key",
            "authentication",
            "insufficient_quota",
            "insufficient balance",
            "budgetexceeded",
            "budget exceeded",
        )
    )


class BudgetTracker:
    """Thread-safe atomic reservation + settlement tracker enforcing shared paid-queue budget caps."""

    def __init__(self, max_budget_usd: float) -> None:
        self.max_budget_usd = float(max_budget_usd) if max_budget_usd is not None else None
        self._lock = threading.Lock()
        self.spent_usd: float = 0.0
        self.reserved_usd: float = 0.0

    def can_afford(self, est_cost_usd: float) -> bool:
        with self._lock:
            return self.max_budget_usd is None or self.spent_usd + self.reserved_usd + est_cost_usd <= self.max_budget_usd

    def try_reserve(self, est_cost_usd: float) -> bool:
        with self._lock:
            if self.max_budget_usd is not None and self.spent_usd + self.reserved_usd + est_cost_usd > self.max_budget_usd:
                return False
            self.reserved_usd += est_cost_usd
            return True

    def settle(self, reserved_cost_usd: float, actual_cost_usd: float) -> None:
        with self._lock:
            self.reserved_usd = max(0.0, self.reserved_usd - reserved_cost_usd)
            self.spent_usd += max(0.0, float(actual_cost_usd))

    def snapshot(self) -> dict[str, float]:
        with self._lock:
            return {
                "max_budget_usd": round(self.max_budget_usd, 6) if self.max_budget_usd is not None else None,
                "spent_usd": round(self.spent_usd, 6),
                "reserved_usd": round(self.reserved_usd, 6),
            }


@dataclass
class QuotaPoolState:
    name: str
    target_concurrency: int
    max_concurrency: int
    min_concurrency: int = 2
    cooldown_until: float = 0.0
    last_coalesced_429_at: float | None = None
    healthy_since_throttle: int = 0
    paused_fatal_reason: str | None = None
    rate_limit_events: list[dict[str, Any]] = field(default_factory=list)


class AdaptivePoolScheduler:
    """Work-stealing concurrent task runner that steps down ONLY on explicit 429 and recovers automatically."""

    def __init__(
        self,
        *,
        initial_concurrency: int = 16,
        max_concurrency: int = 24,
        min_concurrency: int = 2,
        docker_max_concurrency: int = 6,
        max_task_retries: int = 2,
        coalesce_window_s: float = 2.5,
        recovery_success_threshold: int = 6,
        max_budget_usd: float = 100.0,
        shared_slots: threading.BoundedSemaphore | None = None,
    ) -> None:
        self.initial_concurrency = max(1, initial_concurrency)
        self.max_concurrency = max(self.initial_concurrency, max_concurrency)
        self.min_concurrency = max(1, min_concurrency)
        self.docker_semaphore = threading.BoundedSemaphore(max(1, docker_max_concurrency))
        self.max_task_retries = max_task_retries
        self.coalesce_window_s = coalesce_window_s
        self.recovery_success_threshold = recovery_success_threshold
        self.budget = BudgetTracker(max_budget_usd=max_budget_usd)
        self.shared_slots = shared_slots

        self._lock = threading.Lock()
        self._pools: dict[str, QuotaPoolState] = {}
        self.peak_active_total = 0
        self.timeline: list[dict[str, Any]] = []

    def _get_pool(self, name: str) -> QuotaPoolState:
        with self._lock:
            if name not in self._pools:
                self._pools[name] = QuotaPoolState(
                    name=name,
                    target_concurrency=self.initial_concurrency,
                    max_concurrency=self.max_concurrency,
                    min_concurrency=min(self.min_concurrency, self.initial_concurrency),
                )
            return self._pools[name]

    def borrow_slots(self, pool_name: str, target: int, t_rel: float) -> None:
        """Offer freed queue slots without overriding rate-limit recovery or a job cap."""
        pool = self._get_pool(pool_name)
        with self._lock:
            target = min(target, pool.max_concurrency)
            # Healthy ramp-ups also populate rate_limit_events. Only a real
            # 429 requires this pool to rely on gradual recovery.
            if pool.last_coalesced_429_at is not None or pool.paused_fatal_reason or target <= pool.target_concurrency:
                return
            self.timeline.append({"t_s": round(t_rel, 3), "pool": pool_name, "event": "borrow_slots",
                                  "old_concurrency": pool.target_concurrency, "new_concurrency": target})
            pool.target_concurrency = target

    def _on_rate_limit(self, pool_name: str, exc: BaseException, t_rel: float) -> float:
        retry_after = getattr(exc, "retry_after_s", None) or parse_retry_after_seconds(str(exc)) or 1.5
        now = time.monotonic()
        with self._lock:
            pool = self._pools[pool_name]
            last = pool.last_coalesced_429_at
            coalesced = last is not None and now - last < self.coalesce_window_s
            pool.healthy_since_throttle = 0
            pool.cooldown_until = max(pool.cooldown_until, now + retry_after)
            if not coalesced:
                pool.last_coalesced_429_at = now
                old_target = pool.target_concurrency
                pool.target_concurrency = max(pool.min_concurrency, old_target // 2)
                pool.cooldown_until = max(pool.cooldown_until, now + retry_after)
                ev = {
                    "t_s": round(t_rel, 3),
                    "pool": pool_name,
                    "event": "rate_limit_step_down",
                    "old_concurrency": old_target,
                    "new_concurrency": pool.target_concurrency,
                    "retry_after_s": retry_after,
                    "reason": str(exc)[:180],
                }
                pool.rate_limit_events.append(ev)
                self.timeline.append(ev)
        return float(retry_after)

    def _on_healthy_completion(self, pool_name: str, t_rel: float) -> None:
        with self._lock:
            pool = self._pools[pool_name]
            pool.healthy_since_throttle += 1
            if (
                pool.target_concurrency < pool.max_concurrency
                and pool.healthy_since_throttle >= self.recovery_success_threshold
            ):
                old_t = pool.target_concurrency
                pool.target_concurrency = min(pool.max_concurrency, old_t + 1)
                pool.healthy_since_throttle = 0
                ev = {
                    "t_s": round(t_rel, 3),
                    "pool": pool_name,
                    "event": "rate_limit_recover_step_up",
                    "old_concurrency": old_t,
                    "new_concurrency": pool.target_concurrency,
                }
                pool.rate_limit_events.append(ev)
                self.timeline.append(ev)

    def _on_fatal(self, pool_name: str, exc: BaseException, t_rel: float) -> None:
        with self._lock:
            pool = self._pools[pool_name]
            pool.paused_fatal_reason = repr(exc)
            self.timeline.append({"t_s": round(t_rel, 3), "pool": pool_name, "event": "pool_paused_fatal", "reason": repr(exc)[:180]})

    def run_all(
        self,
        items: list[dict[str, Any]],
        worker_fn: Callable[[dict[str, Any]], dict[str, Any]],
        *,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
        should_stop: Callable[[], str | None] | None = None,
        account_result_cost: bool = True,
    ) -> dict[str, Any]:
        """Execute tasks concurrently with dynamic pool caps, work stealing, and full concurrency telemetry.

        Each item dict supports:
          - `key`: str
          - `pool`: str (default "default")
          - `est_cost_usd`: float (default 0.0)
          - `payload`: Any passed into `worker_fn(item)`
        """
        t0 = time.monotonic()
        pending: list[dict[str, Any]] = [{**it, "_attempts": 0} for it in items]
        active: dict[Future[dict[str, Any]], dict[str, Any]] = {}
        active_by_pool: dict[str, int] = {}
        results: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        retry_count = 0
        rate_limit_count = 0
        stopped_reason = None

        def _emit_progress():
            if on_progress is None:
                return
            now = time.monotonic()
            with self._lock:
                pools = {
                    name: {
                        "target": pool.target_concurrency,
                        "cooldown_s": max(0.0, pool.cooldown_until - now),
                        "paused": pool.paused_fatal_reason is not None,
                    }
                    for name, pool in self._pools.items()
                }
            on_progress({
                "total": len(items), "completed": len(results), "errors": len(errors),
                "active": len(active), "pending": len(pending),
                "active_keys": sorted(it["key"] for it in active.values()),
                "retries": retry_count, "rate_limits": rate_limit_count,
                "elapsed_s": now - t0, "pools": pools,
                "budget": self.budget.snapshot(),
            })

        def _can_dispatch(it: dict[str, Any], now: float) -> bool:
            pname = str(it.get("pool") or "default")
            pool = self._get_pool(pname)
            with self._lock:
                if pool.paused_fatal_reason is not None:
                    return False
                if now < pool.cooldown_until:
                    return False
                if active_by_pool.get(pname, 0) >= pool.target_concurrency:
                    return False
            est = float(it.get("est_cost_usd") or 0.0)
            if self.shared_slots is not None and not self.shared_slots.acquire(blocking=False):
                return False
            if self.budget.try_reserve(est):
                return True
            if self.shared_slots is not None:
                self.shared_slots.release()
            return False

        with ThreadPoolExecutor(max_workers=self.max_concurrency) as executor:
            while pending or active:
                now = time.monotonic()
                # Dispatch as many eligible items as pool quotas allow
                still_waiting: list[dict[str, Any]] = []
                for it in pending:
                    stopped_reason = stopped_reason or (should_stop() if should_stop else None)
                    if stopped_reason:
                        still_waiting.append(it)
                        continue
                    pname = str(it.get("pool") or "default")
                    pool = self._get_pool(pname)
                    if pool.paused_fatal_reason is not None:
                        errors.append({"key": it["key"], "pool": pname, "error": f"PoolPaused: {pool.paused_fatal_reason}"})
                        continue
                    if len(active) < self.max_concurrency and _can_dispatch(it, now):
                        try:
                            fut = executor.submit(worker_fn, it)
                        except BaseException:
                            if self.shared_slots is not None:
                                self.shared_slots.release()
                            raise
                        if self.shared_slots is not None:
                            fut.add_done_callback(lambda _: self.shared_slots.release())
                        active[fut] = it
                        active_by_pool[pname] = active_by_pool.get(pname, 0) + 1
                        cur_tot = len(active)
                        if cur_tot > self.peak_active_total:
                            self.peak_active_total = cur_tot
                        self.timeline.append(
                            {"t_s": round(time.monotonic() - t0, 4), "event": "dispatch", "key": it["key"], "pool": pname, "active_total": cur_tot}
                        )
                    else:
                        still_waiting.append(it)
                pending = still_waiting
                _emit_progress()

                if not active:
                    if stopped_reason:
                        break
                    # Either waiting on cooldown timer or budget exhausted
                    if not pending:
                        break
                    min_cd = min(self._get_pool(str(x.get("pool") or "default")).cooldown_until for x in pending)
                    wait_s = max(0.0, min_cd - time.monotonic())
                    no_budget = all(not self.budget.can_afford(float(x.get("est_cost_usd") or 0.0)) for x in pending)
                    if wait_s == 0.0 and no_budget:
                        # Release unrun items cleanly as budget_stopped
                        for x in pending:
                            errors.append({"key": x["key"], "pool": x.get("pool", "default"), "error": "budget_or_pool_stopped"})
                        pending.clear()
                        break
                    time.sleep(max(0.01, min(wait_s, 0.25)))
                    continue

                done, _ = wait(active.keys(), timeout=0.25, return_when=FIRST_COMPLETED)
                for fut in done:
                    it = active.pop(fut)
                    pname = str(it.get("pool") or "default")
                    active_by_pool[pname] = max(0, active_by_pool.get(pname, 1) - 1)
                    est = float(it.get("est_cost_usd") or 0.0)
                    t_rel = time.monotonic() - t0
                    try:
                        res = fut.result()
                        actual_cost = float(res.get("total_ci_cost_usd") or res.get("cost_usd") or 0.0)
                        self.budget.settle(est, actual_cost if account_result_cost else 0.0)
                        self._on_healthy_completion(pname, t_rel)
                        self.timeline.append(
                            {"t_s": round(t_rel, 4), "event": "complete", "key": it["key"], "pool": pname, "active_total": len(active)}
                        )
                        results.append(res)
                    except Exception as exc:  # noqa: BLE001
                        self.budget.settle(est, 0.0)
                        if getattr(exc,"budget_stop",False):
                            stopped_reason=stopped_reason or str(exc)
                            pending.append(it)
                        elif getattr(exc,"nonretryable",False):
                            errors.append({"key":it["key"],"pool":pname,"error":repr(exc)})
                        elif is_fatal_auth_or_balance_error(exc):
                            self._on_fatal(pname, exc, t_rel)
                            errors.append({"key": it["key"], "pool": pname, "error": repr(exc)})
                        elif is_explicit_rate_limit_error(exc):
                            rate_limit_count += 1
                            self._on_rate_limit(pname, exc, t_rel)
                            it["_attempts"] += 1
                            if it["_attempts"] <= self.max_task_retries + 2:
                                retry_count += 1
                                pending.insert(0, it)
                            else:
                                errors.append({"key": it["key"], "pool": pname, "error": repr(exc)})
                        else:
                            # Single-task bounded retry without dropping global/pool concurrency
                            it["_attempts"] += 1
                            if it["_attempts"] <= self.max_task_retries:
                                retry_count += 1
                                self.timeline.append(
                                    {"t_s": round(t_rel, 4), "event": "task_retry", "key": it["key"], "pool": pname, "attempt": it["_attempts"]}
                                )
                                pending.append(it)
                            else:
                                errors.append({"key": it["key"], "pool": pname, "error": repr(exc)})

        _emit_progress()
        wall_s = round(time.monotonic() - t0, 3)
        throughput = round(len(results) / (wall_s / 60.0), 2) if wall_s > 0 else 0.0
        return {
            "stop_reason": stopped_reason,
            "deferred_count": len(pending),
            "completed_count": len(results),
            "error_count": len(errors),
            "results": results,
            "errors": errors,
            "wall_clock_s": wall_s,
            "peak_concurrency": self.peak_active_total,
            "throughput_per_min": throughput,
            "budget": self.budget.snapshot(),
            "pools": {
                k: {
                    "final_target_concurrency": v.target_concurrency,
                    "paused_fatal_reason": v.paused_fatal_reason,
                    "rate_limit_events": v.rate_limit_events,
                }
                for k, v in self._pools.items()
            },
            "timeline": self.timeline,
        }
