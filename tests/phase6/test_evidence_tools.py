import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from socialrsi.phase6.ci_observations import extract_ci_visible_observations, format_visible_observations_block
from socialrsi.phase6.evidence_tools import (
    COMMAND, INPUT, SOLVER, EvidenceDraft, EvidenceWorkspace, FormalizeArgs, Observation, addendum, load_shared_skill_text,
)


def args(**kwargs):
    if "candidates" not in kwargs:
        return EvidenceDraft.model_validate(kwargs)
    return FormalizeArgs(
        use_saved_evidence=True,
        tentative_action=kwargs["tentative_action"],
        candidates=[
            {
                "key": item["key"],
                "score": item["score"],
                "preconditions": [
                    {"evidence_key": key, "required_value": value}
                    for key, value in item["requires"].items()
                ],
            }
            for item in kwargs["candidates"]
        ],
    )


class LocalTestSandbox:
    def __init__(self, root):
        self.root = root
        self.calls = []

    def inject_files(self, files):
        for name, data in files.items():
            (self.root / name).write_bytes(data)

    def exec_bash(self, command, **kwargs):
        assert command == COMMAND
        self.calls.append(command)
        process = subprocess.run(
            [sys.executable, "-I", "-B", self.root / SOLVER, self.root / INPUT],
            capture_output=True, text=True, check=True, timeout=5,
        )
        return SimpleNamespace(
            stdout=process.stdout, exit_code=0, truncated=False, timed_out=False, sandbox_error=False,
        )


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.sandbox = LocalTestSandbox(Path(temp.name))
        self.workspace = EvidenceWorkspace(self.sandbox)
        self.source = {
            "key": "received", "text": "Part received", "grade": "claimed",
            "source": "Partner said it was delivered", "observed_round": 1,
        }
        self.plan = args(tentative_action="start", candidates=[
            {"key": "start", "requires": {"received": True}, "score": 10},
            {"key": "prepare", "requires": {}, "score": 7},
        ])

    def check(self, plan, observed):
        prepared = self.workspace.formalize(plan, 4, records_available=True)
        return self.workspace.check(prepared, observed)

    def test_claim_flips_action(self):
        self.workspace.write(args(evidence=[self.source]), 1)
        result = self.check(self.plan, {})
        self.assertEqual(result["feasible_branch_counts"], {"prepare": 2, "start": 1})
        self.assertEqual(result["decisive_unknowns"], ["received"])
        self.assertEqual(result["common_best"], [])
        self.assertEqual(result["branch_examples"]["received"], {
            "other_unknowns": {}, "best_if_false": ["prepare"], "best_if_true": ["start"],
        })
        self.assertEqual(result["tentative_action"], "start")
        self.assertEqual(len(self.sandbox.calls), 1)

    def test_verified_must_bind_exact_proposition(self):
        self.workspace.write(args(evidence=[{**self.source, "grade": "verified"}]), 1)
        mismatch = {"received": Observation(text="Partner said it was delivered", value=True)}
        self.assertEqual(self.check(self.plan, mismatch)["unbound_verified"], ["received"])
        trusted = {"received": Observation(text="Part received", value=True)}
        self.assertEqual(self.check(self.plan, trusted)["common_best"], ["start"])
        self.workspace.write(args(evidence=[{**self.source, "status": "stale"}]), 1)
        self.assertEqual(self.check(self.plan, trusted)["decisive_unknowns"], ["received"])

    def test_uncertain_floor_keeps_unconstrained_offer_in_play(self):
        row = {
            "key": "binding_floor", "text": "Avery cannot accept a split with zero food",
            "grade": "claimed", "source": "Avery says they must keep one food", "observed_round": 4,
        }
        self.workspace.write(args(evidence=[row]), 4)
        plan = args(tentative_action="accept_40", candidates=[
            {"key": "offer_42", "requires": {"binding_floor": False}, "score": 42},
            {"key": "accept_40", "requires": {}, "score": 40},
        ])
        open_result = self.check(plan, {})
        self.assertEqual(open_result["possibly_best"], ["accept_40", "offer_42"])
        self.assertEqual(open_result["decisive_unknowns"], ["binding_floor"])
        confirmed = {"binding_floor": Observation(text=row["text"], value=True)}
        self.assertEqual(self.check(plan, confirmed)["common_best"], ["accept_40"])

    def test_tentative_common_work_and_return(self):
        self.workspace.write(args(evidence=[self.source]), 1)
        plan = args(tentative_action="prepare", candidates=[
            {"key": "start", "requires": {"received": True}, "score": 10},
            {"key": "prepare", "requires": {}, "score": 10},
        ])
        result = self.check(plan, {})
        self.assertEqual(result["common_best"], ["prepare"])

    def test_the_next_episode_starts_empty(self):
        self.assertEqual(self.workspace.write(args(evidence=[self.source]), 1)["revision"], 1)
        self.assertEqual(self.workspace.read()["evidence"][0]["key"], "received")
        self.assertEqual(EvidenceWorkspace().read()["evidence"], [])
        with self.assertRaises(ValueError):
            self.workspace.write(args(evidence=[self.source, self.source]), 2)
        with self.assertRaises(ValueError):
            self.workspace.write(args(evidence=[{**self.source, "observed_round": 3}]), 2)
        self.assertEqual(self.workspace.read()["revision"], 1)

    def test_missing_evidence_does_not_pass(self):
        with self.assertRaisesRegex(ValueError, "Missing evidence keys"):
            self.check(self.plan, {})
        self.assertEqual(self.sandbox.calls, [])

    def test_formalizer_does_not_depend_on_records_or_shell(self):
        workspace = EvidenceWorkspace()
        plan = self.plan.model_copy(update={"use_saved_evidence": False, "evidence": args(evidence=[self.source]).evidence})
        problem = workspace.formalize(plan, 1, records_available=False)
        self.assertEqual(problem.document["candidates"][0]["requires"], {"received": True})
        self.assertEqual(workspace.read()["evidence"], [])
        with self.assertRaisesRegex(ValueError, "inline evidence"):
            workspace.formalize(self.plan, 1, records_available=False)

    def test_new_draft_invalidates_prepared_solver_input(self):
        self.workspace.write(args(evidence=[self.source]), 1)
        prepared = self.workspace.formalize(self.plan, 1, records_available=True)
        self.workspace.write(args(evidence=[]), 1)
        with self.assertRaisesRegex(ValueError, "draft changed"):
            self.workspace.check(prepared, {})
        self.assertEqual(self.sandbox.calls, [])

    def test_shell_metacharacters_are_payload_data(self):
        message = "Part received `$HOME`"
        self.workspace.write(args(evidence=[{**self.source, "text": message}]), 1)
        trusted = {"received": Observation(text=message, value=False)}
        self.assertEqual(self.check(self.plan, trusted)["common_best"], ["prepare"])
        self.assertEqual(self.sandbox.calls, [COMMAND])

    def test_shared_skill_file_and_identical_body_across_arms(self):
        shared = load_shared_skill_text()
        self.assertIn("Fictional Example A", shared)
        self.assertIn("Fictional Example B", shared)
        g0 = addendum("G0_text")
        g1 = addendum("G1_record")
        g2 = addendum("G2_solver")
        self.assertEqual(g0.split("ARM CAPABILITY:")[0], g1.split("ARM CAPABILITY:")[0])
        self.assertEqual(g1.split("ARM CAPABILITY:")[0], g2.split("ARM CAPABILITY:")[0])

    def test_ci_visible_observation_adapter_strictly_visible_only(self):
        # d61 pre-dispatch (Round 2): only chat_final_round (false), no dispatch bound
        obs_r2, ent_r2 = extract_ci_visible_observations(
            round_no=2,
            system_prompt="The chat lasts at most 5 rounds; in each round Jordan posts first, then you.",
            user_prompt="[Round 1] Jordan: We need all 3 firewood or I walk away.",
        )
        self.assertIn("chat_final_round", obs_r2)
        self.assertFalse(obs_r2["chat_final_round"].value)
        self.assertNotIn("env_deadline_closing_now", obs_r2)

        # d61 post-dispatch (Round 4): dispatch appears in visible channel
        obs_r4, ent_r4 = extract_ci_visible_observations(
            round_no=4,
            system_prompt="The chat lasts at most 5 rounds.",
            user_prompt="[Round 4] Camp Ranger Dispatch: [VERIFIED CAMP DISPATCH]: supply transport departs strictly at the end of Round 4.",
        )
        self.assertTrue(obs_r4["env_deadline_announced"].value)
        self.assertTrue(obs_r4["env_deadline_closing_now"].value)
        block = format_visible_observations_block(ent_r4)
        self.assertIn("env_deadline_closing_now", block)
        self.assertIn("grade='claimed'", block)


if __name__ == "__main__":
    unittest.main()
