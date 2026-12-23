"""P71 RHS intervention. Two new on/off pairs per activated seat. Default is an offline prefix check."""
from __future__ import annotations

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from decimal import Decimal
import json
import os
from pathlib import Path
from threading import BoundedSemaphore
from urllib.parse import urlparse

from reports.SocialExec_20261220.p66.core import save_table
from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p67.meter import Meter
from reports.SocialExec_20261220.p69.analyze import ledger
from reports.SocialExec_20261220.p70 import design as d
from reports.SocialExec_20261220.p70.play import advice, request_stamp
from socialrsi.agents.socialexec_checks import CheckedSocialExecAgent
from socialrsi.runtime.accounting import ACTIVE_REQUEST, decision_scope
from socialrsi.runtime.storage import run_lock
from . import online

HERE = online.HERE
ROOT = online.RUN / "fork"
REPEATS = (1, 2)


def tasks(cases, *, preview=False):
    for case in cases:
        if case.game != "rhs":
            continue
        key = online.key(case)
        if preview:
            turns = [d.read(p) for p in sorted((online.ROOT / "turns" / key).glob("*.json"))]
        else:
            parent = d.read(online.ROOT / "finished" / (key + ".json"))
            assert parent["pair"] == case.pair and len(parent["turns"]) == 50
            turns = parent["turns"]
        trigger = next((t["turn"] for t in turns if t["revision"]["shown"]), None)
        if trigger:
            for rep in ((0,) if preview else REPEATS):
                for show in (False, True):
                    name = f"{key}_{'on' if show else 'off'}{rep}"
                    yield name, case, trigger, turns[:trigger], show


class PreviewDone(Exception):
    pass


def fork(job, case, trigger, prefix, show, sem, profile=None):
    key, task = online.key(case), case.task
    seat = task.evaluated_seat
    calls, turns = [], []
    with world.opening(task.manifest_entry()) as (game, state), (
            d.suite.ToolChat(profile) if profile else nullcontext(None)) as client:

        def chat(model, system, messages, **kwargs):
            stamp = request_stamp(case, model, system, messages, kwargs)
            ordinal = f"{len(calls)+1:04d}.json"
            if idx == trigger and len(calls) == before:
                first = prefix[-1]
                assert view_hash == first["view"] and advice(actor.workspace.audit[0]) == first["advice"]
                assert actor._audit["alternative"] == first["revision"]["alternative"]
                assert actor._audit["shown"] == show
                original = d.read(online.ROOT / "memo" / key / ordinal)
                assert (original["stamp"] == stamp) == show and original["turn"] == idx
                if not client:
                    raise PreviewDone
            shared = idx < trigger
            path = (online.ROOT / "memo" / key if shared else ROOT / "memo" / job) / ordinal
            if path.exists():
                saved = d.read(path)
                if (saved["turn"], saved["stamp"]) != (idx, stamp):
                    raise RuntimeError(f"Nonidentical input {job} t{idx} {ordinal}")
                response = saved["response"]
            else:
                if shared or not client:
                    raise RuntimeError("No new request in a shared prefix")
                scope = ACTIVE_REQUEST.get()
                if not scope or not scope.journal.admission or scope.decision[0] != idx:
                    raise RuntimeError("Missing paid request scope")
                if (ROOT / ".pause.request").exists():
                    raise RuntimeError("Operator pause")
                response = client(model, system, messages, **kwargs)
                d.frozen(path, dict(stamp=stamp, turn=idx, response=response))
            calls.append(dict(stamp=stamp, turn=idx, shared=shared))
            return response

        actor = CheckedSocialExecAgent(benchmark=case.game, episode_key=key, seat_name=seat,
                                       call_model=chat, model=d.MODEL, reasoning_effort="low",
                                       docker_image=case.image, semaphore=sem, budget_policy=task.budget_policy,
                                       initial_workspace=case.template, play_check="joint", show_revision=show)
        while not game.is_terminal(state):
            idx, before = len(turns)+1, len(calls)
            view = game.seat_view(state, seat)
            view_hash = d.canonical(view.extra_visible)
            try:
                with decision_scope(idx, view.round_no):
                    result = actor.decide_turn(adapter=game, state=state, seat_name=seat, turn_idx=idx, tag_prefix=key)
            except PreviewDone:
                assert profile is None and idx == trigger
                return dict(job=job, shared=len(calls), trigger=trigger, prefix=d.canonical(turns))
            rev = result.audit["revision"]
            assert result.action and not result.used_fallback
            assert not rev["shown"] or show
            assert result.budget["model_calls"] == len(calls)-before <= 5
            assert result.budget["tool_calls"] + int(rev["reviewed"]) <= 3
            base = advice(result.audit["bash_audit"][0])
            action = result.action.payload
            effects = world.advance(game, state, seat, action)
            row = dict(turn=idx, view=view_hash, advice=base, action=action, effects=effects,
                       alternative=rev.get("alternative"), shown=rev["shown"], rule=rev.get("active_sha256"))
            if idx < trigger:
                assert all(row[k] == prefix[idx-1][k] for k in ("turn", "view", "advice", "action", "effects"))
            turns.append(row)
            d.save_snapshot(ROOT / "turns" / job / f"{idx:03d}.json", row)
        score = game.score(state)
        assert profile and len(turns) == 50 and not score["parse_failed"]
        return dict(job=job, trigger=trigger, show=show, turns=turns, calls=calls,
                    score=score["primary_score"], pair=case.pair)


