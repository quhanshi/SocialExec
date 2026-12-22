"""Opt-in online feedback. All examples use the in-memory backend or a seat-local ledger."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from socialrsi.workspace import adaptation, branches, unified
from socialrsi.workspace.paths import digest
from tests.social_tom.test_action_branches import Guest
from tests.social_tom.test_parallel_rules import player


def history(agent):
    return json.loads(agent.workspace._inputs["trials.json"])["moves"]


def test_real_comparison_ledger_binary_loss_and_optional_review():
    turn, agent, _ = player(["install", None, None, None], backend=Guest(), method="SocialExecV4.5")
    ws = agent.workspace
    turn(1)
    assert adaptation.summarize(ws, history(agent)) == {}
    assert adaptation.render({}) == ""
    turn(2)
    first = adaptation.summarize(ws, history(agent))
    assert not first["review_due"] and first["comparison"]["brier"] == pytest.approx(.64)
    turn(3)
    ws.audit = json.loads(json.dumps(ws.audit))
    snapshot = deepcopy((ws.audit, ws.files))
    stats = adaptation.summarize(ws, history(agent))
    assert (ws.audit, ws.files) == snapshot
    assert stats["review_due"] and stats["comparison"]["reasons"] == ["high_confidence_misses"]
    assert stats["comparison"]["resolved"] == stats["comparison"]["unchanged_run"] == 2
    assert stats["comparison"]["version"] == digest(b"install")
    message = adaptation.render(stats)
    assert "identical predictions x2" in message and "high-confidence misses" in message
    assert "keep, rerun, revise or disable" in message and "hidden" not in message
    assert len(message) < 400


def test_discrete_rule_is_not_interpreted_as_a_probability():
    turn, agent, _ = player(["one", None, None, None, None])
    for t in range(1, 5):
        turn(t)
        stats = adaptation.summarize(agent.workspace, history(agent))
        assert bool(stats.get("review_due")) == (t == 4)
    s = stats["rule"]
    assert s["correct"] == 0 and s["resolved"] == 3 and "brier" not in s
    assert "consecutive misses" in adaptation.render(stats)
    assert "Brier" not in adaptation.render(stats)
    agent.workspace.files[unified.AUTO] = b"unverified revision"
    assert not adaptation.summarize(agent.workspace, history(agent))


def ledger(game, actions, observed, responses):
    """Reconstruct delivered registrations at distinct prior seat decisions."""
    files = {branches.SCRIPT: b"model script"}
    version = digest(files[branches.SCRIPT])
    ws = SimpleNamespace(episode="local", seat="P0", round=len(actions)+1, files=files,
                         forecast_benchmark=game, audit=[], _views=[])
    moves = []
    for t, (action, reply, probs) in enumerate(zip(actions, observed, responses, strict=True), 1):
        cursor = len(moves)
        ws._views.append(({"round": t}, cursor))
        row = dict(action=action, terminal=False, responses=[[k, p, 1] for k, p in probs.items()])
        table = dict(benchmark=game, cursor=cursor, version=version, rows=[row], varies_by_action=None)
        e = dict(round=t, episode=ws.episode, seat=ws.seat, call=1, changed={}, deleted=[],
                 comparison=table, result_delivered=True)
        assert branches.commit([e], files, {"payload": action})["selected"] == 0
        ws.audit.append(e)
        if game == "rhs":
            moves.append(dict(my_choice=action["action"], opponent_choice=reply))
        elif game == "ct":
            moves.extend((dict(player="P0", action="propose", offer_for_actor=action["offer"]),
                          dict(player="P1", action=reply)))
        else:
            moves.extend((dict(player="P0", move=deepcopy(action)),
                          dict(player="P1", move=dict(action_type=reply))))
    ws.move_count = len(moves)
    ws._views.append(({"round": ws.round}, ws.move_count))
    return ws, moves


def rhs(labels, probs):
    return ledger("rhs", [dict(action=i % 2) for i in range(len(labels))], labels,
                  [{0: 1-p, 1: p} for p in probs])


def test_simultaneous_actions_share_distribution_without_penalizing_constant_or_tied_predictions():
    ws, moves = rhs([1, 1, 1, 1, 0], [.8] * 5)
    stats = adaptation.summarize(ws, moves)
    s = stats["comparison"]
    assert s["action"] is None and s["unchanged_run"] == 5 and s["resolved"] == 5
    assert s["brier"] == pytest.approx((.04*4+.64)/5)
    assert s["recent_brier"] == pytest.approx((.04*2+.64)/3) and s["recent_n"] == 3
    assert s["last_brier"] == pytest.approx(.64) and not stats["review_due"]
    assert "last 3" in adaptation.render(stats)
    ws, moves = rhs([1, 0, 0], [.5, .5, .5])
    stats = adaptation.summarize(ws, moves)
    assert stats["comparison"]["consecutive_misses"] == 0 and not stats["review_due"]


def test_recent_signal_and_version_changes():
    ws, moves = rhs([0, 0, 0], [.7, .65, .6])
    s = adaptation.summarize(ws, moves)["comparison"]
    assert s["reasons"] == ["consecutive_misses"] and s["unchanged_run"] == 1
    # The same version on either side of a gap can contribute to the mean, not a streak.
    ws.audit[1]["comparison"]["version"] = digest(b"intervening code")
    s = adaptation.summarize(ws, moves)["comparison"]
    assert s["resolved"] == 2 and s["consecutive_misses"] == 1 and not s["review_due"]
    ws.files[branches.SCRIPT] = b"changed after registration"
    assert adaptation.summarize(ws, moves) == {}


def test_recovery_does_not_prompt_again_for_previous_high_confidence_misses():
    ws, moves = rhs([1, 1, 0], [.15] * 3)
    stats = adaptation.summarize(ws, moves)
    s = stats["comparison"]
    assert s["recent_confident_misses"] == 2 and s["unchanged_run"] == 3
    assert not s["review_due"] and not stats["review_due"]
    assert "revise" not in adaptation.render(stats)


@pytest.mark.parametrize("bad", ["undelivered", "uncommitted", "cursor", "future", "wrong seat",
                                "wrong episode", "wrong action", "paused", "benchmark", "no reply"])
def test_never_substitute_old_or_unrevealed_evidence(bad):
    ws, moves = rhs([0, 0], [.9, .9])
    last = ws.audit[-1]
    if bad == "undelivered":
        last["result_delivered"] = False
    elif bad == "uncommitted":
        del last["comparison_committed"]
    elif bad == "cursor":
        last["comparison"]["cursor"] -= 1
    elif bad == "future":
        last["round"] = ws.round
    elif bad == "wrong seat":
        last["seat"] = "P1"
    elif bad == "wrong episode":
        last["episode"] = "foreign"
    elif bad == "wrong action":
        moves[-1]["my_choice"] ^= 1
    elif bad == "paused":
        last["comparison_paused"] = True
    elif bad == "benchmark":
        last["comparison"]["benchmark"] = "ct"
    elif bad == "no reply":
        moves.pop()
    assert adaptation.summarize(ws, moves) == {}


def test_hanabi_uses_exact_action_unconditional_on_other_slots_and_correct_multiclass_loss():
    a, b = (dict(action_type="DISCARD", card_index=i) for i in (0, 1))
    ws, moves = ledger("hanabi", [a, b, a], ["PLAY", "DISCARD", "REVEAL_COLOR"],
                       [{"PLAY": .8, "DISCARD": .2}] * 3)
    stats = adaptation.summarize(ws, moves)
    s = stats["comparison"]
    # For an omitted observed reply the probability is zero, including its unit loss term.
    assert s["last_brier"] == pytest.approx(1 + .64 + .04)
    assert s["brier"] == pytest.approx((.08 + 1.68) / 2)
    assert s["resolved"] == 2 and s["unchanged_run"] == 1 and not stats["review_due"]
    assert "same submitted action only" in adaptation.render(stats)
    moves[-2]["move"] = b
    assert not adaptation.summarize(ws, moves)


def test_ct_continuation_is_censored_and_later_reply_cannot_fill_an_observation_gap():
    a = dict(action="propose", offer=[1, 2, 0, 1, 0])
    ws, moves = ledger("ct", [a] * 3, ["propose"] * 3, [{"accept": .9, "propose": .1}] * 3)
    stats = adaptation.summarize(ws, moves)
    assert not stats["review_due"] and stats["comparison"]["censored"]
    assert stats["comparison"]["consecutive_misses"] == 3
    assert "no acceptance rate" in adaptation.render(stats)
    # Even if an offline caller passes a longer trace, the workspace boundary wins.
    ws._views[-1] = ({"round": ws.round}, ws.move_count-1)
    assert not adaptation.summarize(ws, moves)
    ws._views[-1] = ({"round": ws.round}, ws.move_count)
    moves[-1]["player"] = ws.seat
    moves.append({"player": "P1", "action": "accept"})
    assert not adaptation.summarize(ws, moves)
    moves[-2]["player"] = "P1"
    ws.audit[-1]["comparison"]["rows"][0]["terminal"] = True
    assert not adaptation.summarize(ws, moves)
