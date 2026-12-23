"""Offline checks. The two Docker tests make no model requests."""
import json
from pathlib import Path

import pytest

from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p70 import design, play, run
from socialrsi.agents.socialexec import AdaptiveSocialExecAgent
from socialrsi.agents.socialexec.agent import _after_review, _can_review
from socialrsi.agents.socialexec.backend import ProtectedBackend
from socialrsi.agents.socialexec.revisions import Frame, Revisions, examples, legal, parse_source, probe
from socialrsi.runtime.accounting import decision_scope
from socialrsi.workspace.errors import SandboxInfrastructureError
from socialrsi.workspace.shell_backend import ShellBackend, ShellExecResult, ShellFiles


@pytest.fixture(scope="module")
def cases():
    return design.panel()


def test_scope(cases):
    assert len(cases) == 15 and len(design.references(cases)) == 30
    assert design.CAP == 3 and design.CONCURRENCY == 16
    assert len({design.key(c, a) for c in cases for a in design.ARMS}) == 30
    assert all(c.task.budget_policy.max_tokens_per_call == 32768 for c in cases)
    assert {c.game for c in cases} == {"ct", "rhs", "hanabi"}
    c = cases[0]
    kw = {"reasoning_effort": "low", "max_tokens": 32768}
    for s in (c.pair, c.task.item_id, "offline_truth", "deck_seed", "b_truth", "r18script", "x" * 100000):
        with pytest.raises(ValueError):
            play.request_stamp(c, design.MODEL, "rules", [{"role": "user", "content": s}], kw)
    p, reused = play.cache_path(Path("run"), c, "shadow", 5, 4, 7)
    assert reused and p == play.cache_path(Path("run"), c, "adaptive", 0, 4, 7)[0]
    assert not play.cache_path(Path("run"), c, "shadow", 5, 5, 8)[1]
    assert run.branch({"turns": [{"revision": {"shown": False}}]}) is None


def test_shape():
    assert legal("rhs", {}, {"action": 0})
    for bad in (True, 1.0, "1", -1, 2):
        assert not legal("rhs", {}, {"action": bad})
    ct = {"total_chip_pool": [2, 3], "can_accept": False}
    assert not legal("ct", ct, {"action": "accept"})
    assert legal("ct", ct, {"action": "propose", "offer": [0, 3]})
    assert not legal("ct", ct, {"action": "propose", "offer": [3, 3]})
    assert not legal("ct", ct, {"action": "propose", "offer": [False, 0]})
    h = {"action_type": "PLAY", "card_index": 1}
    assert legal("hanabi", {"legal_moves": [h]}, h)
    assert not legal("hanabi", {"legal_moves": [h]}, {**h, "card_index": True})
    assert not legal("hanabi", {"legal_moves": [h]}, {**h, "card_index": 3})


def test_transactions(cases):
    files = cases[0].template.checkout("ct")
    files["random.py"] = b"scratch"

    class Backend:
        def run(self, command, fs, inputs, library):
            result = ShellExecResult(command, "ok", "", 0, False, False, 0)
            out = ShellFiles(fs)
            if command.endswith("python auto.py"):
                assert "random.py" not in fs
                out["memory.json"] = b"ok"
                out["fake.py"] = b"x"
            else:
                out[command.splitlines()[-1]] = b"modified"
            return result, out

    backend = ProtectedBackend(Backend(), files)
    for name in ("strategy.py", "auto.py", "memory.json"):
        status, saved = backend.run(name, files, {}, {})
        assert status.snapshot_error and saved == files
    _, saved = backend.run("notes.md", files, {}, {})
    _, saved = backend.run("python auto.py", saved, {}, {})
    assert "fake.py" not in saved and saved["random.py"] == b"scratch"
    assert saved["notes.md"] == b"modified" and saved["memory.json"] == b"ok"
    _, after = backend.run("memory.json", saved, {}, {})
    assert after == saved and backend.blocked == 4


CODE = "def revise(c, moves, base, evidence):\n    return {'action': 1}"


