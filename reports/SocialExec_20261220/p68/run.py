"""One monitored run directory, one 300-episode plan and two dispatch limits."""
from __future__ import annotations

import argparse
from contextlib import nullcontext
from functools import partial
import json
import os

from socialrsi.experiments import social_tom_suite as suite
from socialrsi.experiments.resources import ROOT, sha256_file
from socialrsi.experiments.social_tom_prefix import ADAPTERS
from socialrsi.runtime.accounting import load_prices
from socialrsi.runtime.billing import load_billing, number
from socialrsi.runtime.controller import execute_batch, query_progress, request_pause
from socialrsi.runtime.scheduler import AdaptivePoolScheduler
from socialrsi.runtime.storage import run_lock

from .plan import COMMON, PILOT, SPECIAL, TOTAL, check, manifest, p67, schedule
from .report import completed, export, references


def directory(offline):
    return ROOT / "runs" / ("socialexec_p68_offline" if offline else "socialexec_p68")


def describe(root, tasks, done):
    pilot = sum(t.record_key in done for t in tasks[:PILOT])
    progress = query_progress(root) if (root / "frozen_manifest.json").exists() else {}
    state = progress.get("state", "not_started")
    if state == "incomplete" and pilot == len(done) == PILOT:
        state = "pilot_complete"
    usage = progress.get("usage", {})
    balance = progress.get("balance", {})
    return dict(run_dir=str(root), mode=tasks[0].run_mode, state=state,
                pilot_done=pilot, pilot_left=PILOT - pilot, full_done=len(done), full_left=TOTAL - len(done),
                active=progress.get("active", 0), unresolved_errors=progress.get("unresolved_error_keys", 0),
                stop_reason=progress.get("stop_reason"), requests=usage.get("requests", 0),
                accounted_usd=usage.get("accounted_usd"), unpriced=usage.get("unpriced_requests"),
                drawdown=balance.get("drawdown"), limit=balance.get("limit"), unit=balance.get("unit"))


def play(task, scheduler, *, root, frozen, profile):
    game = task.benchmark
    client = (suite.ToolChat(profile) if profile is not None else
              nullcontext(getattr(p67.MODULES[game], f"make_scripted_{game}_model")()))
    with client as chat:
        row, _ = suite.play_social_tom_episode(
            episode=task, adapter_factory=lambda ep: ADAPTERS[ep.benchmark](),
            partner_controller_factory=lambda *_: None, call_model=chat,
            semaphore=scheduler.docker_semaphore, docker_image=frozen["docker_image_id"],
            run_dir=root, resume_on_budget_stop=profile is not None)
    row["trace_sha256"] = sha256_file(root / row["trace"])
    return suite._with_request_cost(row) if profile is not None else row


def dispatch(args, root, tasks, done):
    # Include any previously completed remainder even if a partial pilot is resumed
    # after full started. The controller checks progress against the durable journal.
    selected = [t for i, t in enumerate(tasks)
                if args.action == "full" or i < PILOT or t.record_key in done]
    pending = len(selected) - len(done)
    print(f"{args.action}: {pending} pending, {len(done)} reused, directory {root}", flush=True)
    if not pending:
        return dict(completed_now=0, pending=0, error_count=0)
    if not args.offline:
        check(args.max_balance_drop is not None and number(args.max_balance_drop) > 0,
              "Live runs require a positive --max-balance-drop (cumulative account drawdown)")
    os.environ["SOCIALEXEC_STREAM"] = "0"  # Same transport as the matched P67 controls.
    frozen = manifest(tasks)
    locked = root / "frozen_manifest.json"
    if locked.exists():
        check(frozen == p67.read(locked), "Frozen P68 experiment changed. Restore original inputs and code.")
    if args.offline:
        profile, provider, prices, secrets, limit = None, suite.OfflineSmokeBilling(), {}, (), "100"
    else:
        default, profiles = suite.load_gateway_credentials_checked(tasks)
        profile, = profiles
        provider = load_billing(ROOT, default, evaluated_credentials=tuple(profiles))
        prices, secrets, limit = load_prices(ROOT), (profile.api_key,), args.max_balance_drop
    return execute_batch(
        tasks=selected, frozen=frozen, run_dir=root, prepare=lambda _: None,
        worker=partial(play, root=root, frozen=frozen, profile=profile),
        prices=prices, billing_provider=provider, max_balance_drop=limit, secrets=secrets,
        initial_concurrency=args.concurrency, max_concurrency=args.concurrency,
        docker_concurrency=args.docker_concurrency, show_progress=not args.no_monitor,
        scheduler_factory=partial(AdaptivePoolScheduler, max_task_retries=0))


def emit(data):
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str), flush=True)


def run(args):
    root = directory(args.offline)
    if args.action == "pause":
        emit(request_pause(root))
        return 0
    tasks = schedule(offline=args.offline)
    if args.action in ("preview", "status"):
        done = completed(root, tasks, verify=False)
        info = describe(root, tasks, done)
        if args.action == "preview":
            info.update(model=tasks[0].model, effort=tasks[0].effort,
                        max_tokens=tasks[0].budget_policy.max_tokens_per_call,
                        matched_conditions=len(references(tasks)), concurrency=args.concurrency,
                        monitor=not args.no_monitor, panel={
                            g: dict(methods=[*COMMON, SPECIAL[g]],
                                    pilot=sum(t.benchmark == g for t in tasks[:PILOT]),
                                    full=sum(t.benchmark == g for t in tasks))
                            for g in SPECIAL})
        emit(info)
        return 0
    with run_lock(root, ".p68.lock"):
        done = completed(root, tasks)
        batch = None
        if args.action != "report":
            references(tasks)  # verify the control panel before any paid call
            batch = dispatch(args, root, tasks, done)
            done = completed(root, tasks)
        folder = export(root, tasks, done, offline=args.offline)
        info = describe(root, tasks, done)
        if batch:
            info.update(completed_now=batch["completed_now"], pending=batch["pending"])
        emit(dict(**info, summary=str(folder)))
        return int(bool(batch and (batch["error_count"] or batch["pending"])))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["preview", "pilot", "full", "status", "pause", "report"],
                        help="pilot or full runs missing episodes only. Other commands do not call the gateway.")
    parser.add_argument("--offline", action="store_true",
                        help="Scripted models, real engines and a separate smoke directory")
    parser.add_argument("--max-balance-drop", help="Live cumulative account drawdown since first run")
    parser.add_argument("--concurrency", type=int, default=16, help="Gateway workers (default 16)")
    parser.add_argument("--docker-concurrency", type=int, default=4)
    parser.add_argument("--no-monitor", action="store_true", help="Hide the terminal monitor")
    args = parser.parse_args(argv)
    if min(args.concurrency, args.docker_concurrency) < 1:
        parser.error("Concurrency must be positive")
    if args.offline and args.max_balance_drop is not None:
        parser.error("--offline never uses a live billing limit")
    try:
        return run(args)
    except (ValueError, OSError, RuntimeError) as exc:
        parser.exit(2, f"P68: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
