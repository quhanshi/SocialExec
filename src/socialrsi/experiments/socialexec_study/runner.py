"""One process per batch; at most sixteen workers and one reservation per HTTP attempt."""

from __future__ import annotations

from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from decimal import Decimal
import time

from socialrsi.runtime.monitor import RuntimeMonitor
from socialrsi.runtime.storage import run_lock, save_snapshot

from . import design, hanabi, rhs
from .calls import Meter, Pause, Session
from .common import require
from .gateway import Gateway, scripted
from .journal import CAP, CAP_CNY, RESERVE, Journal, decimal, manifest


def work(job, suite, meter, images, sender=None):
    client = None
    try:
        meter.check()
        if meter.live and sender is None and job.arm != "Program":
            client = Gateway()
        session = Session(job.record_key, meter, sender or client or scripted)
        session.checkpoint()
        if suite == "rhs":
            result = rhs.run(job.data, job.arm, session)
        elif suite == "hanabi":
            result = hanabi.run(job.data, session)
        elif job.arm == "HistoryReplay":
            from .qwen4_full import history

            result = history(job, session)
        elif job.arm in design.ALIASES:
            from .external import run

            result = run(job.data, session, images["guest"])
        else:
            from .games import run

            result = run(job.data, session, images["guest"])
        if session.missing_turn is not None and result.get("score") is None:
            result.update(failure="missing_response", turn=session.missing_turn)
        meter.journal.finish(job.record_key, result)
    finally:
        if client is not None:
            client.close()


def update(meter, futures, remaining, resumed, errors, phase):
    journal, monitor = meter.journal, meter.monitor
    active = list(futures.values())
    total = len(journal.finished())
    snap = dict(
        active_keys=active,
        active=len(active),
        completed=total - resumed,
        pending=remaining,
        errors=len(errors),
        pools={"study": dict(target=meter.workers, paused=bool(meter.stopped))},
    )
    with journal.lock:
        billing = meter.progress if meter.amd else journal.billing()
        usage = {"input_tokens": 0, "output_tokens": 0, **billing["usage"]}
    snap.update(rate_limits=billing["rate_limits"], retries=billing["retries"])
    journal.set(
        "activity",
        dict(
            phase=phase,
            active=active,
            stop_reason=meter.stopped,
            updated=time.time(),
            new_attempts=meter.sent,
            reused_jobs=resumed,
        ),
    )
    if meter.amd:
        budget = journal.get("account") or {"unit": "AMD pts/day"}
    else:
        display_cny = meter.cap_cny * CAP <= meter.cap * CAP_CNY
        ceiling = meter.cap_cny if display_cny else meter.cap
        amount = billing["booked_cny" if display_cny else "booked_usd"]
        budget = dict(
            remaining=str(ceiling - Decimal(amount)),
            drawdown=amount,
            limit=str(ceiling),
            initial=str(ceiling),
            unit=("CNY" if display_cny else "USD") + " (batch incl. reserved)",
        )
    monitor.update(
        snap,
        usage,
        resumed,
        meter.stopped or (None if phase == "running" else phase),
        balance=budget,
        token_limit=None,
    )