class Guest:
    def __init__(self, value):
        self.value = value

    def run(self, command, files, inputs, library):
        assert set(files) == {"revision.py", "probe.py"} and not library
        assert set(inputs) == {"context.json"}
        data = json.loads(inputs["context.json"])
        assert all(len(frame) == 4 for frame in data)
        assert all(b'"' + k + b'"' not in inputs["context.json"] for k in (b"reply", b"actual"))
        result = ShellExecResult(command, json.dumps([self.value] * len(data)), "", 0, False, False, 0)
        if self.value == "unavailable":
            result.sandbox_error = True
        return result, files


def past(i, opp=1):
    return Frame({"round": i, "role": "seeker"}, [], {"action": 0}, {},
                 {"action": 0}, [{"opponent_choice": opp, "my_payoff": -1 if opp else 1}])


def test_review_gate(cases):
    from dataclasses import replace
    b = cases[0].task.budget_policy
    assert _can_review(b) and not _can_review(replace(b, max_total_tokens_per_turn=1000))
    assert _after_review(b, 1, 1).max_tool_calls_per_turn == 1
    assert _after_review(b, 1, 0).max_tool_calls_per_turn == 2
    assert _after_review(b, 0, 1).max_model_calls_per_turn == 5
    assert parse_source("KEEP") is None
    fence = chr(96) * 3
    assert parse_source(f"{fence}python\n{CODE}\n{fence}").decode().strip() == CODE
    with pytest.raises(ValueError):
        parse_source("hello")
    r = Revisions("rhs", Guest({"action": 1}), None)
    r.history = [past(1), past(2)]
    assert not r.due()
    r.history.append(past(3))
    assert r.due()
    a = {}
    r.review("KEEP", a)
    assert not r.due() and not r.source and a["status"] == "kept"
    r.history.extend(past(i) for i in range(4, 10))
    assert r.due() and [f["c"]["round"] for f in examples(r.history)] == [6, 7, 8, 9]
    r.review(CODE, a)
    assert r.source and a["historical_changes"] == 9 and a["fixed_reply_delta"] == 18
    assert r.suggest(past(10), {}) == {"action": 1}
    r.backend = Guest({"action": True})
    assert r.suggest(past(11), a) is None and a["status"] == "disabled" and not r.source
    r.history.extend(past(i) for i in range(10, 20))
    assert not r.due()


@pytest.mark.parametrize("value,status", [(None, "inert"), ({"action": 0}, "inert"),
                                          ({"action": 1}, "no_gain"), ({"action": 2}, "invalid")])
def test_rejected(value, status):
    r = Revisions("rhs", Guest(value), None)
    r.history = [past(i, 0) for i in range(1, 5)]
    audit = {}
    r.review(CODE, audit)
    assert audit["status"] == status and not r.source
    with pytest.raises(SandboxInfrastructureError):
        probe(Guest("unavailable"), None, "rhs", CODE.encode(), r.history)


def test_docker_replay(cases):
    backend = ShellBackend(image=cases[0].image)
    assert probe(backend, None, "rhs", CODE.encode(), [past(1)]) == [{"action": 1}]
    for bad in ("def revise(*a): return {'action': 9}", "def revise(*a): raise TypeError()",
                "def revise(*a): print('debug')", "def revise(*a): return {'action': True}"):
        with pytest.raises(ValueError):
            probe(backend, None, "rhs", bad.encode(), [past(1)])


