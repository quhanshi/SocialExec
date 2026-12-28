"""Run one half of the core or expanded SocialExec panel on AMD Radeon Cloud."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from getpass import getpass
import json
import os
from pathlib import Path
import sys

import httpx

from socialrsi.experiments.rhs_qwen import completion_kwargs
from socialrsi.runtime.accounting import guard_paid_request, normalize_usage
from socialrsi.runtime.reasoning import response_reasoning
from socialrsi.runtime.storage import run_lock, save_snapshot
from socialrsi.runtime.transport import classify_failure, retry_after_seconds
from socialrsi.workspace.hanabi_faces import SCHEMA as FACE_SCHEMA

from . import design, report, runner
from .common import MAX_CALLS, MAX_TOKENS, MAX_TOOLS, ROOT, digest, file_digest, require
from .gateway import Reply
from .journal import Journal, manifest

MODEL = "Qwen4-35B-A3B"
EFFORT = "high"  # Radeon Cloud maps medium and high to the same Qwen4 tier.
URL = "https://developer.amd.com.cn/radeon/api/v1/chat/completions"
# Split each board/seed/deck across both keys and keep the four methods together.
# Balance seats, counterparts and P60 effort (A+ plus two S, mirrored for new Hanabi seats).
A = frozenset("""
D01 D02 D03 D04 D15 D17 D20 D22 D26 D27 D29 D32
D10 D12 D41 D43 D45 D46
D05 D06 D07 D33 D34 D35 D52 D56 D57 D58 D59 D60
""".split())


def panel(shard, *, full=False):
    if full:
        from .qwen4_full import panel as expanded

        return expanded(shard, MODEL, EFFORT)
    require(shard in ("A", "B"), "choose shard A or B")
    jobs = []
    for job in design.games("screen"):
        if job.arm not in design.PILOT or (job.scenario in A) != (shard == "A"):
            continue
        jobs.append(replace(job, data=replace(job.data, model=MODEL, effort=EFFORT)))
    for arm in design.PILOT:
        counts = Counter(j.data.benchmark for j in jobs if j.arm == arm)
        require(counts == {"ct": 12, "rhs": 6, "hanabi": 12}, "unbalanced Qwen4 panel")
    # Start the long trajectories first. Short CT games fill the tail.
    turns = {"rhs": 50, "hanabi": 36, "ct": 2}
    calls = {"BothChecks": 2, "SelfReview": 2, "Text": 1, "Program": 0}
    return sorted(jobs, key=lambda j: (-turns[j.data.benchmark] * calls[j.arm], j.scenario))


def protocol(shard, images, rpm, *, full=False):
    source = Path(__file__)
    settings = dict(
        schema="socialexec_qwen4_core_v1", provider="amd", shard=shard, mode="live",
        model=MODEL, effort=EFFORT, endpoint=URL, temperature_policy="provider_default", max_tokens=MAX_TOKENS,
        response_format={"type": "json_object"}, concurrency=8, rpm=rpm, images=images,
        calls_per_turn=MAX_CALLS, tools_per_turn=MAX_TOOLS, reviews=1, hanabi_ranks=FACE_SCHEMA,
        code_sha256=digest([design.code_hash("screen"), file_digest(source),
                            file_digest(source.parent.parent / "rhs_qwen.py")]),
    )
    if full:
        from .qwen4_full import MAIN, history_hash

        settings.update(schema="socialexec_qwen4_full_v1", primary=MAIN,
                        native_text=["CodeAct", "CodeActMemory"], history_replies=3,
                        code_sha256=digest([settings["code_sha256"], history_hash()]))
    return settings


class Radeon:
    """One thread-safe client per server, no implicit retries or credential fallback."""

    def __init__(self, client, journal):
        self.client, self.journal = client, journal

    def __call__(self, prompt):
        wire = completion_kwargs(dict(model=MODEL, reasoning_effort=EFFORT,
                                      max_tokens=MAX_TOKENS, messages=prompt.messages()))
        if getattr(prompt, "allow_python", False):
            wire.pop("response_format")  # CodeAct can submit through a fenced Python block.
        guard_paid_request()
        try:
            response = self.client.post(URL, json=wire)
        except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError,
                httpx.ProxyError, httpx.DecodingError) as exc:
            # The server may already have spent points. Keep the original
            # unpriced attempt, and let Session reserve any retry explicitly.
            return Reply(status=None, kind="transport", finish=type(exc).__name__)
        except httpx.TransportError:
            return Reply(status=None, kind="unknown")
        headers = response.headers
        # Account-wide daily points, despite the provider's USD suffix.
        quota = {k: headers.get(f"x-ratelimit-{v}-user-daily-usd")
                 for k, v in (("limit", "limit"), ("remaining", "remaining"), ("drawdown", "used"))}
        if any(quota.values()):
            self.journal.set("account", dict(unit="AMD pts/day", **quota))
        if not response.is_success:
            kind = classify_failure(response.status_code, response.text)
            if response.status_code == 429 and quota["remaining"]:
                try:
                    if Decimal(quota["remaining"]) <= 0:
                        kind = "fatal"
                except InvalidOperation:
                    pass
            return Reply(status=response.status_code, kind="fatal" if kind == "terminal" else kind,
                         retry_after=retry_after_seconds(headers) or 5)
        try:
            data = response.json()
            choice = data["choices"][0]
            text = choice["message"]["content"]
            if text is None and choice.get("finish_reason"):
                text = ""  # e.g. reasoning used all output tokens
            if not isinstance(text, str):
                raise ValueError("unexpected model content type")
        except (ValueError, TypeError, KeyError, IndexError, AttributeError):
            # Distinguish a broken gateway envelope from invalid model JSON.
            # Only the former gets a transport retry. Never retain raw HTML.
            fatal = classify_failure(response.status_code, response.text) == "fatal"
            return Reply(status=response.status_code, kind="fatal" if fatal else "transport",
                         finish="invalid_envelope", request_id=headers.get("x-request-id"))
        return Reply(
            text=text, finish=choice.get("finish_reason"),
            status=response.status_code, request_id=data.get("id"), usage=normalize_usage(data.get("usage")),
            reasoning_content=response_reasoning(data, api_key=self.client.headers["Authorization"][7:]),
        )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("shard", choices=["A", "B"])
    parser.add_argument("--full", action="store_true", help="expanded native comparison with HistoryReplay")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--preview", action="store_true", help="print jobs without reading the key")
    action.add_argument("--check", action="store_true", help="also check the local runtimes, no API")
    action.add_argument("--status", action="store_true")
    action.add_argument("--pause", action="store_true")
    action.add_argument("--merge", nargs=2, type=Path, metavar=("DIR_A", "DIR_B"),
                        help="merge full-panel manifests and games.csv offline")
    parser.add_argument("--rpm", type=int, default=18, help="request starts/minute for this machine")
    parser.add_argument("--max-new-requests", type=int)
    parser.add_argument("--seal-missing", action="store_true", help="mark lost in-flight replies missing")
    args = parser.parse_args(argv)
    name = ("qwen4_full_" if args.full else "qwen4_core_") + args.shard
    root = ROOT / "runs/socialexec_study" / name
    if args.merge:
        from .qwen4_full import merge

        require(args.full, "--merge requires --full")
        target = root.parent / "qwen4_full_summary.json"
        summary = merge(args.merge, MODEL, EFFORT)
        save_snapshot(target, summary)
        for task, block in summary["tables"].items():
            for label, row in block["paired"].items():
                print(task, label, row["conditions"], row["mean"], row["bootstrap95"])
        print(target)
        return 0
    if args.status or args.pause:
        from .__main__ import main as study_main

        return study_main(["pause" if args.pause else "status", "--run", name])
    require(1 <= args.rpm <= 30, "choose --rpm from 1 to 30")
    require(args.max_new_requests is None or args.max_new_requests > 0, "request limit must be positive")
    jobs = panel(args.shard, full=args.full)
    conditions = sorted({j.scenario for j in jobs})
    if args.preview or args.check:
        print(json.dumps(dict(
            shard=args.shard, model=MODEL, effort=EFFORT, temperature_policy="provider_default",
            jobs=len(jobs), conditions=conditions,
            online=sum(j.arm != "Program" for j in jobs), arms=Counter(j.arm for j in jobs),
            games=Counter(j.data.benchmark for j in jobs), new_requests=0,
            images=design.environment(jobs) if args.check else None, run=str(root),
        ), indent=2))
        return 0

    with run_lock(root), Journal(root, create=True) as journal:
        settings = protocol(args.shard, design.environment(jobs), args.rpm, full=args.full)
        # Only migrated ledgers have a recorded cutover. Keep the normal identity check.
        if change := journal.get("sampling_change"):
            settings["sampling_change"] = change
        frozen = manifest("screen", conditions, settings, jobs)
        journal.bind(frozen)
        journal.recover(seal_missing=args.seal_missing)
        save_snapshot(root / "manifest.json", frozen)
        if len(journal.finished()) < len(jobs):
            key = (os.getenv("AMD_API_KEY") or os.getenv("RADEON_API_KEY") or "").strip()
            if not key and sys.stdin.isatty():
                key = getpass(f"AMD key for {args.shard}: ").strip()
            require(key, "set AMD_API_KEY on this server")
            # Allow long reasoning but leave time for a fresh connection on a
            # stalled response. The shared journal caps all physical attempts.
            timeout = httpx.Timeout(620, read=900, connect=30)
            with httpx.Client(headers={"Authorization": f"Bearer {key}"}, timeout=timeout) as client:
                status = runner.execute(journal, jobs, sender=Radeon(client, journal),
                                        limit=args.max_new_requests, show=True)
            save_snapshot(root / "status.json", status)
        else:
            status = journal.status()
        if status["completed"] == len(jobs):
            report.export(root)
        print(f"{name} {status['completed']}/{len(jobs)} | {status.get('stop_reason') or 'complete'} | {root}")
        return 0 if status.get("stop_reason") in (None, "request_limit", "manual_pause") else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, FileNotFoundError) as exc:
        print(f"Qwen4 stopped. {exc}", file=sys.stderr)
        raise SystemExit(2)
