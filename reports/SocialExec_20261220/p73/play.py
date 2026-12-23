"""One independently metered seat. Archive only projections and decisions for analysis."""
from __future__ import annotations

from contextlib import nullcontext
import json
from pathlib import Path
import re

from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p70 import design as d
from reports.SocialExec_20261220.p70.play import request_stamp
from socialrsi.agents.socialexec_compare.agent import ComparedSocialExecAgent, delivery
from socialrsi.agents.socialexec.revisions import encode
from socialrsi.runtime.accounting import ACTIVE_REQUEST, decision_scope
from socialrsi.workspace.paths import digest

HERE = Path(__file__).resolve().parent
RUN = d.ROOT / "runs/socialexec_p73"
ARMS = ("prior", "compare")


def key(case, arm):
    if arm not in ARMS:
        raise ValueError(arm)
    return f"{case.index:02d}_{case.game}_{arm}"


def play(case, template, arm, sem, profile=None, expected=None):
    job, show = key(case,arm), arm == "compare"
    task = case.task
    seat = task.evaluated_seat
    assert (profile is not None) == (expected is not None)
    calls, turns, start = [], [], {}
    with world.opening(task.manifest_entry()) as (engine, state), (
            d.suite.ToolChat(profile) if profile else nullcontext(None)) as client:

        def chat(model, system, messages, **kw):
            stamp = request_stamp(case, model, system, messages, kw)
            if before == len(calls):
                event = actor.workspace.audit[-1]
                assert event["scheduled_check"] and not event["preview_clipped"]
                assert event["comparison_displayed"] == show and 'episode rule may suggest' not in system
                record = json.loads(event["stdout"])
                receipt = delivery(case.game,actor._frame.c,record,show)
                assert digest(encode(receipt).encode()) == event["receipt_sha256"]
                if idx == 1 or show:
                    assert ("prefer_alternative" in str(messages)) == show
                if idx == 1:
                    start.update(view=view_hash, report=d.canonical(record), prompt=stamp,
                                 prior=d.canonical({"move":receipt["move"], "evidence":receipt["evidence"]}))
                    if profile and start != expected:
                        raise RuntimeError("P73 opening changed since preflight")
            if client is None:
                response = dict(text=encode(actor._frame.base), usage={})
            else:
                scope = ACTIVE_REQUEST.get()
                if not scope or not scope.journal.admission or scope.decision[0] != idx:
                    raise RuntimeError("Request without accounting scope")
                path = RUN / "memo" / job / f"{len(calls)+1:04d}.json"
                if path.is_file():
                    saved = d.read(path)
                    if (saved["stamp"], saved["turn"]) != (stamp, idx):
                        raise RuntimeError(f"Request mismatch {job} t{idx}")
                    response = saved["response"]
                else:
                    if (RUN / ".pause.request").exists():
                        raise RuntimeError("Operator pause")
                    response = client(model,system,messages,**kw)
                    d.frozen(path,dict(turn=idx,stamp=stamp,response=response))
            calls.append(dict(turn=idx,stamp=stamp,max_tokens=kw["max_tokens"],finish=response.get("finish_reason")))
            return response

        actor = ComparedSocialExecAgent(benchmark=case.game, initial_workspace=template, episode_key=job,
                                        seat_name=seat, call_model=chat, model=d.MODEL, reasoning_effort="low",
                                        docker_image=case.image, semaphore=sem, budget_policy=task.budget_policy,
                                        show_comparison=show)
        while not engine.is_terminal(state):
            idx, before = len(turns)+1, len(calls)
            view = engine.seat_view(state,seat)
            view_hash = d.canonical(view.extra_visible)
            with decision_scope(idx,view.round_no):
                result = actor.decide_turn(adapter=engine,state=state,seat_name=seat,turn_idx=idx,tag_prefix=job)
            assert result.audit["initial_workspace_sha256"] == template.sha256
            assert not result.audit["revision"]["reviewed"] and not result.audit["revision"]["guest_calls"]
            events = result.audit["bash_audit"]
            check, = [e for e in events if e.get("scheduled_check")]
            assert check["result_delivered"] and check["comparison_displayed"] == show
            assert 1 <= len(calls)-before == result.budget["model_calls"] <= 5
            assert len(events) <= result.budget["tool_calls"] <= 3
            report = json.loads(check["stdout"])
            data = report["evidence"]
            action = result.action.payload if result.action else None
            if client is None:
                assert len(calls) == 1 and action == data["prior"] and not result.used_fallback
                return start
            effects = world.advance(engine,state,seat,action) if action else {}
            manual = [e for e in events if not e.get("scheduled_check")]
            attempted = any(re.search(r"compare\s*\(|strategy\.|\bauto\.py|_runs/last\.out|prefer_alternative",
                                      e.get("command","")) for e in manual)
            recovered = any("prefer_alternative" in e.get("stdout","") and e.get("result_delivered") for e in manual)
            record = dict(turn=idx, view=view_hash, context=check["input_sha256"]["context.json"], report=report,
                          receipt=check["receipt_sha256"], action=action, effects=effects, shown=show,
                          calls=len(calls)-before, manual=len(manual), errors=sum(e["exit_code"]!=0 for e in events),
                          attempted=attempted, recovered=recovered, fallback=result.used_fallback,
                          repair=result.repair_attempted, budget=result.budget)
            d.save_snapshot(RUN / "turns" / job / f"{idx:03d}.json", dict(**record,bash=events))
            turns.append(record)
            if action is None:
                engine.record_parse_failure(state,seat,result.error_msg or result.error_category)
                break
        outcome = engine.score(state)
        return dict(key=job, game=case.game, arm=arm, pair=case.pair, workspace=template.sha256,
                    opening=task.opening_sha256, calls=calls, turns=turns, score=outcome["primary_score"],
                    end=outcome["termination_reason"], parse_failed=outcome["parse_failed"])
