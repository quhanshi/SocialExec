"""P71 seat preflight (default) or explicitly requested live run. Never starts P68."""
from __future__ import annotations

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import nullcontext
from decimal import Decimal
import json
import os
from threading import BoundedSemaphore
import time
from urllib.parse import urlparse

from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p67.meter import Meter
from reports.SocialExec_20261220.p69.analyze import ledger
from reports.SocialExec_20261220.p70 import design
from reports.SocialExec_20261220.p70.play import advice, request_stamp
from socialrsi.agents.socialexec_checks import CheckedSocialExecAgent
from socialrsi.runtime.accounting import ACTIVE_REQUEST, decision_scope
from socialrsi.runtime.storage import run_lock
from .transfer import HERE, RUN

ROOT = RUN / "live"


def key(c):
    return f"{c.index:02d}_{c.game}_checked"


def seal(cases):
    previous = design.read(design.HERE / "preflight.json")
    assert design.protocol(cases) == previous["protocol"]
    files = [HERE / "online.py", HERE / "ONLINE.md", design.HERE / "preflight.json",
             design.HERE / "usage.json", design.old.HERE / "analyze.py"]
    files += list((design.ROOT / "src/socialrsi/agents/socialexec_checks").glob("*.py"))
    return dict(study="p71_checked", parent=design.canonical(previous), combined_limit=str(design.CAP),
                mode="joint", inputs={p.relative_to(design.ROOT).as_posix(): design.sha256_file(p)
                                       for p in sorted(files)})


def match(case, semaphore, *, profile=None, expected=None):
    """Identical native environment and scoped turn meter, one checked seat per episode."""
    task, seat, job = case.task, case.task.evaluated_seat, key(case)
    assert (profile is not None) == (expected is not None)
    calls, turns = [], []
    first = {}
    with world.opening(task.manifest_entry()) as (game, state), (
            design.suite.ToolChat(profile) if profile else nullcontext(None)) as client:

        def chat(model, system, messages, **kw):
            stamp = request_stamp(case, model, system, messages, kw)
            if not calls:
                event = actor.workspace.audit[0]
                assert event["scheduled_check"] and not event["preview_clipped"]
                assert "w.moves is completed public history" in str(messages)
                assert "signals." in system and "edit files for this game" not in system
                first.update(view=view_hash, advice=design.canonical(advice(event)),
                             report=design.canonical(json.loads(event["stdout"])), prompt=stamp)
                if expected is not None and first != expected:
                    raise RuntimeError("P71 opening failed validation")
            cached = False
            if client is None:
                response = dict(text=json.dumps(advice(actor.workspace.audit[0])), usage={})
            else:
                scope = ACTIVE_REQUEST.get()
                if not scope or not scope.journal.admission or scope.decision[0] != idx:
                    raise RuntimeError("Missing P71 accounting scope")
                file = ROOT / "memo" / job / f"{len(calls)+1:04d}.json"
                if file.exists():
                    memo = design.read(file)
                    if (memo["stamp"], memo["turn"]) != (stamp, idx):
                        raise RuntimeError(f"Receipt mismatch at {job} turn {idx}")
                    response, cached = memo["response"], True
                else:
                    if (ROOT / ".pause.request").exists():
                        raise RuntimeError("Operator pause")
                    response = client(model, system, messages, **kw)
                    design.frozen(file, dict(turn=idx, stamp=stamp, response=response))
            calls.append(dict(turn=idx, stamp=stamp, cached=cached, finish=response.get("finish_reason"),
                              max_tokens=kw["max_tokens"]))
            return response

        actor = CheckedSocialExecAgent(benchmark=case.game, initial_workspace=case.template,
                                       episode_key=job, seat_name=seat, call_model=chat, model=design.MODEL,
                                       reasoning_effort="low", docker_image=case.image, semaphore=semaphore,
                                       budget_policy=task.budget_policy, play_check="joint")
        while not game.is_terminal(state):
            idx = len(turns) + 1
            before = len(calls)
            view = game.seat_view(state, seat)
            view_hash = design.canonical(view.extra_visible)
            with decision_scope(idx, view.round_no):
                result = actor.decide_turn(adapter=game, state=state, seat_name=seat, turn_idx=idx,
                                           tag_prefix=job)
            assert result.audit["initial_workspace_sha256"] == case.template.sha256
            events, rule = result.audit["bash_audit"], result.audit["revision"]
            checks = [e for e in events if e.get("scheduled_check")]
            assert len(checks) <= 1
            auto = checks[0] if checks else None
            suggested = advice(auto)
            action = result.action.payload if result.action else None
            if client is None:
                assert len(calls) == 1 and action == suggested and not result.used_fallback
                return first
            assert len(calls) - before == result.budget["model_calls"] <= 5
            assert len(events)+rule["guest_calls"] <= result.budget["tool_calls"] <= 3-int(rule["reviewed"])
            effects = world.advance(game, state, seat, action) if action is not None else {}
            record = dict(turn=idx, round=view.round_no, view=view_hash, auto=bool(auto),
                          clipped=bool(auto and auto.get("preview_clipped")), advice=suggested,
                          action=action, agree=suggested == action if suggested and action else None,
                          effects=effects, revision=rule, repair=result.repair_attempted,
                          fallback=result.used_fallback, budget=result.budget, calls=len(calls)-before,
                          manual=len(events)-len(checks), errors=sum(e["exit_code"] != 0 for e in events),
                          bash=events)
            design.save_snapshot(ROOT / "turns" / job / f"{idx:03d}.json", record)
            turns.append(record)
            if action is None:
                game.record_parse_failure(state, seat, result.error_msg or result.error_category)
                break
        score = game.score(state)
        return dict(key=job, arm="checked", game=case.game, pair=case.pair, opening=task.opening_sha256,
                    workspace=case.template.sha256, turns=turns, calls=calls, score=score["primary_score"],
                    end=score["termination_reason"], parse_failed=score["parse_failed"])


