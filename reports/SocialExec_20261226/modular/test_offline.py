"""Regression checks for the experimental harness. No account, Docker or inference."""
import ast
import unittest

from .generate import ARMS, CALLS, HERE, PARTS, SEEDS, extract, gateway, messages, method_list
from .run import extra, panel
from .swap import hybrids, methods, team_copies
from .transfer import variants
from .transfer_ties import aligned


class TestPilot(unittest.TestCase):
    def test_budgets_and_prompt_boundaries(self):
        import json
        self.assertEqual(len(set(CALLS)), 9)
        for arm in ARMS:
            keys = [k for k in CALLS if k.startswith(arm + "/")]
            self.assertEqual(len(keys), 3)
            for key in keys:
                body = gateway.wire(messages(key), 0)
                self.assertEqual(json.loads(body)["max_tokens"], 8192)
                for token in ("H013", "H22", "p80", "deck_seed", "van_den_bergh", "partner_type", "truth"):
                    self.assertNotIn(token, body)

    def test_new_decks_are_balanced(self):
        original = panel()
        cases = extra(original)
        self.assertEqual(len(cases), 24)
        self.assertEqual({j.data.env_seed for j in cases.values()}, set(SEEDS))
        self.assertEqual(len({j.data.pair_key for j in cases.values()}), 24)
        for seed in SEEDS:
            pair = [j for j in cases.values() if j.data.env_seed == seed]
            self.assertEqual({j.data.evaluated_seat for j in pair}, {"P0", "P1"})
            self.assertEqual(len({j.data.opening_sha256 for j in pair}), 1)

    def test_missing_variant_is_not_repaired(self):
        bad='{"variants":["def weight(self, c, action, outcome): return 0"]}'
        with self.assertRaises((ValueError, RuntimeError)):
            extract("split/weight", bad, 0)

    def test_inert_parsing_rejects_unexpected_structure(self):
        for snippet in ("import os", "def choose(self, c, actions): return open('bad')",
                        "def choose(self, c): pass", "def weight(self,c,a,o): return 0"):
            with self.assertRaises((ValueError, RuntimeError)):
                method_list(snippet, ("choose",))

    def test_swap_keeps_untouched_methods(self):
        def stub(number):
            return ("class Candidate(Program):\n"
                    f"    def weight(self,c,a,y):\n        return {number}\n"
                    f"    def value(self,c,f,a,y):\n        return {number}\n"
                    f"    def suggest(self,c,rows):\n        return rows[{number}]\n")
        for field, source in hybrids(stub(0),stub(1)).items():
            self.assertEqual(len(ast.parse(source).body), 1)
            for name in PARTS:
                self.assertEqual(methods(source)[name],methods(stub(int(name==field)))[name])

    def test_all_eight_combinations_and_copy_count_edits(self):
        # Parse the selected sources as data only. No generated code runs on the host.
        programs = {arm: (HERE / (arm + ".py.txt")).read_text(encoding="utf8")
                    for arm in ("split", "joint")}
        a, b = programs["split"], programs["joint"]
        variants = [a, b, *hybrids(a, b).values(), *hybrids(b, a).values()]
        def signature(code):
            parts = methods(code)
            return tuple(parts[k] for k in PARTS)
        self.assertEqual(len(set(map(signature, variants))), 8)
        for arm, code in team_copies(programs).items():
            before, after = methods(programs[arm]), methods(code)
            self.assertEqual([name for name in PARTS if before[name] != after[name]], ["value"])

    def test_transfer_does_not_smuggle_in_choose(self):
        # Each transplant uses the original template, with no override of compare or predict.
        programs = {arm: (HERE / (arm + ".py.txt")).read_text(encoding="utf8")
                    for arm in ("split", "joint")}
        translations = variants(programs)
        source = {**programs, "port": translations["port"]}
        expected = {
            "port": ("port", "port", "port"),
            "possible": ("joint", "port", "port"),
            "copies": ("split", "port", "port"),
            "only_value": ("split", "port", "split"),
            "only_tie": ("split", "split", "port"),
        }
        self.assertEqual(set(translations), set(expected))
        for name, code in translations.items():
            self.assertEqual(set(methods(code)), set(PARTS))
            for part, origin in zip(PARTS, expected[name], strict=True):
                self.assertEqual(methods(code)[part], methods(source[origin])[part])

    def test_legacy_averaging_is_only_a_tie_break(self):
        port = (HERE / "free_as_template.py.txt").read_text(encoding="utf8")
        original, legacy = methods(port), methods(aligned(port))
        self.assertEqual([p for p in PARTS if original[p] != legacy[p]], ["suggest"])
        # The original averages five losses at the end. A weighted sum rounds earlier.
        self.assertLess(24.0 / 5, 24.0 * (1.0 / 5))


if __name__=="__main__":
    unittest.main()