def test_docker_delayed_activation(cases):
    """Scripted actor deliberately disagrees with initial advice. No model or network."""
    case = next(c for c in cases if c.game == "hanabi")
    task = case.task
    seat = task.evaluated_seat
    stamps = []
    for show in (True, False):
        log = []
        with world.opening(task.manifest_entry()) as (game, state):
            def chat(model, system, messages, **kw):
                assert kw["max_tokens"] == 32768
                log.append(play.request_stamp(case, model, system, messages, kw))
                if kw["tag"].endswith("_review"):
                    rows = json.loads(messages[0]["content"])["past_decisions"]
                    assert [r["c"]["round"] for r in rows] == [1, 2, 3]
                    text = ("def revise(c, moves, base, evidence):\n"
                            "    return next((a for a in c['legal_moves'] if a != base "
                            "and a['action_type'] != 'PLAY'), None)")
                elif turn == 1 and len(log) == 1:
                    return {"text": "", "tool_calls": [{"name": "bash", "id": "x",
                            "input": {"command": "python -c 'print(1, \"a\"*3100)'"}}], "usage": {}}
                else:
                    assert "edit files for this game" not in system and "signals.py:" in system
                    assert ("Episode rule alternative:" in str(messages)) == (turn >= 5 and show)
                    frame = actor._frame
                    text = json.dumps(next(a for a in frame.c["legal_moves"] if a != frame.base
                                           and a["action_type"] != "PLAY"))
                return {"text": text, "usage": {"input_tokens": 12, "output_tokens": 10}}

            actor = AdaptiveSocialExecAgent(benchmark=case.game, episode_key="test", seat_name=seat,
                                            call_model=chat, model=design.MODEL, docker_image=case.image,
                                            initial_workspace=case.template, budget_policy=task.budget_policy,
                                            show_revision=show)
            for turn in range(1, 6):
                assert not game.is_terminal(state)
                with decision_scope(turn, turn):
                    result = actor.decide_turn(adapter=game, state=state, seat_name=seat, turn_idx=turn,
                                               tag_prefix="test")
                assert result.action and not result.used_fallback
                if turn == 1:
                    rec = result.audit["bash_audit"][1]
                    assert rec["preview_limit"] == 4096 and not rec["preview_clipped"]
                if turn == 4:
                    assert result.audit["revision"]["status"] == "accepted"
                    assert result.budget["model_calls"] == 2 and result.budget["tool_calls"] == 2
                    assert result.budget["subcalls"] == 1 and result.budget["total_tokens"] == 44
                    assert result.call_records[0]["stage"] == "episode_review"
                if turn == 5:
                    assert result.audit["revision"]["shown"] == show
                    assert result.audit["revision"]["alternative"] == result.action.payload
                    assert result.budget["tool_calls"] == 2
                world.advance(game, state, seat, result.action.payload)
        stamps.append(log)
    assert stamps[0][:-1] == stamps[1][:-1] and stamps[0][-1] != stamps[1][-1]


def test_published_audits(cases):
    from collections import Counter
    from decimal import Decimal
    from reports.SocialExec_20261220.p66.core import table
    from reports.SocialExec_20261220.p70 import analyze
    from reports.SocialExec_20261220.p70.archive import records

    root = design.HERE
    if not (root / "usage.json").exists():
        pytest.skip("Live results have not been exported")
    usage = design.read(root / "usage.json")
    archive = records()
    assert len(archive) == 15 and sum(len(doc["turns"]) for doc in archive.values()) == 222
    assert all("bash" not in t and "raw_text" not in t for d in archive.values() for t in d["turns"])
    checks = table(root / "checks.csv")
    games = table(root / "games.csv")
    differences = table(root / "deviations.csv")
    prefix = table(root / "prefix.csv")
    assert Decimal(usage["booked"]) <= design.CAP and usage["requests"] == usage["successful"] == 389
    assert usage["unsettled"] == usage["unpriced"] == usage["failures"] == 0
    assert len(games) == len(checks) == 15 and usage["forks"] == 0
    assert sum(int(r["turns"]) for r in checks) == 222
    assert sum(int(r["active"]) for r in games) == 67 and sum(int(r["accepted"]) for r in games) == 3
    assert all(int(r["shown"]) == 0 and int(r["steps"]) == int(r["delivered"]) for r in games)
    assert Counter((t["key"], t["turn"]) for t in prefix) == Counter(
        (t["key"], t["turn"]) for t in differences if t["arm"] == "adaptive")
    assert len(prefix) == 27
    for c in cases:
        pair, = [r for r in table(root / "pairs.csv") if r["pair"] == c.pair]
        steps = [r for r in prefix if r["key"] == design.key(c, "adaptive")]
        assert sum(float(t["delta"]) for t in steps) == float(pair["vs_direct"])
    if (design.RUN / "finished").exists():
        recomputed = analyze.compare(cases)
        assert recomputed[0] == usage and len(recomputed[3]) == 222