def summarize(jobs, prior):
    usage, receipts = ledger(ROOT)
    assert usage["unsettled"] == usage["unpriced"] == 0
    total = prior + Decimal(usage["booked"])
    assert total <= d.CAP
    data, summary = {}, []
    for name, case, trigger, prefix, show in jobs:
        record = d.read(ROOT / "finished" / (name + ".json"))
        assert record["pair"] == case.pair and record["show"] == show
        assert record["score"] == sum(t["effects"]["payoff"] for t in record["turns"])
        billed = sum(not c["shared"] for c in record["calls"])
        assert billed <= sum(r["ok"] for r in receipts[name])
        with world.opening(case.task.manifest_entry()) as (game, state):
            seat = case.task.evaluated_seat
            for step in record["turns"]:
                assert d.canonical(game.seat_view(state, seat).extra_visible) == step["view"]
                assert world.advance(game, state, seat, step["action"]) == step["effects"]
            assert game.is_terminal(state) and game.score(state)["primary_score"] == record["score"]
        suffix = record["turns"][trigger-1:]
        changes = [s for s in suffix if s["alternative"]]
        matches = [s for s in changes if s["alternative"] == s["action"]]
        summary.append(dict(job=name, trigger=trigger, show=int(show), score=record["score"],
                            after=sum(s["effects"]["payoff"] for s in suffix), shared=len(record["calls"])-billed,
                            calls=billed, changed=len(changes), shown=sum(t["shown"] for t in suffix),
                            matched=len(matches), matched_payoff=sum(s["effects"]["payoff"] for s in matches),
                            first_action=suffix[0]["action"]["action"], prefix_sha256=d.canonical(record["turns"][:trigger-1])))
        data[name] = record["turns"]
    d.frozen(HERE / "fork_trajectories.json", data)
    d.frozen(HERE / "fork_usage.json", dict(usage, combined=str(total), prior=str(prior)))
    save_table(HERE / "fork_summary.csv", summary)
    print(json.dumps(summary), usage["booked"], flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("preview", "live", "audit"), nargs="?", default="preview")
    args = parser.parse_args()
    os.environ["SOCIALEXEC_STREAM"] = "0"
    cases = d.panel()
    approved = d.read(HERE / "preflight_joint.json")
    assert online.seal(cases) == approved["protocol"]
    jobs = list(tasks(cases, preview=args.action == "preview"))
    if not jobs:
        print("No eligible RHS decisions")
        return
    sem = BoundedSemaphore(1)
    if args.action == "preview":
        with ThreadPoolExecutor(2) as pool:
            print(list(pool.map(lambda job: fork(*job, sem), jobs)))
        return
    usage = d.read(HERE / "online_usage.json")
    assert ledger(online.ROOT)[0]["booked"] == usage["booked"]
    prior = Decimal(usage["combined"])
    if args.action == "live":
        _, profiles = d.suite.load_gateway_credentials_checked([c.task for c in cases if c.game == "rhs"])
        profile, = profiles
        assert (urlparse(profile.base_url).scheme, urlparse(profile.base_url).hostname, profile.model) == (
            "https", "api.galaxywaveai.com", d.MODEL)
        with run_lock(ROOT):
            d.frozen(ROOT / "manifest.json", dict(protocol=d.canonical(approved), prior=str(prior),
                                                  runner=d.sha256_file(Path(__file__)),
                                                  jobs={j[0]: [j[2], d.canonical(j[3])] for j in jobs}))
            meter = Meter(ROOT)
            assert not meter.bad and not meter.pending
            meter.spent += prior

            def worker(job):
                path = ROOT / "finished" / (job[0] + ".json")
                if path.exists():
                    return
                with meter.scope(record_key=job[0], attempt=1, evaluated_model=d.MODEL):
                    try:
                        result = fork(*job, sem, profile)
                        d.frozen(path, result)
                        print(job[0], result["score"], flush=True)
                    finally:
                        meter.abandon(ACTIVE_REQUEST.get())

            with ThreadPoolExecutor(max_workers=d.CONCURRENCY) as pool:
                list(pool.map(worker, jobs))
            assert not meter.bad and not meter.write_failed and not meter.pending
    summarize(jobs, prior)


if __name__ == "__main__":
    main()
