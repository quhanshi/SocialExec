"""Visible checks, typed guidance and isolation. Never connects to a model provider."""
import json

import pytest

from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p70 import design, play
from reports.SocialExec_20261220.p71 import transfer
from socialrsi.agents.socialexec.revisions import Frame, Revisions
from socialrsi.agents.socialexec_checks import CheckedSocialExecAgent
from socialrsi.agents.socialexec_checks.agent import CheckedRevisions
from socialrsi.agents.socialexec_checks.constraints import failure, play_status
from socialrsi.agents.socialexec_checks.views import error_hint, view_hint
from socialrsi.runtime.accounting import decision_scope
from socialrsi.workspace.shell_backend import ShellBackend, ShellExecResult

PLAY = {"action_type": "PLAY", "card_index": 0}
DISCARD = {"action_type": "DISCARD", "card_index": 0}
RULE = "def revise(c, moves, base, evidence):\n    return c['legal_moves'][0]"


@pytest.fixture(scope="module")
def cases():
    return design.panel()


def test_disjoint_development(cases):
    decks = transfer.dev()
    assert len(decks) == 8
    assert not {c.task.item_id for c in cases} & {t["item_id"] for t, _ in decks}


def test_count_certificate_matches_exhaustive_tiny_hands():
    from collections import Counter
    from itertools import product
    from random import Random
    from socialrsi.agents.socialexec_checks.constraints import fits, joint_status

    random = Random(0)
    for _ in range(250):
        types = range(4)
        counts = Counter({i: random.randrange(3) for i in types})
        allowed = [{i for i in types if random.randrange(2)} for _ in range(random.randint(1, 5))]
        assert fits(allowed, counts) == any(Counter(hand) <= counts for hand in product(*allowed))
    # R0 is guaranteed in the other slot. The first slot must be W0, playable at zero.
    slot = dict(plausible_ranks=[0], plausible_colors=["R", "W"])
    c = dict(fireworks={"R": 1, "W": 0}, rank_copies=[2, 1], partner_hand=[], discard_pile=[],
             own_card_knowledge=[slot, dict(slot, plausible_colors=["R"])], deck_size=3)
    assert play_status(c, PLAY) == "uncertain" and joint_status(c, PLAY) == "certain"
    assert failure(c, PLAY, "certain") and not failure(c, PLAY, "joint")
    r = CheckedRevisions("hanabi", Fake(), None, mode="joint")
    r.history = [Frame({**c, "round": 1, "legal_moves": [PLAY, DISCARD]}, [], DISCARD, {}, PLAY)]
    event = {}
    r.review(RULE, event)
    assert event["status"] == "accepted" and event["eligible_changes"] == 1
    assert r.suggest(r.history[0], {}) == PLAY
    c["own_card_knowledge"][1]["plausible_colors"] = ["W"]
    c["discard_pile"].append(dict(color="W", rank=0))
    c["deck_size"] -= 1
    assert joint_status(c, PLAY) == "impossible"
    assert failure(c, PLAY, "joint")
    c["deck_size"] += 1
    assert joint_status(c, PLAY) == "unknown"


def frame(turn=1, rank=1, fw=(0, 0)):
    info = {"plausible_ranks": [rank], "plausible_colors": ["R", "W"], "color": None, "rank": rank}
    c = dict(round=turn, fireworks=dict(zip("RW", fw)), own_card_knowledge=[info],
             legal_moves=[PLAY, DISCARD], rank_copies=[3, 2, 2, 2, 1])
    return Frame(c, [], DISCARD, {"safe": 0}, PLAY)


@pytest.mark.parametrize("rank,fw,expected", [
    (0, (0, 0), "certain"), (1, (1, 0), "uncertain"), (1, (0, 0), "impossible"),
    (4, (4, 4), "certain"), (4, (5, 5), "impossible"), (2, (1, 4), "impossible"),
])
def test_constraints(rank, fw, expected):
    c = frame(rank=rank, fw=fw).c
    assert play_status(c, PLAY) == expected and play_status(c, DISCARD) == "other"
    assert bool(failure(c, PLAY)) == (expected == "impossible")
    assert bool(failure(c, PLAY, "certain")) == (expected != "certain")
    assert not failure(c, PLAY, "raw")
    assert not failure(c, DISCARD, "certain")
    assert play_status({}, PLAY) == "unknown"
    assert play_status(c, {**PLAY, "card_index": False}) == "unknown"


