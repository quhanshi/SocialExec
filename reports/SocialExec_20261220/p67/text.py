"""P67 native text. No strategy, case labels, hidden state or comparison answers sent to the model."""
from __future__ import annotations

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import nullcontext
from decimal import Decimal
from urllib.parse import urlparse
import json
import os
import re

from reports.SocialExec_20261220.p60.run import mock
from socialrsi.adapters.models.tool_chat import ToolChat
from socialrsi.experiments import social_tom_suite as suite
from socialrsi.experiments.social_tom_prefix import ADAPTERS
from socialrsi.runtime.accounting import ACTIVE_REQUEST
from socialrsi.runtime.storage import run_lock

from .design import (HERE, MODEL, ROOT, RUN, WAVES, canonical, design, frozen,
                     read, schedule, sha256_file)
from .meter import CAP, MAX_CALL, Meter
from .world import replay

TEXT = RUN / "text"
PREVIEW = HERE / "preflight.json"


def selected():
    specs = schedule()
    assert [r for r, _ in specs] == design()["local_rows"]
    return [(r, t) for r, t in specs if r["wave"]]


def filename(t):
    return canonical(t.pair_key)[:20] + ".json"


def policy_hashes():
    src = ROOT / "src/socialrsi"
    files = [HERE / x for x in ("design.json", "meter.py", "world.py", "text.py")]
    files.extend(src / p for p in ("experiments/social_tom_suite.py", "adapters/models/tool_chat.py",
                                   "runtime/accounting.py", "runtime/transport.py", "agents/tool_loop.py"))
    files.extend(src / "adapters/benchmarks" / g / "adapter.py" for g in ADAPTERS if g in ("ct", "rhs", "hanabi"))
    files.extend(sorted((src / "agents/social_tom").glob("*.py")))
    return {p.relative_to(ROOT).as_posix(): sha256_file(p) for p in files}


def checked_prompt(task, model, system, messages, tools, options):
    if (model, options["reasoning_effort"], options["max_tokens"]) != (MODEL, "low", 32768):
        raise RuntimeError("Changed model or inference budget")
    if tools or task.arm != "text_base":
        raise RuntimeError("Only the native text baseline is authorized")
    wire = json.dumps([system, messages], ensure_ascii=False)
    blocked = ("q_truth", "b_truth", "deck_seed", "env_seed", "opponent_goal", "true_hands",
               "offline_truth", "pair_key", "other_roles", "strategy.py", "auto.py", "r18script",
               task.item_id.lower(), task.other_roles.lower())
    if any(k in wire.lower() for k in blocked) or len(wire.encode()) > 32768:
        raise RuntimeError("Prompt outside the authorized scope or size")
    if any(m["role"] not in ("user", "assistant") for m in messages):
        raise RuntimeError("Unexpected history")
    return canonical([model, "low", 32768, system, messages])


def play(spec, profile=None, openings=None):
    case, task = spec
    live = profile is not None
    hashes = []
    with (ToolChat(profile) if live else nullcontext(mock(task.benchmark))) as chat:
        def checked(model, system, messages, tools=None, **kwargs):
            stamp = checked_prompt(task, model, system, messages, tools, kwargs)
            hashes.append(stamp)
            if not live:
                return chat(model, system, messages, tools=tools, **kwargs)
            if len(hashes) == 1 and openings[task.pair_key] != stamp:
                raise RuntimeError("Opening prompt changed after preflight")
            scope = ACTIVE_REQUEST.get()
            assert scope.decision and scope.journal.admission
            receipt = TEXT / "memo" / filename(task)[:-5] / f"{len(hashes):04d}.json"
            if receipt.is_file():
                saved = read(receipt)
                if saved["stamp"] != stamp:
                    raise RuntimeError("Interrupted game does not replay the same prompt")
                return saved["response"]
            answer = chat(model, system, messages, tools=None, reasoning_effort="low", max_tokens=32768)
            frozen(receipt, dict(stamp=stamp, response=answer))
            return answer

        row, trace = suite.play_social_tom_episode(
            episode=task, adapter_factory=lambda t: ADAPTERS[t.benchmark](),
            partner_controller_factory=lambda *_: None, call_model=checked, control_revision=None)
    if not live:
        assert row["primary_score"] is not None and not row["parse_failed"] and not row["tool_calls"]
        return task.pair_key, hashes[0] if hashes else None
    turns = trace["turns"]
    valid = (row["primary_score"] is not None and not row["parse_failed"] and not row["tool_calls"]
             and not any(s["used_fallback"] for s in turns))
    output = dict(wave=case["wave"], pair=task.pair_key, valid=valid, calls=len(hashes),
                  repairs=sum(int(s["repair_attempted"]) for s in turns), prompts=hashes,
                  termination=row["termination_reason"])
    if valid:
        moves = [turn["audit"]["submitted_action"]["payload"] for turn in turns]
        output["episode"] = replay(case["task"], "text", moves, row["primary_score"], row["termination_reason"])
    return output


