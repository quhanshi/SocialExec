"""Run one P70 seat. No score or reference action is available to either model prompt."""
from __future__ import annotations

from contextlib import nullcontext
import json

from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p69.play import advice
from socialrsi.agents.socialexec import AdaptiveSocialExecAgent
from socialrsi.runtime.accounting import ACTIVE_REQUEST, decision_scope

from .design import MAX_TOKENS, MODEL, RUN, canonical, frozen, key, read, save_snapshot, suite


def request_stamp(case, model, system, messages, kwargs):
    assert model == MODEL and kwargs.get("reasoning_effort") == "low"
    assert kwargs.get("max_tokens") == MAX_TOKENS and not kwargs.keys() - {
        "tools", "reasoning_effort", "max_tokens", "_role", "tag"}
    assert "edit files for this game" not in system
    tools = kwargs.get("tools")
    assert not tools or [tool["name"] for tool in tools] == ["bash"]
    spec = [model, "low", MAX_TOKENS, system, messages, tools]
    body = json.dumps(spec, ensure_ascii=False, allow_nan=False).lower()
    forbidden = ("env_seed", "deck_seed", "q_truth", "b_truth", "offline_truth", "pair_key",
                 "other_roles", "r18script", "r18_script", case.task.item_id.lower(), case.pair.lower())
    if any(word in body for word in forbidden) or len(body.encode()) > 98304:
        raise ValueError("Input outside P70 scope")
    return canonical(spec)


def cache_path(folder, case, arm, fork, turn, ordinal):
    # Share only strictly identical inputs before the first visible change.
    shared = arm == "shadow" and turn < fork
    origin = "adaptive" if shared else arm
    return folder / "memo" / key(case, origin) / f"{ordinal:04d}.json", shared


def play(case, arm, *, semaphore=None, profile=None, preview=None, folder=RUN, fork=0):
    task, seat, job = case.task, case.task.evaluated_seat, key(case, arm)
    live = profile is not None
    assert live == (preview is not None)
    assert not live or (arm == "shadow") == (fork > 0)
    calls, turns = [], []
    opening = None
    with world.opening(task.manifest_entry()) as (game, state), (
            suite.ToolChat(profile) if live else nullcontext(None)) as client:

        def chat(model, system, messages, **kwargs):
            nonlocal opening
            stamp = request_stamp(case, model, system, messages, kwargs)
            if not calls:
                event = ws.audit[0]
                assert event.get("scheduled_check") and not event.get("preview_clipped")
                first = advice(event)
                assert first and any("evidence" in str(m.get("content") or m.get("results")) for m in messages)
                opening = dict(prompt=stamp, advice=canonical(first), view=view_hash,
                               report=canonical(json.loads(event["stdout"])))
                if live and preview != opening:
                    raise RuntimeError("Opening changed since preflight")
            cached = shared = False
            if not live:
                response = {"text": json.dumps(advice(ws.audit[0])), "usage": {}}
            else:
                scope = ACTIVE_REQUEST.get()
                if not scope or not scope.journal.admission or scope.decision[0] != turn:
                    raise RuntimeError("Live decision without a meter")
                path, shared = cache_path(folder, case, arm, fork, turn, len(calls) + 1)
                if path.is_file():
                    saved = read(path)
                    if (saved["stamp"], saved["turn"]) != (stamp, turn):
                        raise RuntimeError(f"Cached prefix mismatch at {job} t{turn} call {len(calls)+1}")
                    response = saved["response"]
                    cached = True
                elif shared:
                    raise RuntimeError("A shared prefix must never issue a fresh request")
                else:
                    if (folder / ".pause.request").exists():
                        raise RuntimeError("Operator pause")
                    if arm == "shadow" and turn == fork and len(calls) == start_calls:
                        assert actor._audit.get("alternative") and not actor._audit["shown"]
                    response = client(model, system, messages, **kwargs)
                    frozen(path, dict(stamp=stamp, turn=turn, response=response))
            calls.append(dict(turn=turn, stamp=stamp, max_tokens=kwargs["max_tokens"],
                              shared=shared, cached=cached, finish=response.get("finish_reason")))
            return response

        actor = AdaptiveSocialExecAgent(benchmark=case.game, episode_key=job, seat_name=seat,
                                        call_model=chat, model=MODEL, reasoning_effort="low",
                                        docker_image=case.image, budget_policy=task.budget_policy,
                                        semaphore=semaphore, initial_workspace=case.template,
                                        show_revision=arm == "adaptive")
        ws = actor.workspace
        while not game.is_terminal(state):
            assert game.current_actor(state) == seat
            turn = len(turns) + 1
            view = game.seat_view(state, seat)
            view_hash = canonical(view.extra_visible)
            start_calls = len(calls)
            with decision_scope(turn, view.round_no):
                result = actor.decide_turn(adapter=game, state=state, seat_name=seat, turn_idx=turn, tag_prefix=job)
            assert result.audit["initial_workspace_sha256"] == case.template.sha256
            events, revision = result.audit["bash_audit"], result.audit["revision"]
            auto = [e for e in events if e.get("scheduled_check")]
            manual = [e for e in events if not e.get("scheduled_check")]
            assert len(auto) <= 1
            check = auto[0] if auto else None
            suggestion = advice(check)
            action = result.action.payload if result.action else None
            if not live:
                assert len(calls) == 1 and suggestion == action and not result.used_fallback
                assert not result.repair_attempted and opening
                return opening
            budget = result.budget
            assert 1 <= len(calls) - start_calls == budget["model_calls"] <= 5
            assert len(events) + revision["guest_calls"] <= budget["tool_calls"] <= 3
            assert budget["tool_calls"] + int(revision["reviewed"]) <= 3
            assert not revision["shown"] or arm == "adaptive"
            effects = world.advance(game, state, seat, action) if action is not None else {}
            record = dict(turn=turn, view=view_hash, round=view.round_no, auto=bool(check),
                          clipped=bool(check and check.get("preview_clipped")), advice=suggestion,
                          action=action, effects=effects, revision=revision,
                          agree=(suggestion == action) if suggestion and action else None,
                          manual=len(manual), errors=sum(e["exit_code"] != 0 for e in events),
                          fallback=result.used_fallback, repair=result.repair_attempted,
                          calls=len(calls) - start_calls, budget=budget, bash=events)
            turns.append(record)
            save_snapshot(folder / "turns" / job / f"{turn:03d}.json", record)
            if action is None:
                game.record_parse_failure(state, seat, result.error_msg or result.error_category)
                break
        assert live and turns
        raw = game.score(state)
        return dict(key=job, arm=arm, pair=case.pair, game=case.game, opening=task.opening_sha256,
                    workspace=case.template.sha256, fork=fork, blocked=ws.backend.blocked,
                    score=raw["primary_score"], end=raw["termination_reason"],
                    parse_failed=raw["parse_failed"], calls=calls, turns=turns)
