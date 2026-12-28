"""Acceptance checks for the reference design. Python standard library only."""
from copy import deepcopy
from dataclasses import replace
import unittest

from .episode import Episode, Forecast, Plan, Question, Request
from .examples import Clues, Offers, Repeat, Switch, clues, offers, revision, water
from .starter import Program

BID = Question("accept", "partner", "first reply", ("no", "yes"), True)
OTHER = Question("opponent", "other player", "simultaneous reveal", (0, 1))


def frame(key, view=None):
    return Request(key, {} if view is None else view, [3, 6])


class TestDecision(unittest.TestCase):
    def test_empty_template_and_direct_action(self):
        seat = Episode(Program, [BID])
        report = seat.preview(frame("a"))
        self.assertEqual(report["rows"], [])
        self.assertEqual(seat.submit("a", 17), 17)
        self.assertEqual(seat.audit("a")["scores"], [])
        self.assertIsNone(seat.audit("a")["accepted"])
        seat.preview(frame("b"), direct=True)
        seat.submit("b", 4)
        self.assertEqual(seat.audit("b")["version"], "direct")

    def test_preview_has_no_external_effects(self):
        seat = Episode(Offers, [BID])
        a = seat.preview(frame("a"), [3, 6])
        b = seat.preview(frame("a"), [6, 3])
        self.assertEqual(a["rows"], b["rows"][::-1])
        self.assertEqual(seat.log.history(), ())
        b["rows"].clear()
        b["forecasts"][0].estimate.clear()
        seat.submit("a", 6)
        self.assertEqual(seat.audit("a")["scores"][0]["forecast"].estimate["yes"], 0.3)
        with self.assertRaises(ValueError):
            seat.submit("a", 6)

    def test_stale_input_illegal_move_and_bounded_candidates(self):
        seat = Episode(Program, legal=lambda req, a: a in req.space, limit=2)
        with self.assertRaises(ValueError):
            seat.preview(frame("a"), range(100))
        seat.preview(frame("a"), [3])
        with self.assertRaises(ValueError):
            seat.submit("a", -1)
        self.assertFalse(seat.log.history())
        seat.observe("e", {"updated": True})
        with self.assertRaises(ValueError):
            seat.submit("a", 3)
        seat.preview(frame("a"), [3])
        self.assertEqual(seat.submit("a", 6), 6)  # legal, outside the short candidate list

    def test_receipt_correction_and_delayed_evidence(self):
        seat = Episode(Offers, [BID])
        seat.preview(frame("a"), [3, 6])
        seat.submit("a", 3)
        seat.preview(frame("b"), [3, 6])
        seat.submit("b", 6)
        seat.receipt("b", 6, accepted=False)
        self.assertEqual([v["status"] for v in seat.audit("b")["scores"]],
                         ["invalidated_condition"] * 2)
        seat.observe("later", {}, {("a", "accept"): "no"})
        self.assertEqual([v["status"] for v in seat.audit("a")["scores"]], ["pending"] * 2)
        seat.receipt("a", 6)  # actual differs from proposed
        seat.receipt("a", 6)
        self.assertEqual([v["status"] for v in seat.audit("a")["scores"]],
                         ["invalidated_condition", "observed"])
        self.assertEqual(seat.audit("a")["applied"], 6)
        self.assertEqual(len(seat.log.samples("accept")), 1)
        with self.assertRaises(ValueError):
            seat.receipt("a", 3)

    def test_no_negative_from_absence(self):
        seat = Episode(Offers, [BID])
        seat.preview(frame("a"), [3])
        seat.submit("a", 3)
        seat.receipt("a", 3)
        seat.log.expire("a", "accept", "ended before answer")
        score, = seat.audit("a")["scores"]
        self.assertEqual((score["status"], score["loss"]), ("unobservable", None))
        with self.assertRaises(ValueError):
            seat.observe("e", {}, {("a", "accept"): "no"})
        seat.log.close("terminated")
        with self.assertRaises(ValueError):
            seat.preview(frame("b"))

    def test_forecasts_must_be_explicit_and_well_formed(self):
        seat = Episode(Offers, [BID])
        seat.preview(frame("a"), [3])
        valid = Forecast("accept", {"no": 0.9, "yes": 0.1}, 3)
        for invalid in ((replace(valid, given=...),), (replace(valid, estimate={"yes": 1}),),
                        (replace(valid, estimate={"yes": 0.5, "no": 0.6}),), (valid, valid)):
            with self.assertRaises(ValueError):
                seat.submit("a", 3, forecasts=invalid)
        seat.submit("a", 3, forecasts=[])
        self.assertEqual(seat.audit("a")["scores"], [])
        self.assertEqual(seat.audit("a")["forecast_source"], "model")

    def test_archive_distinguishes_advice_execution_and_outcome(self):
        seat = clues()
        a = seat.audit("d2")
        self.assertNotEqual(a["advice"], a["applied"])
        self.assertTrue(a["applied_option"])
        self.assertEqual(a["forecast_source"], "model")
        self.assertEqual(a["scores"][0]["observed"], "no")
        self.assertAlmostEqual(a["scores"][0]["loss"], 0.64)
        self.assertIsNone(a["plan_change"]["next"])
        self.assertEqual(a["plan_change"]["previous"].target, "C")
        self.assertEqual(offers().audit("quote")["scores"][1]["loss"], 0.09)
        self.assertAlmostEqual(water(), 0.746)


