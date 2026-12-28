"""Standard library only. Executed both in the repository and after unpacking."""
import ast
import json
import unittest
from types import SimpleNamespace
from . import example, fallback
from .workflow import assemble


class WorkflowExample(unittest.TestCase):
    def test_known_policy(self):
        self.assertEqual(example.check(),[(5,5),(3,3)])

    def test_draft_available_to_translator_and_reviewer(self):
        translation,review=example.prompts()
        for request in (translation,review):
            self.assertEqual([m["role"] for m in request],["system","user"])
            self.assertIn("def choose(",request[1]["content"])
        self.assertIn("def weight(",translation[1]["content"])
        self.assertIn('"reply":"no"',review[1]["content"])
        self.assertNotIn('"reply":"no"',translation[1]["content"])

    def test_assembly(self):
        source=assemble("def weight(self,c,a,y): return 1",
                        "def value(self,c,f,a,y): return a","def suggest(self,c,rows): return None")
        cls=ast.parse(source).body[0]
        self.assertEqual([m.name for m in cls.body],["weight","value","suggest"])

    def test_optional_fallback(self):
        # Verify the generated text separately from the trusted offline demonstration.
        source = "def fallback(self, c, rows):\n    return min(r['action'] for r in rows)\n"
        def reply(key, turn, trial, messages):
            self.assertIn(fallback.STARTER, messages[1]["content"])
            return json.dumps({"variants": [source]})
        self.assertEqual(fallback.generate(reply, "Negotiate an offer.", "No clear best offer."), source)
        rows = [{"action": 6}, {"action": 3}]
        c = SimpleNamespace(view={"offers": [1, 6, 3]})
        self.assertEqual(fallback.choose(lambda c, rs: min(r["action"] for r in rs), c, rows), 3)
        with self.assertRaises(ValueError):
            fallback.choose(lambda c, rs: 1, c, rows)


if __name__=="__main__":
    unittest.main()