class Fake:
    def __init__(self):
        self.calls = 0

    def run(self, command, files, inputs, library):
        self.calls += 1
        rows = json.loads(inputs["context.json"])
        assert all(len(x) == 4 for x in rows)
        return ShellExecResult(command, json.dumps([PLAY]*len(rows)), "", 0, False, False, 0), files


def test_block_during_replay_and_later():
    backend = Fake()
    r = CheckedRevisions("hanabi", backend, None)
    r.history = [frame()]
    a = {}
    r.review(RULE, a)
    assert a["status"] == "rejected_on_replay" and not r.source and backend.calls == 1
    r = CheckedRevisions("hanabi", backend, None)
    r.history = [frame(fw=(1, 0))]
    a = {}
    r.review(RULE, a)
    assert a["status"] == "accepted" and r.source
    assert r.suggest(frame(2, fw=(1, 1)), {}) == PLAY
    b = {}
    assert r.suggest(frame(3), b) is None
    assert not r.source and b["status"] == "disabled" and "alternative" not in b and backend.calls == 4
    r = CheckedRevisions("hanabi", backend, None, "certain")
    r.history = [frame(fw=(1, 0))]
    a = {}
    r.review(RULE, a)
    assert a["status"] == "accepted" and a["eligible_changes"] == 0 and r.source
    b = {}
    assert r.suggest(frame(2, fw=(1, 0)), b) is None and r.source
    assert b["status"] == "suppressed" and "alternative" not in b
    assert r.suggest(frame(3, fw=(1, 1)), {}) == PLAY
    a = {}
    r.review("None", a)
    assert a["status"] == "kept" and a["abstention"] == "None" and backend.calls == 7


def test_typed_access():
    hidden = "value_should_not_appear"
    c = {**frame().c, "partner_hand": [{"color": hidden, "rank": 2}]}
    moves = [{"move": PLAY, "player": hidden, "id": 1, "misfire": False}]
    hint = view_hint(c, moves, ["remaining_counts"])
    assert hidden not in hint and "w.c['legal_moves']" in hint and "w.moves[i]['move']" in hint
    assert "rank:int" in hint and "signals.remaining_counts" in hint
    assert "zero-based" in hint and len(hint) <= 1100
    assert "integer color index" in view_hint({"board": [[0, 1]], "color_names": ["r", "g"]}, [])
    assert "integer color index" not in view_hint({"board": [["r"]], "color_names": ["r"]}, [])
    log = [dict(round=1, my_choice=0, opponent_choice=1, my_payoff=-1)]
    hint = view_hint({"round_history": log}, log)
    assert "my_choice:int" in hint and "opponent_choice:int" in hint
    assert "signals.remaining_counts" in error_hint(
        "AttributeError: module 'w' has no attribute 'remaining_counts'", c, moves, ["remaining_counts"])
    assert not error_hint("Unknown failure", c, moves, [])


def test_reserve_second_binary_review_for_actual_disagreements():
    r = CheckedRevisions("rhs", None, None)
    r.history = [Frame({"round": i}, [], {"action": 0}, {}, {"action": 0}, [{"my_payoff": -1}])
                 for i in range(1, 6)]
    assert not r.due()
    r.history.append(Frame({"round": 6}, [], {"action": 1}, {}, {"action": 1}, [{"my_payoff": 1}]))
    assert r.due()
    r.review("KEEP", {})
    r.history.extend(Frame({"round": i}, [], {"action": 0}, {}, {"action": 0}, [{"my_payoff": -1}])
                     for i in range(7, 13))
    assert not r.due()
    r.history[-1].actual = {"action": 1}
    r.history[-2].actual = {"action": 1}
    assert r.due()


def test_docker_actual_rule(cases):
    rule = (transfer.HERE / "rules/hanabi_d30_t10.txt").read_text(encoding="utf-8")
    backend = ShellBackend(image=cases[0].image)
    for cls, status in ((Revisions, "accepted"), (CheckedRevisions, "rejected_on_replay")):
        r = cls("hanabi", backend, None)
        r.history = [frame(i) for i in range(1, 4)]
        report = {}
        r.review(rule, report)
        assert report["status"] == status and report["historical_changes"] == 3


