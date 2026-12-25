"""Hanabi model boundary checks. No provider is contacted."""
from copy import deepcopy
from dataclasses import replace
import json
import os
from types import SimpleNamespace

import pytest

from socialrsi.workspace import hanabi_faces as ranks
from socialrsi.adapters.benchmarks.hanabi.adapter import HanabiAdapter, NativeHanabiAdapter
from socialrsi.agents.social_tom.deliberation.consequences import PlayHorizon
from socialrsi.agents.socialexec_checks.constraints import joint_status, play_status
from socialrsi.agents.socialexec_checks.views import view_hint
from socialrsi.experiments.socialexec_loop import archive, plan, prompt
from socialrsi.experiments.socialexec_skill import protocol
from socialrsi.experiments.socialexec_skill.checked import runtime
from socialrsi.experiments.socialexec_study import games
from socialrsi.workspace import domain


def hint(r):
    return {"action_type": "REVEAL_RANK", "rank": r, "target_offset": 1}


def card(c, r):
    return {"color": c, "rank": r}


def knowledge(c=None, r=None):
    return dict(color=c, rank=r, plausible_colors=[c] if c else list("RYGWB"),
                plausible_ranks=[r] if r is not None else list(range(5)))


def native_state():
    v = dict(current_player=0, life_tokens=2, information_tokens=5, deck_size=34,
             fireworks=dict(R=2, Y=0, G=0, W=0, B=5), discard_pile=[card("G", 1)],
             observed_hands=[[{"private": "test-only"}], [card("Y", 0), card("R", 4)]],
             card_knowledge=[[knowledge("R", 2), knowledge(), knowledge("B", 0),
                              knowledge("Y", 4), knowledge()], [knowledge(), knowledge()]],
             legal_moves=[hint(0), hint(4), {"action_type": "PLAY", "card_index": 0}],
             legal_moves_as_int=[15, 19, 5])
    v["deck_size"] = 50 - sum(v["fireworks"].values()) - len(v["discard_pile"]) - 2 - 5
    return SimpleNamespace(turn_count=1, snapshot={"player_views": {"0": v}},
        public_log=[dict(turn=1, action_type="REVEAL_RANK", player="P1", move=hint(4),
                         summary="REVEAL_RANK " + json.dumps(hint(4)))])


def test_face_view_and_all_model_surfaces_are_consistent():
    state = native_state()
    saved = deepcopy(state)
    a, raw = HanabiAdapter(), NativeHanabiAdapter()
    native = raw.seat_view(state, "P0").extra_visible
    v = a.seat_view(state, "P0").extra_visible
    projection = a.shell_projection(state, "P0", 2)
    assert v["partner_hand"] == [card("Y", 1), card("R", 5)]
    assert v["recent_public_moves"][0]["move"] == hint(5)
    assert v["own_card_knowledge"][0]["rank"] == 3 and v["fireworks"]["R"] == 2
    assert v["own_card_knowledge"][1]["rank"] is None
    assert v["partner_card_knowledge"][1]["plausible_ranks"] == [1, 2, 3, 4, 5]
    assert v["discard_pile"][0]["rank"] == 2
    assert v["rank_copies"] == native["rank_copies"] == [3, 2, 2, 2, 1]
    assert v["legal_moves_as_int"] == native["legal_moves_as_int"]
    assert projection["parameters"]["legal_moves"] == v["legal_moves"]
    assert projection["parameters"]["rank_base"] == 1
    assert a.workspace_moves(state, "P0")[0]["move"] == hint(5)
    assert raw.workspace_moves(state, "P0")[0]["move"] == hint(4)
    system, messages = a.render_turn_prompt(state, "P0")
    text = messages[0]["content"]
    assert ranks.RULE in system and "Y1 (rank=1)" in text and "R5 (rank=5)" in text
    assert "test-only" not in text and "test-only" not in str(projection)
    for label in [text, projection["events"][0]["text"], projection["history"][0]["content"],
                  a.format_repair_prompt(state, "P0", "bad hint")]:
        assert '"rank": 5' in label and '"rank": 0' not in label
    for shown, expected in zip(v["legal_moves"], native["legal_moves"], strict=True):
        action, error, _ = a.parse_action(state, "P0", json.dumps(shown))
        assert error is None and action.payload == expected
        assert ranks.visible_move(a, action.payload) == shown
    assert state == saved


@pytest.mark.parametrize("value", [0, 6, 1.0, True, "2", None, -1])
def test_illegal_face_hints_are_not_reinterpreted(value):
    with pytest.raises(ValueError):
        ranks.native_move(hint(value))
    action, error, category = HanabiAdapter().parse_action(native_state(), "P0", json.dumps(hint(value)))
    assert action is None and "1..5" in error and category == "schema_error"