def preflight(tasks):
    with ThreadPoolExecutor(max_workers=3) as pool:
        openings = dict(pool.map(play, tasks))
    frozen(PREVIEW, dict(hashes=policy_hashes(), openings=openings, ceiling_usd=str(CAP),
                         reserve_per_request_usd=str(MAX_CALL)))
    print(len(openings), "native A preflights, no external calls", flush=True)


def run(tasks, names):
    preview = read(PREVIEW)
    if preview["hashes"] != policy_hashes():
        raise RuntimeError("Policy changed after preflight")
    _, profiles = suite.load_gateway_credentials_checked([t for _, t in tasks])
    profile, = profiles
    address = urlparse(profile.base_url)
    if address.scheme != "https" or address.hostname != "api.galaxywaveai.com":
        raise RuntimeError("Gateway outside authorized scope")
    with run_lock(TEXT):
        meter = Meter(TEXT)
        if meter.bad:
            raise RuntimeError("Check prior charges before resuming")

        def worker(spec):
            r, task = spec
            path = TEXT / "finished" / filename(task)
            if path.exists():
                row = read(path)
                assert row["pair"] == task.pair_key and row["wave"] == r["wave"]
                return row
            with meter.scope(record_key=task.record_key, attempt=1, evaluated_model=MODEL):
                try:
                    result = play(spec, profile, preview["openings"])
                    frozen(path, result)
                finally:
                    meter.abandon(ACTIVE_REQUEST.get())
            print(r["wave"], task.item_id, task.evaluated_seat, result["valid"], result["calls"],
                  "booked USD", str(meter.spent)[:10], flush=True)
            return result

        for wave in names:
            previous = list(WAVES)[:list(WAVES).index(wave)]
            if any(not (TEXT / "batches" / (n + ".json")).is_file() for n in previous):
                raise RuntimeError("Execute in registered order")
            batch_path = TEXT / "batches" / (wave + ".json")
            if batch_path.exists():
                continue
            count, minimum = WAVES[wave]
            entries = [(r, t) for r, t in tasks if r["wave"] == wave]
            entries.sort(key=lambda x: ("hanabi", "rhs", "ct").index(x[1].benchmark))
            assert len(entries) == count
            registered = TEXT / "opened" / (wave + ".json")
            if not registered.exists() and meter.free() < Decimal(minimum):
                frozen(batch_path, dict(status="skipped_cost", available_usd=str(meter.free())))
                print(wave, "skipped for funding", flush=True)
                continue
            if not registered.exists():
                frozen(registered, dict(available_usd=str(meter.free()), entries=[t.pair_key for _, t in entries]))
            if meter.free() < MAX_CALL:
                break
            with ThreadPoolExecutor(max_workers=16) as pool:
                futures = [pool.submit(worker, x) for x in entries]
                failed = []
                for future in as_completed(futures):
                    if (error := future.exception()) is not None:
                        failed.append(error)
                if failed:
                    if meter.stop:
                        print("P67 funding exhausted", wave, flush=True)
                        return
                    raise failed[0]
                valid = sum(f.result()["valid"] for f in futures)
            assert meter.spent <= CAP
            frozen(batch_path, dict(status="complete", valid=valid, scheduled=count, booked_usd=str(meter.spent)))
            print(wave, valid, "valid, cumulative USD", meter.spent, flush=True)


def main():
    if not __debug__:
        raise RuntimeError("Requires assertions")
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--waves", nargs="+", choices=list(WAVES), default=list(WAVES))
    args = parser.parse_args()
    os.environ["SOCIALEXEC_STREAM"] = "0"
    tasks = selected()
    if args.live:
        run(tasks, args.waves)
    else:
        preflight(tasks)


if __name__ == "__main__":
    main()
