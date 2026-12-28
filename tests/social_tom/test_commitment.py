"""Offline checks for the plan executor. No network or stored completions."""
from copy import deepcopy
from contextlib import closing
import json
from pathlib import Path

from socialrsi.experiments.hanabi_gap import design, hle
from socialrsi.experiments.socialexec_skill.commitment import comparison, followup, policy, rescue, study
from socialrsi.workspace.hanabi_faces import to_faces


def test_origin_tracking_and_observable_twins():
    bank = design.cases()
    with hle.HLE(Path(".cache/plan-hle")) as engine:
        for c in bank.values():
            first, moves, branches = design.play_prefix(engine, c, lambda v: "play:0")
            obs = rescue.project(first, 1)
            targets = design.anchors(first)
            intent = {"slot": targets[c.initial], "within": 4}
            saved = policy.remember(intent, obs, 0)
            states, events = [], []
            for branch in branches:
                after = rescue.project(branch.current, len(moves) + 1)
                assert after["history"][:len(obs["history"])] == obs["history"]
                stats = policy.progress(saved, after)
                states.append(after["state"])
                events.append(stats["events"])
                assert stats["original_slots"][intent["slot"]]["current"] == branch.original
                assert stats["turns_left_including_now"] == 4 - len(moves)
                assert not {"side", "at_risk", "warned", "initial", "deck", "case", "branch"} & stats.keys()
                assert len(after["state"]["discard_pile"]) == sum(
                    r["misfire"] or r["move"]["action_type"] == "DISCARD" for r in after["history"])
            assert len(states) == 2 and states[0] == states[1] and events[0] != events[1]


def test_slot_identity_tracks_positive_marks_and_replacements():
    cards = [{"rank": 0, "color": c} for c in "RRYGB"]
    obs = dict(state=dict(seat="P1", partner_hand=cards, round=1), history=[])
    mem = policy.remember({"within": 2}, obs, 1)
    after = deepcopy(obs)
    after["history"] = [
        dict(id=1, player="P1", move=dict(action_type="REVEAL_COLOR", color="R", target_offset=1)),
        dict(id=2, player="P0", move=dict(action_type="DISCARD", card_index=0)),
    ]
    after["state"].update(partner_hand=cards[1:]+[cards[0]], round=2)
    a, b, c, *_ = policy.progress(mem, after)["original_slots"]
    assert a["current"] is None and b["current"] == 0 and c["current"] == 1
    assert a["marked_since"] and b["marked_since"] and not c["marked_since"]
    assert b["card"]["rank"] == 1 and mem["hand"][1]["rank"] == 0


def test_no_registration_repair_and_limits():
    choice = dict(trigger="same_side_unwarned", deadline="before_discard", target_slot=3,
                  acceptable=["rank:2"])
    record = rescue.prior({"target_slot": 0}, choice, 5)
    assert record["watch"]["slot"] == 3 and record["watch"]["options"] == ["rank:2"]
    assert rescue.prior({}, None, 5)["watch"] is None
    assert not policy.valid_watch({**record["watch"], "within": True}, 5)
    assert not policy.valid_watch({**record["watch"], "slot": 5}, 5)
    assert not policy.valid_watch({**record["watch"], "truth": 1}, 5)
    assert len(set(c.key for c in study.positions())) == 128
    assert study.CAP * 2 == 10 * study.gateway.UNIT


def test_registration_respects_two_message_gateway_and_keeps_wrong_belief():
    # A wrong but well-formed first belief must survive intact into the plan request.
    belief = {"side": "newest", "critical": [0, 4], "target_slot": 4}
    received = []

    def ask(owner, turn, trial, messages):
        wire = study.gateway.wire(messages, trial)
        assert [m["role"] for m in messages] == ["system", "user"]
        assert owner == "registration/B01-o-t-1" and "B01-o-t-1" not in wire
        received.append(json.loads(messages[1]["content"]))
        return json.dumps(belief if turn == 0 else {"plan": None})

    with hle.HLE(study.CACHE) as engine:
        c = next(study.positions())
        j, choice, prior = rescue.register(c.key, design.start(engine, c), ask)
    assert j == belief == received[1]["your_previous_judgment"]
    assert choice is None and prior["watch"] is None
    assert "your_previous_judgment" not in received[0]