class TestPlanAndVersion(unittest.TestCase):
    def test_events_before_first_call_have_a_separate_opening(self):
        opening = {"hand": [{"rank": 2}, {"rank": 5}]}
        seat = Episode(Clues, opening=opening)
        opening["hand"].clear()
        seat.observe("first", {"removed": 0, "draw": False})
        req = Request("after", {"hand": [{"rank": 5}]}, [{"rank": 5}])
        for _ in range(2):
            self.assertEqual(seat.preview(req, req.space)["rows"][0]["hits"], {"B"})

    def test_ambiguous_objects_do_not_invent_a_target(self):
        seat = Episode(Clues)
        view = {"hand": [{"color": "Y", "rank": 5}], "marked": [], "tokens": 1}
        plan = Plan("p", "keep", "A", "prior", "can_hint", "left_or_marked", ({"rank": 5},), 3)
        seat.preview(frame("a", view))
        seat.submit("a", {}, plan=plan)
        seat.observe("event", {"removed": 42, "draw": False})
        report = seat.preview(frame("b", view))
        self.assertEqual(report["check"]["status"], "unknown")

    def test_switching_target_keeps_old_plan_and_expiry(self):
        seat = Episode(Clues)
        view = {"hand": [{"color": "Y"}, {"color": "R"}], "marked": [], "tokens": 0}
        p = Plan("old", "keep", "A", "prior", "can_hint", "left_or_marked", ({"color": "Y"},), 3)
        seat.preview(frame("one", view))
        seat.submit("one", {"wait": 1}, plan=p)
        self.assertEqual(seat.preview(frame("two", view))["check"]["status"], "waiting")
        seat.observe("event", {"removed": 0, "draw": False})
        view["hand"].pop(0)
        view["tokens"] = 1
        self.assertEqual(seat.preview(frame("two", view))["check"]["status"], "invalidated")
        new = replace(p, name="new", target="B", options=({"color": "R"},))
        seat.submit("two", {"wait": 1}, plan=new)
        report = seat.preview(frame("three", view))
        self.assertEqual(report["check"]["status"], "due")
        with self.assertRaises(ValueError):
            seat.submit("three", {"color": "R"}, plan=p)
        seat.submit("three", {"color": "R"})
        self.assertIsNone(seat.preview(frame("four", view))["active_plan"])
        self.assertEqual(seat.audit("two")["plan_change"]["previous"], p)
        self.assertEqual(seat.audit("one")["plan_change"]["next"], p)

    def test_failed_version_never_replaces_live_rule(self):
        class Broken(Program):
            def selftest(self):
                raise AssertionError("fixture")
        class Invalid(Program):
            def predict(self, c, field, given):
                return {0: 0.5, 1: 0.6}

        seat = Episode(Repeat, [OTHER])
        seat.preview(frame("a"), [0, 1])
        seat.submit("a", 0)
        for name, cls in (("broken", Broken), ("bad", Invalid)):
            with self.assertRaises((AssertionError, ValueError)):
                seat.test_version(name, cls)
            with self.assertRaises(ValueError):
                seat.activate(name)
        self.assertEqual(seat.active, "initial")
        self.assertEqual(list(seat.versions), ["initial"])

    def test_new_generator_checked_before_replacing_old_menu(self):
        class Duplicate(Program):
            def propose(self, c, limit):
                return ["a", "a"]
        seat = Episode(Program)
        seat.preview(frame("open"))
        seat.submit("open", "other")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            seat.test_version("bad-menu", Duplicate)
        self.assertEqual(seat.active, "initial")
        self.assertNotIn("bad-menu", seat.versions)

    def test_replay_and_rollback_are_separate(self):
        seat, comparison = revision()
        self.assertEqual(comparison, {"eligible": 4, "coverage": [3, 3], "paired": 3,
                                      "mean_loss": [0.5625, 0.0625]})
        self.assertEqual(seat.audit("5")["scores"][0]["loss"], 0.5625)
        self.assertEqual(seat.audit("5")["version"], "switch")
        self.assertEqual(seat.active, "initial")
        self.assertEqual(seat.audit("1")["version"], "initial")
        self.assertNotIn("round-5", str(seat.log.before("5")))

    def test_empirical_estimator_uses_no_future_or_other_seat(self):
        class Frequency(Program):
            def group_key(self, field, view, given):
                assert given is None
                return "all"
        x, y = Episode(Frequency, [OTHER]), Episode(Frequency, [OTHER])
        for i, outcome in enumerate((1, 0, 1)):
            key = str(i)
            report = x.preview(frame(key), [0, 1])
            self.assertEqual(report["rows"][0]["counts"]["opponent"], i)
            self.assertEqual(len(report["forecasts"]), int(i > 0))
            x.submit(key, 0)
            x.receipt(key, 0)
            x.observe("e" + key, {"opponent": outcome}, {(key, "opponent"): outcome})
        self.assertFalse(y.preview(frame("0"), [0])["forecasts"])
        before = deepcopy(x.log.history())
        x.test_version("alternative", Switch)
        self.assertEqual(x.compare("initial", "alternative", "opponent")["coverage"], [2, 2])
        self.assertEqual(x.log.history(), before)
        x.preview(frame("next"))
        x.activate("alternative")
        with self.assertRaises(ValueError):
            x.submit("next", 0)


if __name__ == "__main__":
    unittest.main()
