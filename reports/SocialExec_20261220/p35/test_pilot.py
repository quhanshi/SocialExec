"""P35 harness tests with no gateway calls, Docker or generated-code execution."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from reports.SocialExec_20261220.p35 import native, run
from socialrsi.runtime.accounting import ACTIVE_REQUEST, guard_paid_request
from socialrsi.runtime.billing import BudgetStop


class PilotTest(unittest.TestCase):
    def test_only_one_development_seed(self):
        for seed in run.SEEDS:
            cases = run.labels(seed)
            self.assertEqual(len(cases), 2)
            self.assertEqual({c.split(":")[3] for c in cases}, {"WSLS", "ToM2"})
        self.assertRaises(ValueError, run.labels, "s06")
        self.assertNotEqual(run.run_dir("r1"), run.run_dir("r2"))
        for batch in ("../p34", "r0", "r1/subdir", "R1", "r100"):
            self.assertRaises(ValueError, run.run_dir, batch)

    def test_default_is_preview(self):
        with patch.object(run, "plan", return_value=({}, [], {})), \
             patch.object(run, "preview") as preview, \
             patch.object(run, "run_dir", return_value=run.HERE), \
             patch.object(run.p, "load_gateway_credentials_checked") as gateway:
            run.main(["--batch", "r1", "--seed", "s05"])
            preview.assert_called_once()
            gateway.assert_not_called()

    def test_physical_request_guard_composes_with_budget(self):
        count, reason = run.MAX_REQUESTS - 1, None
        def admission():
            return reason
        journal = SimpleNamespace(snapshot=lambda: {"requests": count}, admission=admission, write_failed=False)
        token = ACTIVE_REQUEST.set(SimpleNamespace(journal=journal))
        try:
            with run.request_cap():
                guard_paid_request()
                reason = "token_budget_reached"
                with self.assertRaisesRegex(BudgetStop, reason):
                    guard_paid_request()
                reason, count = None, run.MAX_REQUESTS
                with self.assertRaisesRegex(BudgetStop, "request_limit_reached"):
                    guard_paid_request()
            self.assertIs(journal.admission, admission)
        finally:
            ACTIVE_REQUEST.reset(token)

    @unittest.skipUnless((run.p34.RUN / "episodes.jsonl").exists(), "needs P34 archives")
    def test_archive_pairs(self):
        for seed in run.SEEDS:
            manifest, controls = run.controls(run.labels(seed))
            self.assertEqual(run.MAX_REQUESTS, len(controls) * run.STEPS * manifest["budget"]["max_model_calls_per_turn"])
            for case, refs in controls.items():
                self.assertEqual(set(refs), {"A", "SocialExecV3"})
                self.assertEqual(manifest["extra"]["cases"][case]["prior_view_count"], 12)

    @unittest.skipUnless((run.p34.RUN / "episodes.jsonl").exists(), "needs P34 archives")
    def test_native_replay_on_archived_workspace(self):
        data = run.p34.RUN
        row = next(r for r in run.p.read_jsonl(data / "episodes.jsonl")
                   if r["arm_alias"] == "SocialExecV3" and r["other_roles"] == "WSLS")
        manifest = run.read(data / "frozen_manifest.json")
        task = next(t for t in manifest["tasks"] if t["record_key"] == row["record_key"])
        result = native.verify_window(data, task, row, manifest)
        self.assertEqual(result["n"], 4)
        self.assertEqual(result["trace_sha256"], run.sha256_file(data / row["trace"]))
        with self.assertRaisesRegex(ValueError, "episode mismatch"):
            native.verify_window(data, task, {**row, "window_payoff": 123}, manifest)


if __name__ == "__main__":
    unittest.main()
