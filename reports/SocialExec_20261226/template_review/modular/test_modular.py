"""No network or credentials. Exercise the public host interface."""
import unittest

from ..full.episode import Question, Request
from .engine import Episode, distribution, ranked
from .starter import Program

BID = Question("accept", "partner", "reply", (0, 1), True)
SIDE = Question("side", "partner", "reveal", (0, 1))


class Offer(Program):
    def weight(self, c, action, outcome):
        return action if outcome else 10 - action

    def value(self, c, field, action, outcome):
        return (10 - action) * outcome

    def suggest(self, c, rows):
        return next((r["action"] for r in rows if r["rank"] == 1), None)


class TestComparison(unittest.TestCase):
    def test_demo_revises_only_the_observed_offer(self):
        from .example import demo
        first, audit, second = demo()
        self.assertEqual((first["suggestion"], second["suggestion"]), (5, 3))
        self.assertEqual([r["status"] for r in audit["scores"]], ["invalidated_condition", "observed"])
        self.assertEqual(first["rows"][0]["predictions"], second["rows"][0]["predictions"])
        self.assertEqual(second["rows"][1]["values"]["accept"], 1.25)

    def test_finite_weights_and_missing_are_distinct(self):
        self.assertEqual(distribution((1, 2), lambda _: 1e308), {1: 0.5, 2: 0.5})
        self.assertEqual(distribution((0, 1), lambda x: x), {0: 0., 1: 1.})
        self.assertIsNone(distribution((1, 2), lambda _: 0))
        self.assertIsNone(distribution((1, 2), lambda x: 2 if x == 1 else None))
        for x in (-1, True, float("nan"), float("inf"), "2"):
            with self.assertRaises(ValueError):
                distribution((1, 2), lambda _: x)
        with self.assertRaises(ValueError):
            distribution(("a", "a"), lambda _: 1)

    def test_ties_unknown_and_negative(self):
        records = [{"values": {"score": v}} for v in (None, -7, -2, -2, 0)]
        out = ranked(records, "score")
        self.assertEqual([r["rank"] for r in out], [None, 3, 2, 2, 1])
        self.assertNotIn("rank", records[0])

    def test_final_choice_can_override_the_program(self):
        e = Episode(Offer, [BID], rank_by="accept")
        r = e.preview(Request("a", {}, [1, 5]), [1, 5])
        self.assertEqual(r["suggestion"], 5)
        self.assertEqual([v["rank"] for v in r["rows"]], [2, 1])
        self.assertEqual(e.log.history(), ())
        e.submit("a", 1)
        e.receipt("a", 1)
        e.observe("event", {"reply": 1}, {("a", "accept"): 1})
        record = e.audit("a")
        self.assertEqual((record["advice"], record["applied"]), (5, 1))
        self.assertEqual([s["status"] for s in record["scores"]], ["observed", "invalidated_condition"])
        self.assertAlmostEqual(record["scores"][0]["loss"], .81)

    def test_prediction_fallback_and_replayed_versions(self):
        class Always(Offer):
            def predict(self, c, field, given):
                return {0: 0., 1: 1.}

            def weight(self, *args):
                raise AssertionError("must use the direct distribution")
        seat = Episode(Offer, [BID], rank_by="accept")
        seat.preview(Request("a", {}, [1, 5]), [1, 5])
        seat.submit("a", 1)
        seat.receipt("a", 1)
        seat.observe("e", {}, {("a", "accept"): 1})
        seat.test_version("certain", Always)
        self.assertEqual(seat.compare("initial", "certain", "accept")["paired"], 1)
        self.assertEqual(seat.active, "initial")
        seat.activate("certain")
        self.assertEqual(seat.preview(Request("b", {}, [1, 5]), [1, 5])["suggestion"], 1)

    def test_shared_forecast_with_unrelated_field(self):
        class HideSeek(Program):
            def weight(self, c, action, outcome):
                assert action is None
                c.view.pop("last")
                return 3 if outcome == 0 else 1

            def value(self, c, field, action, outcome):
                return float(action == outcome)

        seat = Episode(HideSeek, [SIDE, BID], rank_by="side")
        view = {"last": 0}
        report = seat.preview(Request("r", view, [0, 1]), [1, 0])
        self.assertEqual(view, {"last": 0})
        self.assertEqual(len(report["forecasts"]), 1)
        self.assertIsNone(report["rows"][0]["predictions"]["accept"])
        self.assertEqual([r["rank"] for r in report["rows"]], [2, 1])

    def test_unknown_and_unanswered_actions(self):
        seat = Episode(Program, [BID], rank_by="accept")
        report = seat.preview(Request("a", {}, [1, 5]), [1, 5])
        self.assertTrue(all(row["rank"] is None for row in report["rows"]))
        self.assertIsNone(report["suggestion"])
        self.assertFalse(seat.preview(Request("a", {}, []), direct=True)["rows"])
        with self.assertRaises(ValueError):
            Episode(Program, [BID], rank_by="cost")
        with self.assertRaises(ValueError):
            Episode(Program, [Question("x","world","next")], rank_by="x")


if __name__ == "__main__":
    unittest.main()
