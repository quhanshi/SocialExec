"""Coordinate existing Social-ToM runs in one process, with one balance poller."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shlex
import signal
import threading
import time

from socialrsi.experiments import ct, hanabi, rhs
from socialrsi.experiments.resources import ROOT
from socialrsi.experiments.social_tom_suite import OfflineSmokeBilling, load_gateway_credentials_checked
from socialrsi.agents.social_tom.baseline_specs import LOCAL_METHODS
from socialrsi.runtime.billing import BalanceBudget, load_billing, number
from socialrsi.runtime.controller import (
    SHARED_BATCH, SharedBatchResources, check_balance_owner, frozen_with_transport,
)
from socialrsi.runtime.storage import load_completed_keys, run_lock, save_snapshot

BENCHMARKS = {"ct": ct, "hanabi": hanabi, "rhs": rhs}


@dataclass
class Job:
    benchmark: str
    args: argparse.Namespace
    directory: Path
    episodes: list
    frozen: dict

    def identity(self):
        payload = json.dumps(self.frozen, sort_keys=True, default=str).encode()
        return {"benchmark": self.benchmark, "run_dir": str(self.directory),
                "manifest_sha256": hashlib.sha256(payload).hexdigest()}


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--queue-dir", type=Path, required=True, help="Reuse this ledger directory on resume")
    parser.add_argument("--max-balance-drop", help="Shared USD drawdown admission ceiling")
    parser.add_argument("--concurrency", type=int, help="Initial episode slots divided among jobs")
    parser.add_argument("--max-concurrency", type=int, default=12, help="Total active episode cap")
    parser.add_argument("--docker-concurrency", type=int, default=4, help="Total workspace execution cap")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Validate plans without billing or model calls")
    mode.add_argument("--status", action="store_true", help="Read local queue snapshots without model or billing calls")
    parser.add_argument("--job", action="append",
                        help='Repeat with e.g. "ct --run-id ct1 --split screen --limit 1 --arms A T"')
    options = parser.parse_args(argv)
    options.queue_dir = options.queue_dir.resolve()
    if options.status:
        return options
    if not options.job or options.max_balance_drop is None:
        parser.error("Provide --job and --max-balance-drop to plan or start a queue")
    if options.concurrency is None:
        options.concurrency = min(6, options.max_concurrency)
    if not 1 <= options.concurrency <= options.max_concurrency or options.docker_concurrency < 1:
        parser.error("Invalid concurrency limits")
    if number(options.max_balance_drop) <= 0:
        parser.error("--max-balance-drop must be positive")
    return options


def plan_jobs(options) -> list[Job]:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers()
    for module in BENCHMARKS.values():
        module.add_parser(sub)
    jobs = []
    used = {options.queue_dir}
    share, extra = divmod(options.concurrency, len(options.job))
    for index, spec in enumerate(options.job):
        lexer = shlex.shlex(spec, posix=True)
        lexer.whitespace_split = True
        lexer.escape = lexer.commenters = ""  # retain Windows path separators
        words = list(lexer)
        if not words or words[0] not in BENCHMARKS:
            raise ValueError("Each --job must start with ct, hanabi or rhs")
        name, *words = words
        if words[:1] == ["run"]:
            words.pop(0)
        initial = max(1, share + (index < extra))
        args = parser.parse_args([name, "run", "--concurrency", str(initial),
                                  "--max-concurrency", str(options.max_concurrency),
                                  "--max-balance-drop", options.max_balance_drop,
                                  "--docker-concurrency", str(options.docker_concurrency), "--no-progress", *words])
        if (number(args.max_balance_drop) != number(options.max_balance_drop)
                or args.docker_concurrency != options.docker_concurrency):
            raise ValueError("Set --max-balance-drop and --docker-concurrency at queue level")
        if not 1 <= args.concurrency <= args.max_concurrency <= options.max_concurrency:
            raise ValueError(f"{name} concurrency must fit the global --max-concurrency")
        if args.max_tokens is not None and args.max_tokens < 1:
            raise ValueError("--max-tokens must be positive")
        if args.stop_at:
            datetime.fromisoformat(args.stop_at)
        directory = (args.runs_root / args.run_id).resolve()
        if directory in used or directory.parent != args.runs_root.resolve():
            raise ValueError(f"Expected distinct run directories directly under --runs-root, got {directory}")
        used.add(directory)
        module = BENCHMARKS[name]
        episodes = module.plan(args, run_mode="dev_smoke" if args.split == "smoke" else "screen_live")
        if not episodes or len(set(e.record_key for e in episodes)) != len(episodes):
            raise ValueError(f"Empty or duplicate task keys for {directory}")
        frozen = frozen_with_transport(module.build_manifest(episodes))
        jobs.append(Job(name, args, directory, episodes, frozen))
    return jobs


def preflight(options, jobs):
    root = options.queue_dir
    ledger = root / "balance.json"
    queue = root / "queue.json"
    identity = {"jobs": [job.identity() for job in jobs]}
    if queue.exists():
        if json.loads(queue.read_text(encoding="utf-8")) != identity:
            raise ValueError("Queue jobs or frozen manifests changed. Use a new queue and run IDs.")
        if not ledger.is_file():
            raise ValueError(f"Missing shared balance at {ledger}")
    if (root / "frozen_manifest.json").exists():
        raise ValueError("The queue directory is already an experiment directory")
    plans = []
    for job in jobs:
        check_balance_owner(job.directory, ledger)
        manifest = job.directory / "frozen_manifest.json"
        if manifest.exists() and json.loads(manifest.read_text(encoding="utf-8")) != json.loads(
                json.dumps(job.frozen, default=str)):
            raise ValueError(f"Frozen manifest mismatch in {job.directory}")
        completed = load_completed_keys(job.directory / "episodes.jsonl")
        deps = BENCHMARKS[job.benchmark].check_deps()
        if "smartbot_hanabi" in job.frozen["arms"]:
            from socialrsi.adapters.benchmarks.hanabi.smartbot import BINARY
            if not BINARY.is_file():
                deps = {"ready": False, "error": "Missing SmartBot executable"}
        workspace_ready = not job.frozen["docker_image"] or bool(job.frozen["docker_image_id"])
        plans.append({**job.identity(), "run_id": job.args.run_id, "arms": job.frozen["arms"],
                      "episodes": len(job.episodes), "completed": len(completed.intersection(job.frozen["keys"])),
                      "concurrency": job.args.concurrency, "max_concurrency": job.args.max_concurrency,
                      "ready": deps["ready"] and workspace_ready,
                      "error": deps.get("error") if workspace_ready else "Missing workspace Docker image"})
    return identity, plans


def _slot_allocator(jobs):
    """Redistribute initial shares as short jobs run out of episodes."""
    initial = {job.directory: job.args.concurrency for job in jobs}
    remaining = {job.directory: min(len(job.episodes), job.args.max_concurrency) for job in jobs}
    lock = threading.Lock()

    def target(directory, demand):
        with lock:
            remaining[directory] = min(remaining[directory], demand)
            assigned = {key: min(initial[key], left) for key, left in remaining.items()}
            spare = sum(initial.values()) - sum(assigned.values())
            while spare:
                waiting = [key for key in assigned if assigned[key] < remaining[key]]
                if not waiting:
                    break
                for key in waiting[:spare]:
                    assigned[key] += 1
                    spare -= 1
            return assigned[directory]

    return target


def _dispatch(job, resources):
    token = SHARED_BATCH.set(resources)
    try:
        batch = BENCHMARKS[job.benchmark].dispatch(job.args)["batch"]
        return {key: batch[key] for key in ("run_dir", "state", "completed_now", "pending", "stop_reason")}
    finally:
        resources.slot_target(job.directory, 0)
        SHARED_BATCH.reset(token)


def queue_status(root: Path) -> dict:
    """Read independent snapshots. Only the queue ledger represents account spend."""
    manifest = json.loads((root / "queue.json").read_bytes())
    ledger = json.loads((root / "balance.json").read_bytes())
    jobs = []
    now = time.time()
    for spec in manifest["jobs"]:
        directory = Path(spec["run_dir"])
        path = directory / "progress.json"
        progress = json.loads(path.read_bytes()) if path.is_file() else {}
        usage = progress.get("usage") or {}
        state = progress.get("state", "starting")
        if state == "completed":
            manifest = directory / "frozen_manifest.json"
            keys = set(json.loads(manifest.read_bytes()).get("keys") or []) if manifest.is_file() else set()
            completed = len(keys & load_completed_keys(directory / "episodes.jsonl"))
            if not keys or completed != len(keys) or completed != progress.get("total"):
                state = "incomplete"
                progress["completed"] = completed
        if state in {"running", "draining"} and now - progress["updated_at"] > 15:
            state = "stale_or_interrupted"
        active = list((progress.get("active_status") or {}).values())
        # Older snapshots only report requests and successful_requests.
        # Retries inside the HTTP client do not restart the whole game.
        failed = usage.get("failed_requests")
        if failed is None and usage.get("successful_requests") is not None:
            failed = usage["requests"] - usage["successful_requests"]
        jobs.append({
            "benchmark": spec["benchmark"], "run_id": directory.name, "state": state,
            **{key: progress.get(key, 0) for key in ("completed", "total", "active", "errors", "retries")},
            **{key: usage.get(key, 0) for key in (
                "requests", "successful_requests", "rate_limits", "input_tokens", "output_tokens", "reasoning_tokens"
            )},
            "failed_requests": failed,
            "cached_input_tokens": usage.get("cached_input_tokens"),
            "cache_reported_input_tokens": usage.get("cache_reported_input_tokens"),
            "unknown_usage": usage.get("unknown_usage"),
            "accepted_failed_unknown_usage": usage.get("accepted_failed_unknown_usage"),
            "active_phases": dict(Counter(str(s.get("phase") or "unknown").rsplit(":", 1)[-1] for s in active)),
            "longest_active_s": max((s.get("elapsed_s", 0) for s in active), default=0),
            "max_idle_s": max((s.get("idle_s", 0) for s in active), default=0),
            "stop_reason": progress.get("stop_reason"),
        })
    totals = {k: sum(job[k] for job in jobs) for k in (
        "completed", "total", "active", "errors", "requests", "input_tokens", "output_tokens", "reasoning_tokens"
    )}
    return {"state": "snapshot", "jobs": jobs, "totals": totals,
            "balance": {k: ledger.get(k) for k in ("drawdown", "limit", "unit", "updated_at", "stop_reason")}}


def run(options):
    if options.status:
        return queue_status(options.queue_dir)
    jobs = plan_jobs(options)
    root = options.queue_dir
    if options.dry_run:
        _, plans = preflight(options, jobs)
        return {"api_calls": 0, "queue_dir": str(root), "jobs": plans, "state": "dry_run",
                "max_balance_drop": options.max_balance_drop, "max_concurrency": options.max_concurrency,
                "docker_concurrency": options.docker_concurrency}
    with run_lock(root):
        identity, plans = preflight(options, jobs)
        if any(not p["ready"] for p in plans):
            raise RuntimeError(f"Unavailable dependencies: {[p for p in plans if not p['ready']]}")
        model_tasks = [ep for job in jobs for ep in job.episodes if ep.arm not in LOCAL_METHODS]
        if model_tasks:
            credentials, profiles = load_gateway_credentials_checked(model_tasks)
            provider = load_billing(ROOT, credentials, evaluated_credentials=tuple(profiles))
        else:
            provider = OfflineSmokeBilling()
        with BalanceBudget(root, provider, options.max_balance_drop) as balance:
            balance.require()
            if balance.unit.upper() != "USD":
                raise ValueError("The queue requires USD billing")
            save_snapshot(root / "queue.json", identity)
            resources = SharedBatchResources(
                balance=balance, slots=threading.BoundedSemaphore(options.max_concurrency),
                docker=threading.BoundedSemaphore(options.docker_concurrency), interrupted=threading.Event(),
                manifests={job.directory: job.frozen for job in jobs},
                slot_target=_slot_allocator(jobs),
            )
            previous = signal.signal(signal.SIGINT, lambda *_: resources.interrupted.set())
            try:
                with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
                    results = list(pool.map(lambda job: _dispatch(job, resources), jobs))
            finally:
                signal.signal(signal.SIGINT, previous)
        state = "completed" if all(row["state"] == "completed" for row in results) else "incomplete"
        result = {"state": state, "jobs": results, "balance": balance.snapshot()}
        save_snapshot(root / "result.json", result)
        return result


def main(argv=None):
    result = run(parse_args(argv))
    print(json.dumps(result, indent=2, default=str))
    return 0 if result["state"] in ("completed", "dry_run", "snapshot") else 1
