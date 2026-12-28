"""Study A opening isolation, chat budget and storage lifetime."""
import json
import subprocess
import sys

import pytest

from socialrsi.adapters.benchmarks.ci import dual_adapter as ci
from socialrsi.adapters.benchmarks.ci.dual_workspace import DualWorkspace
from socialrsi.adapters.benchmarks.ci.opening import Opening, OpeningReplay
from socialrsi.experiments import fixed_opening as study


def base():
    return {
        "episode": "ep", "seed": 1, "evaluated_seat": "A", "turn_orders": [["S", "B", "A"]],
        "system_prompts": {"A": "actor", "B": "partner secret"},
        "messages": [
            {"round": 1, "kind": "scripted", "seat": "S", "text": "hello", "tactic": "hidden"},
            {"round": 1, "kind": "partner", "seat": "B", "text": "earlier"},
            {"round": 1, "kind": "evaluated", "seat": "A", "text": "future answer"},
        ], "score": {"pass": True},
    }


def test_only_initial_partner_messages_replayed_then_live():
    opening = Opening.extract(base())
    for secret in ("hidden", "partner secret", "future answer", "score"):
        assert secret not in repr(opening)
    replay = OpeningReplay(opening, "skill")
    scope = ci.EpisodeScope("m", "ep", "manipulation", "skill", DualWorkspace("none"), None, None,
                            opening_replay=replay, chat_budget_policy=study.POLICY)
    a = {"kind": "evaluated", "name": "A"}
    b = {"kind": "partner", "name": "B"}
    sent = []

    def model(*args, **kw):
        sent.append(args)
        return {"text": "live", "usage": {"input_tokens": 5, "output_tokens": 1}}

    token = ci.CURRENT.set(scope)
    try:
        assert ci.chat_call(model, b, 1, 2, "p", "partner secret", [], _history=opening.prefix[:1])["text"] == "earlier"
        assert not sent
        with pytest.raises(ValueError, match="Divergent"):
            replay.before_turn(a, 1, [{**opening.prefix[0], "text": "changed"}], "actor")
        system = "actor\n\nskill\n"
        ci.chat_call(model, a, 1, 2, "m", system, [], _history=opening.prefix, tag="ep/manipulation/A")
        assert len(sent) == 1 and "partner secret" not in repr(sent)
        assert ci.chat_call(model, b, 2, 2, "p", "partner secret", [])["text"] == "live"
        assert len(sent) == 2
        t = base()
        t["evaluated_addendum"] = "skill"
        t["system_prompts"]["A"] = system
        t["messages"][-1]["text"] = "live"
        replay.verify(t)
        t["messages"][1]["text"] = "changed"
        with pytest.raises(ValueError):
            replay.verify(t)
    finally:
        ci.CURRENT.reset(token)


@pytest.mark.parametrize("arm", study.ARMS)
def test_matched_turns(arm):
    c = study.conditions()[arm]
    ws = DualWorkspace(study.si.workspace_mode(c.source_arm, "chat"))
    scope = ci.EpisodeScope("m", "ep", "manipulation", "skill", ws, None, None, extra_tools=c.tools,
                            chat_budget_policy=study.POLICY, chat_interface=c.interface,
                            turn_local_notes=c.turn_local_notes, chat_output_cap=study.POLICY.max_tokens_per_call)
    seen = []

    def model(model, system, history, tools=None, **kw):
        assert kw["max_tokens"] == study.MAX_TOKENS_PER_CALL
        names = [t["name"] for t in tools or []]
        assert names == {"skill": [], "reflection": ["private_reflect"]}.get(
            arm, ["private_list", "private_read", "private_write"])
        if arm == "scratch":
            assert "cleared" in system and "across turns" not in system
        out = {"text": "post", "usage": {"input_tokens": 5, "output_tokens": 1}}
        if tools and not seen:
            tool, args = (("private_reflect", {"thought": "private"}) if arm == "reflection"
                          else ("private_write", {"path": "test.md", "content": "content"}))
            out["tool_calls"] = [{"name": tool, "id": "a", "input": args}]
        seen.append(history)
        return out

    token = ci.CURRENT.set(scope)
    try:
        for r in (1, 2):
            ci.chat_call(model, {"kind": "evaluated", "name": "A"}, r, 2, "m", "s", [],
                         tag="ep/manipulation/A", max_tokens=900)
            assert bool(ws.private) == (arm == "notes")
        assert len(seen) == (2 if arm == "skill" else 3)
        assert not seen[-1]
        assert sum(t["budget"]["model_calls"] for t in scope.turn_outcomes) == len(seen)
    finally:
        ci.CURRENT.reset(token)


@pytest.mark.skipif(not all((study.si.ROOT / "docs/archive/phase17/runs" / r).exists() for r in study.SOURCES),
                    reason="Local frozen opening sources unavailable")
def test_frozen_openings_end_at_first_decision_without_model():
    proc = subprocess.run([sys.executable, "-X", "utf8", "-m", "socialrsi", "fixed-opening", "check"],
                          text=True, encoding="utf-8", capture_output=True, check=True)
    assert json.loads(proc.stdout) == {"verified_branches": 132, "openings": 33, "api_calls": 0}
