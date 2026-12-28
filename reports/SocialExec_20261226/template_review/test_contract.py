"""Synthetic edge cases. The engine and scorer are deliberately absent."""
import pytest

from reports.SocialExec_20261226.template_review.examples import Clues, Seek
from reports.SocialExec_20261226.template_review.interaction import Choice, Forecast, Request, SeatLog, collect
from reports.SocialExec_20261226.template_review.parts import compare, estimate, expected, table, track
from reports.SocialExec_20261226.template_review.starter import Rules


def test_non_social_variable_time_control_loop():
    class Valve(Rules):
        def propose(self, view, space, limit):
            rate = (view["target"] - view["level"]) / view["seconds"]
            return [min(space["upper"], max(space["lower"], rate))]

    def controller(frame, history):
        assert set(frame.view) == {"level", "target", "seconds"}
        [(rate, _)] = table(frame, Valve(), limit=1)
        predicted = frame.view["level"] + rate * frame.view["seconds"]
        return Choice(rate, (Forecast("level", predicted, rate),))

    def simulate(decide):
        log = SeatLog()
        # The fixture owns a continuous water level and an unobserved outflow.
        level, outflow = 0.15, 0.02
        for key, duration in (("x", 0.3), ("y", 0.9), ("z", 0.2)):
            view = {"level": level, "target": 0.75, "seconds": duration}
            req = Request(key, view, {"lower": 0.0, "upper": 1.0})
            rate = collect({"valve": (log, req, decide)})["valve"]
            assert 0.0 <= rate <= 1.0
            level += (rate - outflow) * duration
            log.receipt(key, rate)
            log.observe("meter-" + key, {"level": level}, {(key, "level"): level})
        log.close("time_limit")
        return log.samples("level")

    active = simulate(controller)
    idle = simulate(lambda *_: Choice(0.0))
    assert active[1].before.view["level"] == active[0].value
    assert active[0].action == 1 and 0 < active[1].action < 1
    assert active[-1].value == pytest.approx(0.746)
    assert idle[-1].value == pytest.approx(0.122)


def test_continuous_control_delayed_out_of_order():
    log = SeatLog()
    # Two independent setpoints, opaque camera handles, no turn or reward field.
    for key, u in (("s7", 0.25), ("s9", 1.4)):
        frame = Request(key, {"image_ref": key}, {"thrust": [-1.0, 1.0]})
        log.record(frame, Choice(u, (Forecast("position", 3.7, u), Forecast("temperature", 42.0))))
    log.receipt("s9", 1.0)  # actuator clipped this proposal
    log.observe("sensor-9", "visible", {("s9", "position"): 3.2, ("s9", "temperature"): 41.0})
    assert log.result("s9") == ("invalidated_condition", None, None)
    assert log.result("s9", 1) == ("observed", 41.0, "sensor-9")
    assert log.result("s7")[0] == "pending"
    log.observe("sensor-7", "visible", {("s7", "position"): 3.8})
    assert log.result("s7")[0] == "pending"
    log.receipt("s7", 0.25)  # receipt arrives after the measurement
    assert log.result("s7") == ("observed", 3.8, "sensor-7")
    assert [r.action for r in log.samples("position")] == [1.0, 0.25]
    log.close("time_limit")
    assert log.result("s7", 1) == ("unobservable", None, None)


def test_simultaneous_frozen_seats_no_partial_commit():
    left, right = SeatLog(), SeatLog()
    a = Request("same-id", {"private": [3]}, "bid")
    b = Request("same-id", {"private": [8]}, "bid")

    def first(q, history):
        assert q.view == {"private": [3]}
        q.view["private"].clear()
        b.view["private"][0] = 9  # simulate concurrent external mutation
        return Choice(2)

    def second(q, history):
        assert not history and not left.history()
        assert q.view == {"private": [8]}
        return Choice(6)

    assert collect({"A": (left, a, first), "B": (right, b, second)}) == {"A": 2, "B": 6}
    assert left.history()[0][1].view == {"private": [3]}
    assert right.history()[0][1].view == {"private": [8]}
    assert a.view == {"private": [3]}
    x, y = SeatLog(), SeatLog()
    with pytest.raises(ValueError, match="incomplete"):
        collect({"A": (x, a, first), "B": (y, b, lambda *_: None)})
    assert x.history() == y.history() == ()
    with pytest.raises(ValueError, match="shared"):
        collect({"A": (x, a, first), "B": (x, b, second)})


def test_rejection_and_forecast_window():
    log = SeatLog()
    log.observe("weather", {"rain": True})
    log.record(Request("a", {}, "text"), Choice("p", (Forecast("reply", "yes", "p"),)))
    log.receipt("a", None, accepted=False)
    assert log.result("a")[0] == "invalidated_condition"
    log.record(Request("b", {}, "text"), Choice("q", (Forecast("reply", "yes"),)))
    log.expire("b", "reply", "channel closed")
    assert log.result("b") == ("unobservable", None, None)
    with pytest.raises(ValueError):
        log.observe("late", {}, {("b", "reply"): "yes"})
    log.observe("late", {"message": "visible, outside that window"})
    assert log.samples("reply") == []


