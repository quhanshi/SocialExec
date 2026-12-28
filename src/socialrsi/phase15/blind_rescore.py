"""Repeat complete blinded scoring once when the frozen output limit prevents measurement."""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from copy import deepcopy
from functools import partial
import hashlib
from pathlib import Path
import sys
import time

from socialrsi.archive import repo_path
from socialrsi.phase15.replay import BLIND_SEED, DEFAULT_RESERVE_USD, MAX_ATTEMPTS, ROOT, RUBRIC_PATH, read_json
from socialrsi.phase15.replay_render import judge_payload, visible
from socialrsi.phase15.replay_runtime import Gateway, Ledger, RequestRunner, SharedQuota, fingerprint, run_lock, save_json
from socialrsi.phase15.replay_score import collaboration_summary, negotiation_summary, parse_rating, rating_consensus
from socialrsi.phase15.sources import SourceMismatch, load_snapshots

BOUND = 16384
PRIOR_BOUND = 3500


def assess_batch(directory: Path, units: list[dict]) -> list[dict]:
    """Read only request completion/parse status when deciding whether to repeat scoring."""
    failed = []
    for unit in units:
        if unit["experiment"] != "collaboration" or not {"S", "X"} <= unit["submitted"].keys():
            continue
        for arm in ("S", "X"):
            for slot, call in enumerate(unit["scores"].get(arm, {}).get("ratings", [])[:2]):
                if call["value"] is not None:
                    continue
                rows = [read_json(path) for path in (directory / "requests" / call["key"]).glob("*.json")]
                if any(row["kind"] in {"parse_error", "retry", "limit"} for row in rows):
                    failed.append({"unit": unit["unit_id"], "arm": arm, "slot": slot, "request_key": call["key"],
                                   "kinds": [row["kind"] for row in rows], "finish_reasons": [row.get("finish_reason") for row in rows]})
    return failed


def validate_prior_payload(prior: Path, experiment: str, slot: int, payload: dict):
    key = fingerprint([["blind", experiment, slot], payload])
    upstream = sorted((prior / "requests" / key).glob("*.json"))
    if not upstream or read_json(upstream[0])["payload"] != payload:
        raise SourceMismatch("The documented original blind payload does not match the targeted score")