def execute(journal, jobs, *, limit=None, show=True, sender=None):
    meta = journal.get("manifest")
    done = journal.finished()
    queue = deque(j for j in jobs if j.record_key not in done)
    require(done <= set(meta["jobs"]), "unregistered result")
    journal.set("pause", False)
    protocol = meta["protocol"]
    title = "SocialExec " + meta["suite"]
    if protocol.get("provider") == "amd":
        require(sender is not None, "AMD runs must use the Qwen4 entry point")
        title += f" {protocol['model']} / {protocol['shard']}"
    with RuntimeMonitor(title, jobs, enabled=show) as mon:
        meter = Meter(journal, live=meta["protocol"]["mode"] == "live", limit=limit, monitor=mon)
        # One credential/availability check before admission, never on a cached
        # rerun or a fixture. Balance changes are not the per-request ledger.
        query_wallet = (
            meter.live
            and sender is None
            and not meter.stopped
            and any(job.arm != "Program" for job in queue)
            and meter.booked_cny + meter.reserve_cny <= meter.cap_cny
            and meter.booked + meter.reserve <= meter.cap
        )
        if query_wallet:
            account = Gateway.account()
            snapshots = journal.get("account") or {}
            snapshots.setdefault("before", account)
            snapshots["latest"] = account
            journal.set("account", snapshots)
            if not account["is_available"] or not any(
                Decimal(w["total_balance"]) > 0 for w in account["balance_infos"]
            ):
                meter.stop("account_balance_exhausted")
        errors, active = {}, {}
        with ThreadPoolExecutor(max_workers=meter.workers, thread_name_prefix="study") as pool:
            try:
                while queue or active:
                    if mon.interrupt_requested or journal.get("pause"):
                        meter.stop("manual_pause")
                    while queue and len(active) < meter.workers and not meter.stopped:
                        j = queue.popleft()
                        f = pool.submit(work, j, meta["suite"], meter, meta["protocol"]["images"], sender)
                        active[f] = j.record_key
                    if not active:
                        break
                    update(meter, active, len(queue), len(done), errors, "running")
                    finished, _ = wait(active, timeout=0.5, return_when=FIRST_COMPLETED)
                    for f in finished:
                        key = active.pop(f)
                        try:
                            f.result()
                        except Pause as exc:
                            meter.stop(str(exc))
                        except Exception as exc:
                            reason = type(exc).__name__
                            if isinstance(exc, (ValueError, RuntimeError, FileNotFoundError)):
                                reason += " " + str(exc)[:280]
                            errors[key] = reason
                            journal.fault(key, reason)
                            mon.log(f"{key} {reason}")
                            meter.stop("worker_failure")
            finally:
                if active:
                    meter.stop("interrupted")
        if query_wallet and meter.sent:
            try:
                snapshots["latest"] = Gateway.account()
                snapshots.pop("refresh_failed", None)
            except (ValueError, RuntimeError):
                snapshots["refresh_failed"] = True
            journal.set("account", snapshots)
        phase = "paused" if meter.stopped else "complete"
        update(meter, {}, len(queue), len(done), errors, phase)
    return journal.status()


def run(
    root,
    suite,
    mode,
    *,
    only=(),
    budget=CAP,
    budget_cny=CAP_CNY,
    limit=None,
    show=True,
    extend=False,
    seal_missing=False,
    **options,
):
    cap = decimal(budget).normalize()
    cap_cny = decimal(budget_cny)
    require(0 < cap_cny <= CAP_CNY, "expected --budget-cny in (0, 20]")
    require(0 < cap <= CAP, "expected --budget-usd in (0, 3]")
    require(mode in ("live", "scripted"), "unknown mode")
    require(limit is None or limit > 0, "request limit must be positive")
    jobs = design.jobs(suite, only, **options)
    with run_lock(root), Journal(root, create=True) as journal:
        images = design.environment(jobs) if suite in ("pilot", "screen", "external") else {}
        settings = design.protocol(suite, mode, images, cap, RESERVE, cap_cny=cap_cny)
        frozen = manifest(suite, only, settings, jobs)
        journal.bind(frozen, extend)
        journal.recover(seal_missing=seal_missing)
        save_snapshot(root / "manifest.json", frozen)
        result = execute(journal, jobs, limit=limit, show=show)
        save_snapshot(root / "status.json", result)
        return result


def resume(root, *, extend=False, **options):
    with Journal(root) as journal:
        spec = journal.get("manifest")
    require(spec, "uninitialized run")
    require(spec["protocol"].get("provider") != "amd", "Resume with the same Qwen4 shard command")
    require(not extend or spec["suite"] == "pilot", "only pilot may be extended to screen")
    return run(
        root,
        "screen" if extend else spec["suite"],
        spec["protocol"]["mode"],
        only=[] if extend else spec["only"],
        budget=spec["protocol"]["budget_usd"],
        budget_cny=spec["protocol"].get("budget_cny", CAP_CNY),
        extend=extend,
        **options,
    )
