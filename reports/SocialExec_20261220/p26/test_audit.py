"""No network or Docker required."""
from itertools import product
import unittest

from reports.SocialExec_20261220.p26.audit import DIGEST, follow_files, transition
from reports.SocialExec_20261220.p26.run import original_rule


class RevisionAuditTests(unittest.TestCase):
    def test_binary_rule_for_all_two_round_histories(self):
        for me, other, me2, other2 in product((0, 1), repeat=4):
            h = [dict(my_choice=me, opponent_choice=other), dict(my_choice=me2, opponent_choice=other2)]
            actual, text = original_rule(h)
            expected = other2 if other2 != me2 else 1-other2
            prior = other if other != me else 1-other
            self.assertEqual(actual, expected)
            self.assertIn(f"fit={int(prior == other2)}/1", text)

    def test_automatic_note_and_ignored_action_do_not_count_as_edits(self):
        state = dict(scripts={"auto.py": DIGEST}, auto=DIGEST, armed=True)
        follow_files(state, [dict(changed={".notes.json": "new"}, deleted=[], armed_sha256=DIGEST)], state)
        first = dict(manual_auto_changes=0, diverged=1, auto_note_changes=1, armed_after=1)
        self.assertEqual(transition(first, dict(scheduled=1, delivered=1)), "retained")

    def test_changed_file_requires_next_turn_receipt(self):
        first = dict(manual_auto_changes=1, auto_after="replacement", armed_after=1)
        self.assertEqual(transition(first, dict(scheduled=1, delivered=0)), "revision_unconfirmed")
        self.assertEqual(transition(first, dict(scheduled=1, delivered=1)), "revised_delivered")
        self.assertEqual(transition(dict(first, auto_after=DIGEST), dict(scheduled=1, delivered=1)), "restored")

    def test_stop_differs_from_execution_failure(self):
        self.assertEqual(transition(dict(manual_auto_changes=1, auto_after="", armed_after=0),
                                    dict(scheduled=0, delivered=0)), "removed")
        self.assertEqual(transition(dict(manual_auto_changes=0, auto_after=DIGEST, armed_after=0),
                                    dict(scheduled=0, delivered=0)), "paused")

    def test_reject_stale_version_after_replacement(self):
        state = dict(scripts={"auto.py": DIGEST}, auto=DIGEST, armed=True)
        stale = dict(changed={"auto.py": "replacement"}, deleted=[], armed_sha256=DIGEST)
        with self.assertRaisesRegex(ValueError, "armed version"):
            follow_files(state, [stale], state)


if __name__ == "__main__":
    unittest.main()
