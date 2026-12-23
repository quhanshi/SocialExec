"""Standard SocialExec seat in the original game, with episode-scoped policy access."""
from __future__ import annotations

import json
from contextlib import nullcontext

from socialrsi.agents.social_tom import build_social_tom_agent
from socialrsi.runtime.accounting import ACTIVE_REQUEST, decision_scope
from socialrsi.workspace.unified import RUN_CHECK

from reports.SocialExec_20261220.p67 import world
from .design import MAX_TOKENS, MODEL, RUN, canonical, frozen, read, save_snapshot, suite
from .workspace import MUTABLE, install, policy_hash, prepare_request


def advice(event):
    if not event or event["exit_code"] != 0 or event["warning"] or event["truncated"]:
        return None
    try:
        payload = json.loads(event["stdout"])
        return payload["move"] if isinstance(payload["move"], dict) else None
    except (TypeError, KeyError, ValueError):
        return None


def play(case, arm, *, profile=None, preview=None, folder=RUN):
    t = case.task
    key, seat = case.key(arm), t.evaluated_seat
    live = profile is not None
    memo = folder / "memo" / key
    calls, turns = [], []
    assert live == (preview is not None)
    opening = None
    with world.opening(t.manifest_entry()) as (game, state), (
            suite.ToolChat(profile) if live else nullcontext(None)) as client:

        def chat(model, system, messages, **kwargs):
            nonlocal opening
            system, stamp = prepare_request(case, arm, model, system, messages, kwargs)
            if not calls:
                event = ws.audit[0]
                assert event.get("scheduled_check") and not event.get("preview_clipped")
                first = advice(event)
                assert first and any("evidence" in str(m.get("content") or m.get("results")) for m in messages)
                opening = dict(prompt=stamp, advice=canonical(first), view=view_hash,
                               report=canonical(json.loads(event["stdout"])))
                if live and preview != opening:
                    raise RuntimeError("Actual opening differs from the frozen offline preview")
            cached = False
            if not live:
                response = {"text": json.dumps(advice(ws.audit[0])), "usage": {}}
            else:
                scope = ACTIVE_REQUEST.get()
                if not scope or not scope.journal.admission or scope.decision[0] != turn:
                    raise RuntimeError("A metered game decision is required")
                receipt = memo / f"{len(calls)+1:04d}.json"
                if receipt.is_file():
                    saved = read(receipt)
                    if (saved["stamp"], saved["turn"]) != (stamp, turn):
                        raise RuntimeError("Interrupted game did not reproduce the original request")
                    response = saved["response"]
                    cached = True
                else:
                    response = client(model, system, messages, **kwargs)
                    frozen(receipt, dict(stamp=stamp, turn=turn, response=response))
            calls.append(dict(turn=turn, stamp=stamp, max_tokens=kwargs["max_tokens"],
                              cached=cached, finish=response.get("finish_reason")))
            return response

        actor = build_social_tom_agent(method_id="SocialExec", benchmark=case.game,
                                       episode_key=key, seat_name=seat, call_model=chat,
                                       model=MODEL, reasoning_effort="low", docker_image=case.image,
                                       budget_policy=t.budget_policy, initial_workspace=case.template)
        ws = install(actor, case, arm)
        initial = policy_hash(ws.files)
        while not game.is_terminal(state):
            assert game.current_actor(state) == seat
            turn = len(turns) + 1
            view = game.seat_view(state, seat)
            view_hash = canonical(view.extra_visible)
            start_calls = len(calls)
            before = policy_hash(ws.files)
            with decision_scope(turn, view.round_no):
                result = actor.decide_turn(adapter=game, state=state, seat_name=seat, turn_idx=turn,
                                           tag_prefix=key)
            assert result.audit["initial_workspace_sha256"] == case.template.sha256
            events = result.audit["bash_audit"]
            scheduled = [e for e in events if e.get("scheduled_check")]
            manual = [e for e in events if not e.get("scheduled_check")]
            assert len(scheduled) <= 1
            check = scheduled[0] if scheduled else None
            suggestion = advice(check)
            action = result.action.payload if result.action else None
            after = policy_hash(ws.files)
            edited = [i for i, event in enumerate(manual)
                      if set(event["changed"]).intersection(MUTABLE)]
            retested = bool(edited and any(e["command"].strip() in (RUN_CHECK, "python3 auto.py")
                                            and advice(e) for e in manual[edited[-1]+1:]))
            if arm == "read":
                assert not edited and initial == before == after
            if not live:
                assert len(calls) == 1 and suggestion == action and not result.used_fallback
                assert not result.repair_attempted and before == after and opening
                return opening
            assert 1 <= len(calls) - start_calls <= 5 and len(events) <= 3
            if after != before:
                frozen(folder / "versions" / key / (after + ".json"),
                       {p: ws.files[p].decode("utf-8") for p in MUTABLE})
            effects = world.advance(game, state, seat, action) if action is not None else {}
            record = dict(turn=turn, view=view_hash, round=view.round_no, before=before, after=after,
                          auto=bool(check), clipped=bool(check and check.get("preview_clipped")),
                          advice=suggestion, action=action, effects=effects,
                          agree=(suggestion == action) if suggestion and action else None,
                          edited=bool(edited), retested=retested, modified_advisor=before != initial,
                          manual=len(manual), errors=sum(e["exit_code"] != 0 for e in events),
                          fallback=result.used_fallback, repair=result.repair_attempted,
                          calls=len(calls)-start_calls, budget=result.budget, bash=events)
            turns.append(record)
            save_snapshot(folder / "turns" / key / f"{turn:03d}.json", record)
            if action is None:
                game.record_parse_failure(state, seat, result.error_msg or result.error_category)
                break
        assert live and turns
        raw = game.score(state)
        return dict(key=key, arm=arm, pair=case.pair, game=case.game, opening=t.opening_sha256,
                    workspace=case.template.sha256, initial=initial, final=policy_hash(ws.files),
                    blocked=ws.backend.blocked, score=raw["primary_score"], end=raw["termination_reason"],
                    parse_failed=raw["parse_failed"], calls=calls, turns=turns)