async def score_batch(root, prior, output, units, failed, initial, maximum, gateway):
    source = read_json(prior / "freeze.json")
    official = source["mode"] == "paid"
    contexts = {snap["snapshot_id"]: visible(snap) for snap in load_snapshots(root, require_official=official)}
    if any(fingerprint(contexts[snap]) != digest for snap, digest in source["visible_input_fingerprints"].items()):
        raise SourceMismatch("The visible context differs from the original replay freeze")
    rubric_path = root / RUBRIC_PATH
    if hashlib.sha256(rubric_path.read_bytes()).hexdigest() != source["files_sha256"][rubric_path.name]:
        raise SourceMismatch("The rubric differs from the original replay freeze")
    if hashlib.sha256(Path(__file__).with_name("replay_score.py").read_bytes()).hexdigest() != source["files_sha256"]["replay_score.py"]:
        raise SourceMismatch("The score parser differs from the original replay freeze")
    rubric = rubric_path.read_text(encoding="utf-8")
    assignments = []
    for unit in units:
        experiment = unit["experiment"]
        context = contexts[unit["snapshot_id"]]
        for arm, message in unit["submitted"].items():
            payload = judge_payload(context, message, rubric, experiment)
            if payload["max_tokens"] != PRIOR_BOUND:
                raise SourceMismatch("The original blinded score limit differs from the frozen bound")
            for slot in range(2 if experiment == "collaboration" else 1):
                validate_prior_payload(prior, experiment, slot, payload)
            assignments.append((unit, arm, message, context, {**payload, "max_tokens": BOUND}))
        unit["scores"] = {}
    assignments.sort(key=lambda row: fingerprint([BLIND_SEED, row[0]["unit_id"], row[1]]))
    with run_lock(output):
        config = {"source": source, "technical_failure_trigger": failed, "previous_max_tokens": PRIOR_BOUND,
                  "max_tokens": BOUND, "corpus_units": [unit["unit_id"] for unit in units],
                  "corpus_fingerprint": fingerprint([(unit["unit_id"], unit["submitted"]) for unit in units]),
                  "scoring_payload_fingerprint": fingerprint([row[4] for row in assignments]),
                  "repeat_pipeline_fingerprint": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
        freeze = output / "freeze.json"
        if freeze.exists() and read_json(freeze) != config:
            raise SourceMismatch("The output directory already contains a different re-score freeze")
        save_json(freeze, config)
        ledger = Ledger(output / "requests", limit=None, reserve=DEFAULT_RESERVE_USD, attempts=MAX_ATTEMPTS)
        quota = SharedQuota(initial, maximum)
        runner = RequestRunner(gateway, ledger, quota)

        async def evaluate_message(unit, arm, message, context, payload):
            experiment = unit["experiment"]
            parse = partial(parse_rating, context=context, message=message, experiment=experiment)
            slots = range(2 if experiment == "collaboration" else 1)
            calls = await asyncio.gather(*(runner.request(["blind", experiment, slot], payload, parse,
                                                          owner=f"{unit['unit_id']}:{arm}", role=f"{experiment}_judge", priority=0 if experiment == "collaboration" else 1) for slot in slots))
            if experiment == "collaboration":
                rated = rating_consensus(calls)
            else:
                rated = {"qualified": calls[0]["value"]["qualifies"] if calls[0]["value"] else None, "ratings": calls, "rating_key": calls[0]["key"]}
            unit["scores"][arm] = rated
            save_json(output / "units" / unit["unit_path"], unit)

        await asyncio.gather(*(evaluate_message(*row) for row in assignments))
        finished = time.monotonic() - quota.started
        save_json(output / "request_owners.json", runner.owners)
        save_json(output / "telemetry" / f"{time.time_ns()}.json", {
            "peak_active": quota.peak, "initial_target": initial, "final_target": quota.target,
            "max_target": maximum, "wall_s": finished, "timeline": quota.timeline,
            "throughput_per_minute": 60 * sum(row["event"] == "complete" for row in quota.timeline) / max(0.001, finished),
        })
        report = {"mode": "diagnostic_rescore", "provenance": source["provenance"], "units": len(units), "assigned_messages": len(assignments),
                  "cost": ledger.summary(), "attempt_kinds": dict(Counter(row["kind"] for rows in ledger.records.values() for row in rows)),
                  "collaboration": collaboration_summary([unit for unit in units if unit["experiment"] == "collaboration"], verified=False),
                  "negotiation": negotiation_summary([unit for unit in units if unit["experiment"] == "negotiation"]),
                  "orig_metadata": str(prior.name), "technical_failure_trigger_count": len(failed)}
        save_json(output / "summary.json", report)
        return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("check", "run"))
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--initial-concurrency", type=int, default=24)
    parser.add_argument("--max-concurrency", type=int, default=32)
    args = parser.parse_args(argv)
    base = repo_path(args.root, "phase15/runs")
    prior = base / "development_diagnostic_v1"
    output = base / "development_diagnostic_rescore_v1"
    try:
        if not (prior / "summary.json").is_file():
            raise ValueError("Wait for the initial request batch to finish before judging the technical trigger")
        units = [read_json(path) for path in sorted((prior / "units").glob("*.json"))]
        failures = assess_batch(prior, units)
        print(f"Initial blind score technical failures on S or X slots: {len(failures)}; unique affected pairs: {len({row['unit'] for row in failures})}")
        if args.mode == "check" or not failures:
            return 0

        async def start():
            gateway = Gateway(args.root)
            try:
                return await score_batch(args.root, prior, output, deepcopy(units), failures, args.initial_concurrency, args.max_concurrency, gateway)
            finally:
                await gateway.close()

        report = asyncio.run(start())
        print(f"Re-scored {report['assigned_messages']} messages with {report['cost']['attempts']} attempts")
        return 0
    except (SourceMismatch, ValueError, RuntimeError, OSError) as error:
        print(f"Blind re-score stopped ({type(error).__name__}): {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