def test_terminal_only_feedback_and_unknown_execution():
    log = SeatLog()
    log.record(Request("start", {}, None), Choice(None, (Forecast("win", 0.8), Forecast("score", 5, None))))
    log.observe("terminal", {}, {("start", "win"): False, ("start", "score"): 0})
    log.close("terminated")
    assert log.result("start") == ("observed", False, "terminal")
    assert log.result("start", 1)[0] == "unobservable"
    with pytest.raises(ValueError, match="closed"):
        log.receipt("start", None)
    assert SeatLog().history() == ()


def test_replay_is_idempotent_no_future_or_proposal_leaks():
    log = SeatLog()
    frame = Request("1", {"history": []}, [0, 1])
    log.record(frame, Choice(1, (Forecast("opponent", {0: 0.8, 1: 0.2}),), version="v1"))
    assert not log.samples("opponent")
    frame.view["history"].append({"my_choice": 1})
    log.receipt("1", 1)
    log.receipt("1", 1)
    with pytest.raises(ValueError):
        log.receipt("1", 0)
    for _ in range(2):
        log.observe("e", {"visible": 0}, {("1", "opponent"): 0})
    with pytest.raises(ValueError):
        log.observe("e", {"visible": 1})
    with pytest.raises(ValueError):
        log.observe("f", {}, {("future", "opponent"): 1})
    rows = log.samples("opponent")
    assert len(rows) == 1 and rows[0].before.view["history"] == []
    assert estimate(rows, frame.view, 0, Seek().group_key) == (None, 0)
    assert estimate(rows, {"history": []}, 0, Seek().group_key) == ({0: 1.0}, 1)
    assert len(log.history()) == 3


def test_candidate_isolation_abstention_and_non_enumerable_space():
    view = {"scratch": []}

    def evaluate(v, x):
        v["scratch"].append(x)
        return len(v["scratch"])

    assert dict(compare(view, [1, 2], evaluate)) == dict(compare(view, [2, 1], evaluate)) == {1: 1, 2: 1}
    assert view["scratch"] == []
    q = Request("now", view, "text")
    assert table(q, Rules(), limit=2) == []
    with pytest.raises(ValueError, match="budget"):
        table(q, Rules())
    assert table(q, Rules(), actions=["a"], objects={1: "x"}, samples=[])[0][1] == {
        "hits": set(), "unknown": {1}, "distribution": None, "n": 0, "value": None,
    }
    assert expected({}, "x", {0: 1}, Rules().value) is None
    with pytest.raises(ValueError):
        expected({}, "x", {0: -1, 1: 2}, Rules().value)

    class Text(Rules):
        def propose(self, view, space, limit):
            return (str(i) for i in range(1000))

    assert [a for a, _ in table(q, Text(), limit=2)] == ["0", "1"]


def test_duplicate_objects_and_missing_edits():
    rules = Clues()
    q = Request("k", {}, None)
    cards = {"a": {"rank": 2}, "b": {"rank": 2}, "c": {"rank": 1}}
    rank = {"action_type": "REVEAL_RANK", "rank": 2}
    assert table(q, rules, actions=[rank], objects=cards)[0][1]["hits"] == {"a", "b"}
    event = {"id": 9, "draw": False, "move": {"action_type": "PLAY", "card_index": 0}}
    assert track(cards, [event], rules.edits) == ["b", "c"]
    assert track(cards, [event], Rules().edits) is None
    assert track(cards, [event], lambda *_: [(0, 1, ["c"])]) is None


def test_plan_advice_execution_and_goal_are_distinct():
    log = SeatLog()
    first = {"action_type": "REVEAL_RANK", "rank": 2}
    other = {"action_type": "REVEAL_COLOR", "color": "Y"}
    plan = {"target": "b", "acceptable": [first, other], "when": "still held", "within": 1}
    log.record(Request("prior", {}, []), Choice("wait", plan=plan))
    log.receipt("prior", "wait")
    plan["target"] = "overwritten"
    prior = log.history()[0][2].plan
    assert prior["target"] == "b"
    cards = {"b": {"rank": 2, "color": "Y"}, "c": {"rank": 2, "color": "B"}}
    now = Request("now", {}, [first, other])
    options = table(now, Clues(), actions=now.space, objects=cards)
    assert [prior["target"] in info["hits"] for _, info in options] == [True, True]
    # The controller takes a different acceptable action from the suggested one.
    log.record(now, Choice(other, (Forecast("retained", 0.95, other),)))
    log.receipt("now", other)
    assert other != first and other in prior["acceptable"]
    assert log.result("now")[0] == "pending"
    log.observe("discard", {}, {("now", "retained"): False})
    assert log.result("now") == ("observed", False, "discard")
    frame, prefix = log.before("now")
    assert frame == now and [v[0] for v in prefix] == ["decision", "receipt"]
    prefix[0][2].plan["target"] = "replay-only"
    assert log.before("now")[1][0][2].plan["target"] == "b"