def test_invalid_and_test_replies_cannot_replace_the_plan(monkeypatch):
    seen = []
    def stub(self, op, reply):
        seen.append(reply)
        if reply.get("edit") == "test":
            return {"request": True}
        if reply.get("move") == "bad":
            return {"rejected": "bad move"}
        return {"request": False}
    monkeypatch.setattr(policy.runtime.Workspace, "send", stub)
    ws = object.__new__(policy.Workspace)
    ws.arm, ws.events = policy.TREATMENT, []
    ws.view = dict(state=dict(round=1, seat="P1", partner_hand=[{"color":"R","rank":0}]), history=[])
    ws.memory = policy.remember({"within": 2}, ws.view, 0)
    old = deepcopy(ws.memory)
    ws.send("answer", dict(move="bad", auto=True, watch=None))
    ws.send("answer", dict(edit="test", code="...", watch=None))
    assert ws.memory == old and not ws.events
    ws.send("answer", dict(move="run", auto=True, p=0.4))
    assert seen[-1] == {"move":"run","auto":False}
    assert ws.events[-1]["unused_p"] == 0.4 and ws.memory == old
    ws.view["state"]["round"] = 2
    ws.send("answer", dict(move="run", auto=True))
    assert ws.memory is None and seen[-1]["auto"] is True


def test_public_comparison_all_128_twin_boards():
    with hle.HLE(study.CACHE) as engine:
        for c in study.positions():
            first, moves, branches = design.play_prefix(engine, c, lambda v: "play:0")
            initial = rescue.project(first, 1)
            mem = policy.remember({"within": 8}, initial, 0)
            before = to_faces(initial)
            before["commitment"] = policy.progress(mem, initial)
            assert comparison.effects(before) is None
            twins = []
            for branch in branches:
                obs = rescue.project(branch.current, len(moves)+1)
                visible = to_faces(obs)
                assert comparison.effects(visible) is None
                visible["commitment"] = policy.progress(mem, obs)
                table = comparison.effects(visible)
                assert set(table) == {"partner_discard_slots_in_order", "removals", "legal_hints"}
                [event] = table["removals"]
                assert len(event["matching_originals_before"]) == 2
                assert event["matching_originals_before"][event["ordinal_from_oldest"]-1] == event["original"]
                cards = visible["state"]["partner_hand"]
                legal = [m for m in visible["state"]["legal_moves"] if m["action_type"].startswith("REVEAL")]
                assert len(table["legal_hints"]) == len(legal)
                for row, move in zip(table["legal_hints"], legal, strict=True):
                    [(attr, value)] = row["hint"].items()
                    assert move[attr] == value
                    assert row["touches_current"] == [i for i, card in enumerate(cards) if card[attr] == value]
                    for original in row["touches_original"]:
                        assert visible["commitment"]["original_slots"][original]["current"] in row["touches_current"]
                twins.append(table)
            assert {t["removals"][0]["ordinal_from_oldest"] for t in twins} == {1, 2}
            left, right = [[(r["hint"], r["touches_current"]) for r in t["legal_hints"]] for t in twins]
            assert left == right


def test_comparison_ignores_draws_and_removed_duplicates():
    cards = [{"color": c, "rank": 1} for c in "RRRGB"]
    current = {"state": {"seat": "P0", "partner_hand": cards[2:]+cards[:2], "legal_moves": [
        {"action_type": "REVEAL_COLOR", "color": "R", "target_offset": 1}]}, "history": []}
    current["commitment"] = {
        "original_slots": [dict(card=c, original=i, current=None if i < 2 else i-2) for i, c in enumerate(cards)],
        "events": [dict(id=i+1, event="DISCARD", original=o) for i, o in enumerate((0, None, 1))],
    }
    table = comparison.effects(current)
    assert [r["matching_originals_before"] for r in table["removals"]] == [[0, 1, 2], [1, 2]]
    assert table["legal_hints"][0]["touches_current"] == [0, 3, 4]
    assert table["legal_hints"][0]["touches_original"] == [2]


def test_comparison_budget_includes_existing_charges_and_never_takes_native_share(tmp_path, monkeypatch):
    from socialrsi.experiments.socialexec_loop import ledger

    monkeypatch.setattr(study, "manifest", lambda stage, items: {"stage": stage, "code": {}})
    with closing(ledger.open_db(tmp_path)) as db:
        ledger.pin(db, "design", study.manifest("gap", []))
        db.execute("INSERT INTO req(state,usd,reserved) VALUES('ok','0.8',1000000000)")
        db.executemany("INSERT INTO done(scenario) VALUES(?)", [(k,) for k, _ in study.panel("gap")[:96]])
        available = followup.panel("gap", db)
        assert len(available) == 96
        assert [c.budget for k, c in available] == ["tight"]*64 + ["open"]*32
        assert followup.manifest("gap", available, db)["cap"] == 4*study.gateway.UNIT
        db.execute("INSERT INTO wallet(val) VALUES('5'),('3.75')")
        assert followup.manifest("gap", available, db)["cap"] == 3_750_000_000
        assert followup.manifest("native", [], db)["cap"] == 5*study.gateway.UNIT
