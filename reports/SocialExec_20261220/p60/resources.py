"""Apply a documented batch resource amendment without changing any frozen task or inference limit."""
import argparse
from datetime import datetime, timezone
from decimal import Decimal
from functools import partial
import os
from pathlib import Path

from reports.SocialExec_20261220.p60 import run
from socialrsi.experiments.social_tom_checkpoint import EpisodeCheckpoint
from socialrsi.runtime.storage import append_jsonl_atomic


def validate_state(stage, root, tasks, frozen):
    """Open only a resource-paused batch, or stage 2 after the first batch is audited."""
    check, read = run.check, run.read
    if stage == 2:
        prior = run.STUDY / "stage1"
        first = read(prior / "frozen_manifest.json")
        check(read(prior / "progress.json")["state"] == "completed" and
              len(run.p.load_completed_keys(prior / "episodes.jsonl")) == 24 and
              (run.HERE / "stage1/summary.csv").is_file(), "First stage not audited")
        check(all(frozen[k] == first[k] for k in
                  ("budget", "hashes", "workspace_by_game", "upstream", "model", "effort")),
              "Stage inputs differ")
    planned = {t.record_key: t for t in tasks}
    path = root / "progress.json"
    if not path.exists():
        check(stage == 2 and not any((root / f).exists() for f in
              ("frozen_manifest.json", "episodes.jsonl", "requests.jsonl", "balance.json")),
              "Missing previous state")
        return dict(previous="preview", done=0, saved=0, requests=0, tokens=0, drawdown="0")
    status = read(path)
    check(read(root / "frozen_manifest.json") == frozen, "Frozen input drift")
    check(status["state"] == "paused" and status["stop_reason"] in
          ("token_budget_reached", "balance_budget_reached") and not status["active"] and not status["errors"],
          "Only resource-paused incomplete batches can use this entry point")
    done = run.p.load_completed_keys(root / "episodes.jsonl")
    check(len(done) == status["completed"] and done < planned.keys(), "Durable results inconsistent")
    ledger = list(run.p.read_jsonl(root / "requests.jsonl"))
    usage = status["usage"]
    check(len(ledger) == usage["requests"], "Journal inconsistent")
    saved = 0
    for key in {r["record_key"] for r in ledger} - done:
        checkpoint = EpisodeCheckpoint(root, planned[key])
        prior = read(checkpoint.path)["data"]
        check(prior["identity"] == checkpoint._identity(), "Wrong checkpoint")
        checkpoint._verify_requests(prior)
        saved += len(prior["turns"])
    return dict(previous=status["stop_reason"], done=len(done), saved=saved, requests=len(ledger),
                tokens=usage["input_tokens"]+usage["output_tokens"], drawdown=status["balance"]["drawdown"])


def execute(stage, tokens, usd, live=False):
    os.environ["SOCIALEXEC_STREAM"] = "0"
    root = run.STUDY / f"stage{stage}"
    tasks = run.schedule(stage)
    frozen = run.read(root / "preview_manifest.json")
    current = run.manifest(stage, tasks)
    cfg = frozen["extra"]
    current["extra"]["openings"] = cfg["openings"]
    run.check(current == frozen, "Preflight no longer matches")
    event = validate_state(stage, root, tasks, frozen)
    run.check(tokens > event["tokens"] and Decimal(usd).is_finite() and Decimal(usd) > Decimal(event["drawdown"]),
              "Batch guard must leave room to finish")
    event.update(stage=stage, initial_tokens=cfg["max_tokens"], initial_usd=cfg["max_balance_drop"],
                 token_budget=tokens, max_balance_drop=usd, script_sha256=run.sha256_file(Path(__file__)),
                 frozen_sha256=run.sha256_file(root / "preview_manifest.json"))
    print("Batch guard", event, flush=True)
    if not live:
        return 0

    def prepare(folder):
        append_jsonl_atomic(folder / "resource_events.jsonl", dict(event, utc=datetime.now(timezone.utc).isoformat()))

    credentials, profiles = run.suite.load_gateway_credentials_checked(tasks)
    profile, = profiles
    billing = run.p.load_billing(run.ROOT, credentials, evaluated_credentials=tuple(profiles))

    def worker(t, scheduler):
        with run.p.ToolChat(profile) as chat:
            row, _, _ = run.play(t, frozen, model=chat, root=root, semaphore=scheduler.docker_semaphore)
        print("finished", t.item_id, t.evaluated_seat, t.other_roles, t.arm_alias, row["effective_decisions"],
              row["termination_reason"], row.get("resumed_decisions", 0), flush=True)
        return run.suite._with_request_cost(row)

    status = run.p.execute_batch(
        tasks=tasks, run_dir=root, frozen=frozen, prepare=prepare, worker=worker, prices=run.p.load_prices(run.ROOT),
        billing_provider=billing, secrets=(profile.api_key,), initial_concurrency=cfg["concurrency"],
        max_concurrency=cfg["concurrency"], docker_concurrency=cfg["docker_concurrency"], show_progress=False,
        scheduler_factory=partial(run.AdaptivePoolScheduler, max_task_retries=0),
        max_tokens=tokens, max_balance_drop=usd)
    print(status["state"], status["stop_reason"], status["usage"]["requests"], flush=True)
    return int(status["state"] != "completed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", required=True, type=int, choices=(1,2))
    parser.add_argument("--tokens", required=True, type=int)
    parser.add_argument("--usd", required=True)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    raise SystemExit(execute(args.stage, args.tokens, args.usd, args.live))