def test_domain_and_review_are_invariant_to_units():
    state = native_state()
    v = NativeHanabiAdapter().shell_projection(state, "P0", 2)["parameters"]
    shown = HanabiAdapter().shell_projection(state, "P0", 2)["parameters"]
    for args in ({"hints": True}, {"all_slots": True}, {"slot": 0}):
        before, after = [domain.hanabi_evidence(d, args) for d in (v, shown)]
        for k in ("unseen_by_rank", "playable", "critical_discard", "critical_misplay"):
            assert before[k] == after[k]
        assert after["playable"][0] == 1 and after["playable"][2] == 0
    assert domain.hanabi_evidence(shown, {"slot": 0})["probability"] == {"R3": 1.}
    assert [h["hint"] for h in domain.hanabi_evidence(shown, {"hints": True})["hints"]] == ["1", "5"]
    assert "1..5" in view_hint(shown, [])
    for slot in range(5):
        play = {"action_type": "PLAY", "card_index": slot}
        for check in play_status, joint_status:
            assert check(shown, play) == check(v, play)
    assert joint_status(shown, {"action_type": "PLAY", "card_index": 0}) == "certain"
    assert joint_status(shown, {"action_type": "PLAY", "card_index": 2}) == "impossible"
    old, new = PlayHorizon(v), PlayHorizon(shown)
    assert old.audit == new.audit
    for native, face in [("0", "1"), ("4", "5")]:
        touched = [2] if face == "1" else [3]
        a = domain.query("hanabi", v, dict(hint=native, touched=touched))
        b = domain.query("hanabi", shown, dict(hint=face, touched=touched))
        assert a == b
    with pytest.raises(ValueError):
        domain.query("hanabi", shown, dict(hint="0", touched=[1]))


def test_loop_both_arms_keep_code_and_slot_numbers_opaque():
    state = native_state()
    obs = prompt.observation(NativeHanabiAdapter(), state, "P0", 2)
    active = "def decide(x): return {'move':x['base']['move']}"
    advice = {"move": hint(0), "p": .25}
    review = dict(base=advice, active=advice, previous={"move": hint(4), "p": .6}, reasons=["manual"],
                  stats={}, hint={}, note="slot 0", audit=dict(recent=[], automatic=0, previous=None,
                                                               active=None, streak=0))
    with archive.replay_indices():
        legacy = prompt.messages("hanabi", obs, review, active, "")
        assert "rank 0..4" in legacy[0]["content"]
        assert json.loads(legacy[1]["content"])["active"]["move"] == hint(0)
    base = prompt.messages("hanabi", obs, review, active, "")
    ws = SimpleNamespace(name="hanabi", active=active, previous="")
    inspected = runtime.messages(ws, obs, review, 0)
    for pair in [protocol.augment(base, arm, "hanabi") for arm in "AB"] + [inspected]:
        assert ranks.RULE in pair[0]["content"]
        data = json.loads(pair[1]["content"])
        assert data["active_rule"] == active and data["note"] == "slot 0"
        assert data["base"]["move"] == data["active"]["move"] == hint(1)
        assert data["previous"]["move"] == data["history"][0]["move"] == hint(5)
    assert obs["state"]["legal_moves"][0] == hint(0)
    assert ranks.to_faces({"replies": {"R0": [0, 1], "P0": [1, 0]}}) == {
        "replies": {"R1": [0, 1], "P0": [1, 0]}}


@pytest.mark.skipif(os.getenv("LOOP_DOCKER_TESTS") != "1", reason="requires offline Docker images")
def test_guest_and_manual_rank_hints_through_actual_hle():
    plan.check_images()
    task = next(j.data for j in plan.jobs() if j.scenario == "D05")
    seat = task.evaluated_seat
    with games.opening(task) as (game, state), runtime.Workspace(task) as ws:
        obs = prompt.observation(game, state, seat, 1)
        ws.send("begin", obs)
        expected = next(m for m in obs["state"]["legal_moves"] if m["action_type"] == "REVEAL_RANK")
        source = '''def decide(x):
    s = x["state"]
    if min(s["own_card_knowledge"][0]["plausible_ranks"]) < 1:
        return {"move":{"action_type":"PLAY","card_index":-1}}
    for move in s["legal_moves"]:
        if move["action_type"] == "REVEAL_RANK":
            return {"move":move}'''
        receipt = ws.send("answer", dict(edit="test", code=source))["tested"]
        assert receipt["status"] == "pass" and receipt["preview"]["move"] == ranks.to_faces(expected)
        assert "rejected" in ws.send("answer", dict(move=hint(0), auto=False))
        result = ws.send("answer", dict(edit="install", tested=receipt["ticket"], move="run", auto=False))
        ws.verify(result, {"code": source})
        assert result["move"] == result["active"]["move"] == expected
        games.advance(game, state, seat, result["move"])
        history = game.workspace_moves(state, seat)
        assert history[len(obs["history"])]["move"] == expected
        ws.send("settle", history[len(obs["history"]):])
        obs = prompt.observation(game, state, seat, 2)
        ws.send("begin", obs)
        expected = next(m for m in obs["state"]["legal_moves"] if m["action_type"] == "REVEAL_RANK")
        out = ws.send("answer", dict(move=ranks.to_faces(expected), auto=False, edit="reset"))
        assert out["move"] == out["previous"]["move"] == expected
        games.advance(game, state, seat, out["move"])
        assert game.workspace_moves(state, seat)[len(obs["history"])]["move"] == expected


