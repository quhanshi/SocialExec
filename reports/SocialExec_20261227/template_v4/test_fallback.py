"""Offline fixtures. Source returned by a generator is never run on the host."""
import ast
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from . import fallback, local, study
from reports.SocialExec_20261226.factorial.fallback import guarded_source


LAST = "def fallback(self, c, rows):\n    return rows[-1]['action']\n"
FIRST = LAST.replace("[-1]", "[0]")


class Fallback(unittest.TestCase):
    def test_visible_task_and_one_generation(self):
        ask = Mock(return_value=json.dumps({"variants": [LAST]}))
        self.assertEqual(local.generate_fallback(ask), LAST)
        ask.assert_called_once()
        key, turn, trial, messages = ask.call_args.args
        self.assertEqual((key, turn, trial), ("build/fallback/A", 1, 0))
        prompt = messages[-1]["content"]
        self.assertIn(fallback.STARTER, prompt)
        self.assertIn("choose_fallback(self.fallback, c, remaining)", prompt)
        for private in ("return rows[0]", "return lm[0]", "deck_seed", "V001", "iggi",
                        "score=18", "H22", "if row['action']['action_type'] in"):
            self.assertNotIn(private, prompt)
        generic = fallback.messages("Negotiate a price.", "def suggest(): pass")[-1]["content"]
        for word in ("REVEAL", "DISCARD", "partner_hand", "Hanabi"):
            self.assertNotIn(word, generic)

    def test_only_one_method_can_be_installed(self):
        for reply in ([], {}, {"variants": []}, {"variants": [FIRST, LAST]},
                      {"variants": [FIRST], "other": 0}):
            with self.assertRaises(ValueError):
                local.generate_fallback(Mock(return_value=json.dumps(reply)))
        for source in (fallback.STARTER, LAST + FIRST, LAST.replace("fallback", "suggest"),
                       "def fallback(self, c, rows): return None",
                       LAST.replace("rows):", "rows=None):"), "@classmethod\n" + LAST,
                       LAST.replace("return", "import sys\n    return"),
                       LAST.replace("rows[-1]['action']", "open('file')"),
                       LAST.replace("rows[-1]['action']", "self.suggest(c, rows)")):
            with self.subTest(source=source), self.assertRaises(ValueError):
                fallback.method(source)

    def test_choice_respects_the_reduced_set(self):
        context = SimpleNamespace(view={"offers": [2, 3, 4]})
        rows = [{"action": {"price": 3}}, {"action": {"price": 4}}]
        self.assertEqual(fallback.choose(lambda c, r: r[-1]["action"], context, rows), {"price": 4})
        with self.assertRaises(ValueError):
            fallback.choose(lambda c, r: {"price": 2}, context, rows)

        def rewrite(c, r):
            c.view.clear()
            r[0]["action"]["price"] = 2
            return r[0]["action"]

        with self.assertRaises(ValueError):
            fallback.choose(rewrite, context, rows)
        self.assertEqual(rows[0]["action"]["price"], 3)
        self.assertEqual(context.view["offers"], [2, 3, 4])
        with self.assertRaises(ValueError):
            fallback.choose(lambda c, r: None, context, rows)
        unused = Mock()
        with self.assertRaises(ValueError):
            fallback.choose(unused, context, [])
        unused.assert_not_called()

    def test_disabled_is_byte_identical_and_candidate_is_untouched(self):
        task = study.cases()["V001"].data
        for reviewed in (False, True):
            old = local.initial_files(task, reviewed=reviewed)
            candidate = local.HERE / ("selected.py.txt" if reviewed else "translated.py.txt")
            self.assertEqual(old, local.files(task, guarded_source(local.BASE.read_text(encoding="utf8")),
                                             "split", candidate.read_text(encoding="utf8")))
            new = local.initial_files(task, reviewed=reviewed, fallback=LAST)
            self.assertEqual({k for k in new if new[k] != old.get(k)}, {"generated.py", "fallback_hook.py"})
            self.assertNotIn(b"return rows[0]", new["generated.py"])
            cls = ast.parse(new["generated.py"]).body[-1]
            self.assertEqual([f.name for f in cls.body].count("fallback"), 1)


if __name__ == "__main__":
    unittest.main()
