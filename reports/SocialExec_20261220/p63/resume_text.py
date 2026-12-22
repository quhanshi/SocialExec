"""Complete the three overlapping text jobs. Retain the actual balance baseline and every request.

The account drawdown is global. Credit only already priced, wholly overlapping requests in
the OTHER registered jobs on the same account. Never credit an estimate, the job's own
spend or an unobserved future charge. No change to task, limits per call or token caps.
"""
import argparse
import os
from decimal import Decimal, ROUND_DOWN
from functools import partial
from shutil import copyfile

from reports.SocialExec_20261220.p61.verify import check_ledger
from .run import BASE, ROOT, SIZES, STUDY, check, core, manifest, p, read, schedule, sha256_file

ORDER = ("added_rhs", "original_hanabi", "added_hanabi")
PREFIX = STUDY / "overlap"
SOURCE = STUDY / BASE


def snapshot():
    """Take a read-only cut of all jobs before any continuation."""
    if (PREFIX / "cut.json").exists():
        return read(PREFIX / "cut.json")
    hashes = {}
    for batch, size in SIZES.items():
        src = SOURCE / batch
        stop = read(src / "progress.json")
        check(stop["state"] == ("paused" if batch in ORDER else "completed"), "Unexpected starting state")
        if batch in ORDER:
            check(stop["stop_reason"] == "balance_budget_reached", "Only shared drawdown covered")
        checks = list((src/"checkpoints").glob("*.json"))
        check(len(checks)+stop["completed"] == size, "Missing checkpoints")
        journal = list(p.read_jsonl(src / "requests.jsonl"))
        check_ledger(stop, journal)
        turns = sum(len(read(c)["data"]["turns"]) for c in checks)
        if (src / "episodes.jsonl").is_file():
            turns += sum(r["effective_decisions"] for r in p.read_jsonl(src / "episodes.jsonl"))
        check(turns == len(journal) and all(x["ok"] for x in journal), "Non-decision request in A")
        for f in [*(src / k for k in ("progress.json","balance.json","requests.jsonl","frozen_manifest.json")),
                  *checks, *src.glob("episodes.jsonl")]:
            key = f.relative_to(SOURCE)
            target = PREFIX / key
            target.parent.mkdir(exist_ok=True, parents=True)
            if not target.exists():
                copyfile(f,target)
            check(sha256_file(f) == sha256_file(target), "Overlap snapshot changed")
            hashes[key.as_posix()] = sha256_file(target)
    p.save_snapshot(PREFIX / "cut.json", hashes)
    return hashes


def allowance(batch):
    src = PREFIX / batch
    status = read(src / "progress.json")
    start, end = status["started_at"], status["updated_at"]
    ident = read(src / "balance.json")
    check(ident["unit"].upper() == "USD", "Expected USD")
    total = Decimal(0)
    for other in SIZES:
        if other == batch:
            continue
        peer = read(PREFIX / other / "balance.json")
        check(ident["account_id"] == peer["account_id"], "Different gateway account")
        for row in p.read_jsonl(PREFIX / other / "requests.jsonl"):
            if (row["ts"] - row["latency_s"] >= start and row["ts"] <= end and row["ok"]
                    and row["cost_origin"] == "provider_reported" and row["cost_usd"] is not None):
                total += Decimal(str(row["cost_usd"]))
    original = Decimal(read(src / "frozen_manifest.json")["extra"]["max_balance_drop"])
    check(original == Decimal(ident["limit"]) and total > 0, "Not a shared-account stop")
    return original, total.quantize(Decimal("0.01"), rounding=ROUND_DOWN)


def resume(batch, live):
    for key, digest in snapshot().items():
        check(sha256_file(PREFIX / key) == digest, "Changed initial ledger")
    root = SOURCE / batch
    if read(root / "progress.json")["state"] == "completed":
        return
    tasks = schedule(BASE, batch)
    frozen = read(root / "frozen_manifest.json")
    current = manifest(BASE, batch, tasks)
    current["extra"]["openings"] = frozen["extra"]["openings"]
    check(frozen == current == read(root / "preview_manifest.json") == read(PREFIX / batch / "frozen_manifest.json"),
          "Treatment changed")
    check((root / "requests.jsonl").read_bytes().startswith((PREFIX / batch / "requests.jsonl").read_bytes()),
          "Missing paid prefix")
    original, other = allowance(batch)
    print(batch, "own limit", original, "attributed to other concurrent jobs", other, flush=True)
    if not live:
        return
    creds, profiles = core.suite.load_gateway_credentials_checked(tasks)
    profile, = profiles
    billing = p.load_billing(ROOT, creds, evaluated_credentials=tuple(profiles))

    def worker(t, scheduler):
        with p.ToolChat(profile) as chat:
            row, _, _ = core.play(t, frozen, model=chat, root=root, semaphore=scheduler.docker_semaphore)
        return core.suite._with_request_cost(row)

    cfg = frozen["extra"]
    state = p.execute_batch(tasks=tasks, run_dir=root, frozen=frozen, prepare=lambda _:None, worker=worker,
                            prices=p.load_prices(ROOT), billing_provider=billing, secrets=(profile.api_key,),
                            initial_concurrency=cfg["concurrency"], max_concurrency=cfg["concurrency"],
                            docker_concurrency=core.DOCKER, show_progress=False,
                            scheduler_factory=partial(core.AdaptivePoolScheduler, max_task_retries=0),
                            max_tokens=cfg["max_tokens"], max_balance_drop=str(original + other))
    print(batch,state["state"],state["stop_reason"],state["usage"]["requests"],flush=True)
    check(state["state"] == "completed", "Incomplete continuation")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--live", action="store_true")
    args = cli.parse_args()
    os.environ["SOCIALEXEC_STREAM"] = "0"
    for name in ORDER:
        resume(name, args.live)