def test_compact_plan_protocol_public_fields_and_action_roundtrip():
    native = dict(own=[dict(ranks=[0, 4])], partner_knowledge=[dict(ranks=[2])],
                  partner_cards=[["G", 0]], legal=["rank:0", "rank:4", "play:0"],
                  history=[dict(action="rank:0"), dict(action="play:1", revealed=["Y", 4])],
                  fireworks={"G": 1})
    shown = ranks.compact_view(native)
    assert shown["own"][0]["ranks"] == [1, 5] and shown["partner_knowledge"][0]["ranks"] == [3]
    assert shown["partner_cards"] == [["G", 1]] and shown["fireworks"] == {"G": 1}
    assert shown["history"] == [dict(action="rank:1"), dict(action="play:1", revealed=["Y", 5])]
    assert shown["legal"] == ["rank:1", "rank:5", "play:0"]
    assert [ranks.compact_hint(s, native=True) for s in shown["legal"]] == native["legal"]
    assert all(ranks.compact_hint(s, native=True) is None for s in ("rank:0", "rank:6", "rank:01"))
    with pytest.raises(ValueError):
        ranks.compact_view(shown)


@pytest.mark.skipif(os.getenv("LOOP_DOCKER_TESTS") != "1", reason="requires offline Docker images")
def test_initial_workspace_advice_and_private_memory_match_on_same_opening():
    plan.check_images()
    task = next(j.data for j in plan.jobs() if j.scenario == "D05")
    seat = task.evaluated_seat

    def cache(key, stamp, compute):
        return compute()

    native = games.Workspace(task, plan.IMAGE, cache)
    shown = games.Workspace(replace(task, arm="ReadOnly"), plan.IMAGE, cache)
    original = task.initial_workspace.checkout("hanabi")
    for f in ("strategy.py", "signals.py"):
        assert native.ws.files[f] == shown.ws.files[f] == original[f]
    with games.opening(task) as (game, state):
        for turn in (1, 2):
            a = native.begin(game, state, seat, turn)
            b = shown.begin(HanabiAdapter(), state, seat, turn)
            assert a and b, (native.tools, shown.tools)
            assert b["move"] == ranks.to_faces(a["move"])
            assert b["move"] in HanabiAdapter().seat_view(state, seat).extra_visible["legal_moves"]
            assert b["evidence"] == a["evidence"]
            assert native.ws.files["memory.json"] == shown.ws.files["memory.json"]
            games.advance(game, state, seat, a["move"])


@pytest.mark.skipif(os.getenv("LOOP_DOCKER_TESTS") != "1", reason="requires offline Docker images")
def test_review_replay_decodes_both_hints_and_subsequent_moves(monkeypatch):
    from socialrsi.experiments.socialexec_study import replay

    # Actual HLE deals, observations, partner reactions and scoring. Use a fixed continuation
    # so this test exercises the two forks without invoking a provider or a policy subprocess.
    plan.check_images()
    job = next(j for j in plan.jobs() if j.scenario == "D05")
    task = job.data
    seat = task.evaluated_seat
    game = HanabiAdapter()
    rows = []
    with games.opening(task) as (native, state):
        for turn in (1, 2):
            view = game.seat_view(state, seat).extra_visible
            hints = [m for m in view["legal_moves"] if m["action_type"] == "REVEAL_RANK"]
            final = max(hints, key=lambda m: m["rank"])
            draft = final if turn == 1 else next(m for m in view["legal_moves"] if m["action_type"] == "PLAY")
            before = len(game.workspace_moves(state, seat))
            games.advance(native, state, seat, ranks.native_move(final))
            feedback = game.workspace_moves(state, seat)[before:]
            assert feedback[0]["move"] == final
            rows.append(dict(turn=turn, move=final, visible=view, draft=dict(move=draft),
                             final=dict(move=final), feedback=feedback))

    class FixedPolicy:
        def __init__(self, *args):
            pass

        def begin(self, game, state, seat, turn):
            assert game.face_values
            legal = game.seat_view(state, seat).extra_visible["legal_moves"]
            return dict(move=next(m for m in legal if m["action_type"] == "PLAY"))

    monkeypatch.setattr(replay, "Workspace", FixedPolicy)
    baseline = deepcopy(rows)
    result = replay.compare(job, dict(turns=rows, opening=task.opening_sha256),
                            task.initial_workspace, plan.IMAGE, lambda key, stamp, run: run())
    assert rows == baseline and [item["changed"] for item in result] == [False, True]
    for branch in ("draft_outcome", "final_outcome"):
        assert 0 <= result[1][branch]["score"] <= 25
