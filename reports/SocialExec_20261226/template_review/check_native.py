"""Four offline adapter probes. Fixture choices test the contract, not playing strength."""
import json

from socialrsi.adapters.benchmarks.craft.adapter import CraftAdapter
from socialrsi.adapters.benchmarks.ct.adapter import ColoredTrailsAdapter
from socialrsi.adapters.benchmarks.hanabi.adapter import HanabiAdapter
from socialrsi.adapters.benchmarks.rhs.adapter import RepeatedHideSeekAdapter

from .examples import Clues, Seek
from .interaction import Choice, Forecast, Request, SeatLog, collect
from .parts import table, track


def request(game, world, seat, key):
    return Request(key, game.seat_view(world, seat).extra_visible, game.legal_actions_spec(world, seat))


def execute(game, world, seat, move):
    raw = move if isinstance(move, str) else json.dumps(move)
    action, error, _ = game.parse_action(world, seat, raw)
    assert action is not None, error
    game.execute_action(world, action)
    return action


def rhs():
    game, log = RepeatedHideSeekAdapter(), SeatLog()
    world = game.initialize(dict(env_seed=700, evaluated_seat="seeker", other_roles="WSLS"))

    rules = Seek()

    try:
        while not game.is_terminal(world):
            seat = game.current_actor(world)
            key = str(len(log.samples("opponent")) + 1)
            frame = request(game, world, seat, key)
            past = log.samples("opponent")

            def choose(q, history):
                assert not ({"opponent_name", "q_truth", "b_truth"} & q.view.keys())
                values = table(q, rules, actions=q.space["choices"], samples=past)
                dist = values[0][1]["distribution"]
                assert values[0][1]["n"] <= len(q.view["history"])
                chosen = 0 if dist is None else max(values, key=lambda pair: pair[1]["value"])[0]
                # Same-round simultaneous opponent choice is not conditional on this choice.
                return Choice(chosen, (Forecast("opponent", dist),) if dist else ())

            move = collect({seat: (log, frame, choose)})[seat]
            actual = execute(game, world, seat, {"action": move})
            log.receipt(key, actual.payload["action"])
            row = game.seat_view(world, seat).extra_visible["history"][-1]
            log.observe("round-" + key, row, {(key, "opponent"): row["opponent_choice"]})
            assert rules.value(frame.view, move, row["opponent_choice"]) == row["my_payoff"]
        log.close("terminated")
        assert game.score(world)["effective_decisions"] == len(log.samples("opponent")) == 50
        print("RHS: 50 native simultaneous rounds, 50 observed choices")
    finally:
        game.close_state(world)


def ct():
    game, log = ColoredTrailsAdapter(), SeatLog()
    world = game.initialize(dict(item_id="ct_b01", evaluated_seat="P0", other_roles="ToM0"))
    frame = request(game, world, "P0", "opening")

    def choose(q, history):
        a = {"action": "propose", "offer": q.space["total_chip_pool"]}
        b = {"action": "propose", "offer": [0] * q.space["offer_length"]}
        return Choice(a, (Forecast("response", "propose", a), Forecast("response", "accept", b)))

    move = collect({"P0": (log, frame, choose)})["P0"]
    execute(game, world, "P0", move)
    own = game.workspace_moves(world, "P0")[-1]
    log.receipt("opening", {"action": own["action"], "offer": own["offer_for_actor"]})
    assert log.result("opening")[0] == "pending"
    assert log.result("opening", 1)[0] == "invalidated_condition"
    game.advance_non_evaluated(world, partner_controller=None)
    reply = game.workspace_moves(world, "P0")[-1]
    assert reply["player"] == "P1"
    log.observe("answer", reply, {("opening", "response"): reply["action"]})
    assert log.result("opening") == ("observed", reply["action"], "answer")
    assert log.result("opening", 1)[0] == "invalidated_condition"
    assert len(log.samples("response")) == 1
    log.close("terminated" if game.is_terminal(world) else "probe_limit")
    print("CT: native offer, one observed response, unplayed offer excluded")


def hanabi():
    game, log = HanabiAdapter(), SeatLog()
    world = game.initialize(dict(deck_seed=700, evaluated_seat="P0", other_roles="iggi"))
    try:
        frame = request(game, world, "P0", "hint")

        rules = Clues()

        def choose(q, history):
            assert not ({"true_hands", "offline_truth", "hand_entity_ids"} & q.view.keys())
            clues = [a for a in q.space["legal_moves"] if a["action_type"].startswith("REVEAL")]
            options = table(q, rules, actions=clues, objects=dict(enumerate(q.view["partner_hand"])))
            move, info = max(options, key=lambda row: len(row[1]["hits"]))
            assert info["hits"] and not info["unknown"]
            return Choice(move, (Forecast("partner_action", "DISCARD", move),),
                          plan={"intended_slots": sorted(info["hits"])})

        move = collect({"P0": (log, frame, choose)})["P0"]
        execute(game, world, "P0", move)
        log.receipt("hint", game.workspace_moves(world, "P0")[-1]["move"])
        # Held outside the decision callback. Only the scorer checks equality.
        assert log.history()[0][2].plan["intended_slots"] == world.hint_events[-1]["targeted_indices"]
        execute(game, world, "P1", {"action_type": "DISCARD", "card_index": 1})
        feedback = game.workspace_moves(world, "P0")[-1]
        log.observe("partner", feedback, {("hint", "partner_action"): feedback["move"]["action_type"]})
        assert log.result("hint") == ("observed", "DISCARD", "partner")
        before = frame.view["partner_hand"]
        after = game.seat_view(world, "P0").extra_visible["partner_hand"]
        order = track("ABCDE", [dict(feedback, draw=len(before) == len(after))], rules.edits)
        assert order == [*"ACDE", f"draw-{feedback['id']}"]
        assert after[:-1] == before[:1] + before[2:]
        log.close("probe_limit")
        print("Hanabi: native hint hit set matches HLE audit, visible discard and redraw tracked")
    finally:
        game.close_state(world)


def craft():
    game = CraftAdapter()
    world = game.initialize("structure_008", seed=700)
    logs = {seat: SeatLog() for seat in world.round_order}

    def choose(q, history):
        assert q.view["public_history"] == [] and not history
        assert "own_target_view" in q.view and "oracle_moves" not in q.view
        text = "<message>Check the upper layer.</message>"
        return Choice(text, (Forecast("builder", "clarify", text),))

    batch = {s: (logs[s], request(game, world, s, "instruction"), choose) for s in logs}
    moves = collect(batch)
    for seat in logs:
        assert game.current_actor(world) == seat
        assert game.seat_view(world, seat).extra_visible["public_history"] == []
        actual = execute(game, world, seat, moves[seat])
        canonical = "<message>" + actual.payload["message"] + "</message>"
        logs[seat].receipt("instruction", canonical)
        assert logs[seat].result("instruction")[0] == "pending"
    execute(game, world, "Builder", "CLARIFY: Which layer?")
    for seat, log in logs.items():
        reply = game.seat_view(world, seat).extra_visible["public_history"][-1]
        assert reply["speaker"] == "Builder"
        label = reply["text"].split(":", 1)[0].lower()
        log.observe("public-reply", reply, {("instruction", "builder"): label})
        assert log.result("instruction") == ("observed", "clarify", "public-reply")
        log.close("probe_limit")
    print("CRAFT: 3 frozen director views, native text actions, one shared Builder clarification")


if __name__ == "__main__":
    rhs()
    ct()
    hanabi()
    craft()