def preflight(cases, protocol):
    starts = {}
    previous = design.read(design.HERE / "preflight.json")["starts"]
    with ThreadPoolExecutor(max_workers=design.DOCKER_SLOTS) as pool:
        for c, start in zip(cases, pool.map(lambda c: match(c, None), cases), strict=True):
            old = previous[design.key(c, "adaptive")]
            assert all(start[k] == old[k] for k in ("view", "advice", "report"))
            assert start["prompt"] != old["prompt"]
            starts[key(c)] = start
            print(key(c), "OK", flush=True)
    design.frozen(HERE / "preflight_joint.json", dict(protocol=protocol, starts=starts))


def prior_cost():
    charges, _ = ledger(design.RUN)
    saved = design.read(design.HERE / "usage.json")
    assert design.read(design.RUN / "progress.json")["state"] == "completed"
    assert charges["booked"] == saved["booked"] and charges["unsettled"] == charges["unpriced"] == 0
    return Decimal(charges["booked"])


def run(cases, protocol, scope):
    approved = design.read(HERE / "preflight_joint.json")
    assert protocol == approved["protocol"] and len(approved["starts"]) == 15
    if scope == "long":
        cases = [c for c in cases if c.game != "ct"]
    assert len(cases) == (5 if scope == "long" else 15)
    _, profiles = design.suite.load_gateway_credentials_checked([c.task for c in cases])
    profile, = profiles
    url = urlparse(profile.base_url)
    assert (url.scheme, url.hostname, profile.model) == ("https", "api.galaxywaveai.com", design.MODEL)
    assert design.CAP == 3 and design.CONCURRENCY == 16
    sem = BoundedSemaphore(design.DOCKER_SLOTS)
    with run_lock(ROOT):
        prior = prior_cost()
        design.frozen(ROOT / "frozen_manifest.json", dict(**approved, scope=scope, prior=str(prior),
                                                        keys=[key(c) for c in cases]))
        meter = Meter(ROOT)
        if meter.bad:
            raise RuntimeError("P71 spending needs reconciliation")
        # Each HTTP attempt, including a retry, also reserves its own allowance.
        meter.spent += prior

        def target(c):
            return ROOT / "finished" / (key(c) + ".json")

        def worker(c):
            with meter.scope(record_key=key(c), attempt=1, evaluated_model=design.MODEL):
                try:
                    result = match(c, sem, profile=profile, expected=approved["starts"][key(c)])
                    design.frozen(target(c), result)
                finally:
                    meter.abandon(ACTIVE_REQUEST.get())

        def publish(state, active):
            progress = dict(state=state, updated_at=time.time(), prior=str(prior), usage=meter.snapshot(),
                            completed=sum(target(c).exists() for c in cases), total=len(cases),
                            limit=str(design.CAP), available=str(meter.free()), combined=str(meter.spent),
                            active={k: len(list((ROOT / "turns" / k).glob("*.json"))) for k in active})
            design.save_snapshot(ROOT / "progress.json", progress)
            print(state, progress["completed"], "requests", progress["usage"]["requests"],
                  "combined", round(meter.spent, 6), progress["active"], flush=True)

        with ThreadPoolExecutor(max_workers=design.CONCURRENCY) as pool:
            tasks = {}
            for case in cases:
                if target(case).is_file():
                    result = design.read(target(case))
                    assert result["pair"] == case.pair and result["workspace"] == case.template.sha256
                else:
                    tasks[pool.submit(worker, case)] = key(case)
            pending = set(tasks)
            while pending:
                publish("running", sorted(tasks[t] for t in pending))
                _, pending = wait(pending, timeout=30)
            errors = [f.exception() for f in tasks if f.exception()]
            if errors or meter.bad or meter.write_failed:
                publish("stopped", [])
                if errors:
                    raise errors[0]
                raise RuntimeError("Accounting failure")
            publish("completed", [])


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("preflight", "live"), default="preflight", nargs="?")
    parser.add_argument("--scope", choices=("all", "long"))
    args = parser.parse_args()
    os.environ["SOCIALEXEC_STREAM"] = "0"
    if args.action == "live" and not args.scope:
        parser.error("Provide the authorized scope explicitly")
    cases = design.panel()
    protocol = seal(cases)
    if args.action == "preflight":
        preflight(cases, protocol)
    else:
        run(cases, protocol, args.scope)


if __name__ == "__main__":
    main()