def test_docker_agent_error_recovery(cases):
    case = next(c for c in cases if c.game == "ct")
    seat = case.task.evaluated_seat
    log = []
    with world.opening(case.task.manifest_entry()) as (game, state):
        def chat(model, system, messages, **kwargs):
            log.append(play.request_stamp(case, model, system, messages, kwargs))
            assert "signals.build_path_records" in system
            assert "already an integer color index" in str(messages)
            if len(log) == 1:
                return {"text": "", "tool_calls": [{"name": "bash", "id": "t1",
                        "input": {"command": "python -c 'import w; print(w.c[1234])'"}}], "usage": {}}
            assert "Field help:" in str(messages)
            return {"text": json.dumps(agent._frame.base), "usage": {}}

        agent = CheckedSocialExecAgent(benchmark=case.game, episode_key="offline", seat_name=seat,
                                       call_model=chat, model=design.MODEL, docker_image=case.image,
                                       initial_workspace=case.template, budget_policy=case.task.budget_policy)
        with decision_scope(1, 1):
            result = agent.decide_turn(adapter=game, state=state, seat_name=seat, turn_idx=1, tag_prefix="test")
        assert not result.used_fallback and not result.repair_attempted and len(log) == 2
        assert result.budget["tool_calls"] == 2 and result.audit["bash_audit"][-1]["field_help"]
        assert result.action.payload == agent._frame.base


def test_exported_diagnostics():
    from reports.SocialExec_20261220.p66.core import table
    from socialrsi.workspace.paths import digest

    root = transfer.HERE
    rows = table(root / "transfer.csv")
    assert len(rows) == len({(r["rule"], r["item"], r["mode"]) for r in rows}) == 72
    assert all(digest((root / "rules" / (r["rule"] + ".txt")).read_bytes()) == r["sha256"] for r in rows)
    raw = [r for r in rows if r["mode"] == "raw" and r["rule"] == "hanabi_d30_t10"]
    checked = [r for r in rows if r["mode"] == "certain"]
    assert sum(int(r["impossible"]) for r in raw) == sum(int(r["new_misfires"]) for r in raw) == 7
    assert all(r["new_misfires"] == "0" for r in checked)
    assert sum(float(r["delta"]) for r in checked) == 2
    joint = table(root / "joint.csv")
    assert len(joint) == 24 and sum(float(x["delta"]) for x in joint) == 2
    assert sum(int(x["new_certain"]) for x in joint) == 3
    assert sum(int(x["new_impossible"]) for x in joint) == 3
    assert sum(int(x["played"]) for x in joint) == 4
    assert len(table(root / "risk.csv")) == 125
    tests = table(root / "fields.csv")
    assert len(tests) == 10 and all(t["reproduced"] == t["clean_exit"] == t["field_help"] == "True"
                                    for t in tests)
    reviewed = table(root / "recheck.csv")
    assert sum(int(r["applied"] or 0) for r in reviewed) == 67
    assert sum(r["checked_status"] == "rejected_on_replay" for r in reviewed) == 1


def test_docker_checked_cache_and_prior_budget(cases, tmp_path, monkeypatch):
    """Exercise the real checked match driver with an in-process fake provider and a temporary journal."""
    from contextlib import nullcontext
    from decimal import Decimal
    from reports.SocialExec_20261220.p67.meter import Meter
    from reports.SocialExec_20261220.p71 import online
    from socialrsi.runtime.accounting import guard_paid_request, record_request

    case = cases[0]
    expected = design.read(transfer.HERE / "preflight_joint.json")["starts"][online.key(case)]
    assert case.game == "ct"
    seen = []

    def fake(model, system, messages, **kw):
        guard_paid_request()
        seen.append(kw["max_tokens"])
        record_request(model=model, role="evaluated", status=200, usage={"cost": 0.004})
        return {"text": json.dumps({"action": "withdraw"}), "usage": {}, "cost_usd": 0.004}

    monkeypatch.setattr(online, "ROOT", tmp_path)
    monkeypatch.setattr(online.design.suite, "ToolChat", lambda profile: nullcontext(fake))
    prior = Decimal(design.read(design.HERE / "usage.json")["booked"])
    if (design.RUN / "requests.jsonl").exists():
        assert online.prior_cost() == prior
    for repeat in (False, True):
        meter = Meter(tmp_path)
        meter.spent += prior
        with meter.scope(record_key=online.key(case), attempt=1, evaluated_model=design.MODEL):
            row = online.match(case, None, profile=object(), expected=expected)
        assert not row["parse_failed"] and len(row["turns"]) == 1
        assert row["calls"][0]["cached"] == repeat
        assert seen == [32768] and meter.free() == Decimal(3) - prior - Decimal("0.004")
