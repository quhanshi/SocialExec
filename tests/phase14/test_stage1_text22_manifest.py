"""Stage 1 reuses the frozen Phase 14 condition and seed matrix."""

from collections import Counter
import hashlib
import json
from pathlib import Path

import pytest

from socialrsi.env import ModelCredentials
from socialrsi.phase14 import runner
from socialrsi.phase14.config import load_skill_for_family
from socialrsi.phase14.scheduler import FatalQuotaOrAuthError


ROOT_DIR = Path(__file__).resolve().parents[2]
FROZEN_R3 = ROOT_DIR / "docs/archive/phase14" / "runs" / "p14_r3" / "frozen_manifest.json"


def test_stage1_manifest_selects_same_22_blocks_and_preserves_historical_keys() -> None:
    source = runner.load_phase14_manifest(FROZEN_R3)
    historical = runner.expand_stage_tasks(source)
    live_default = runner.expand_stage_tasks(runner.load_phase14_manifest())
    historical_keys = {task.record_key for task in historical}
    assert len(historical) == len(historical_keys) == 88
    assert historical_keys == {task.record_key for task in live_default}
    assert historical_keys == {
        record["record_key"]
        for line in FROZEN_R3.with_name("episodes.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
        for record in [json.loads(line)]
        if record.get("error") is None
    }

    manifest = runner.load_phase14_manifest(runner.STAGE1_MANIFEST_PATH)
    assert manifest["derived_from"] == {
        "path": "phase14/runs/p14_r3/frozen_manifest.json",
        "manifest_version": source["manifest_version"],
        "sha256": "621183228c0ce21cd7b03768ed5178aafbecaa057453acb9eaa5d3087b94cee1",
    }
    assert hashlib.sha256(FROZEN_R3.read_bytes()).hexdigest() == manifest["derived_from"]["sha256"]
    for name in ("conditions", "skills", "model", "reasoning_effort", "partner_config", "judge_config", "budgets"):
        assert manifest[name] == source[name]
    for family, fingerprint in manifest["skills"].items():
        path, _, digest = load_skill_for_family(family)
        assert fingerprint == {"path": path, "sha256": digest}
    assert manifest["max_run_usd"] == 12.0

    # Unconfigured G0_text is rejected unless the original text-control contract is explicitly supplied
    with pytest.raises(ValueError, match="Unconfigured Phase 14 arms"):
        runner.expand_stage_tasks(manifest)

    configured = {
        **manifest,
        "text_control_arm": "G0_text",
        "text_control_interface_note": "Frozen Stage 1 text-control interface note (no tools).",
    }
    tasks = runner.expand_stage_tasks(configured)
    assert tasks == runner.expand_stage_tasks(configured, stage="stage1_text22")
    assert len(tasks) == len({task.record_key for task in tasks}) == 22
    assert manifest["arms"] == ["G0_text"]
    assert {task.arm for task in tasks} == {"G0_text"}
    assert all(task.record_key not in historical_keys for task in tasks)
    assert [(task.condition_id, task.seed) for task in tasks] == [
        (task.condition_id, task.seed) for task in historical if task.arm == "B_notes"
    ]
    assert Counter(task.analysis_group for task in tasks) == {
        "transfer_info": 6, "transfer_team": 6, "old_hard_s2": 8, "check_cond": 2
    }


def test_stage1_preview_and_model_roles_need_no_docker_or_credentials(monkeypatch, tmp_path: Path) -> None:
    def unexpected(*args, **kwargs):
        pytest.fail("Stage 1 preview accessed Docker or credentials")

    monkeypatch.setattr(runner, "check_docker_sandbox_ready", unexpected)
    monkeypatch.setattr(runner, "load_credentials", unexpected)
    manifest = {
        **runner.load_phase14_manifest(runner.STAGE1_MANIFEST_PATH),
        "text_control_arm": "G0_text",
        "text_control_interface_note": "Frozen Stage 1 text-control interface note (no tools).",
    }
    preview = runner.build_preview_and_budget(manifest)
    assert preview["stage"] == "stage1_text22"
    assert preview["by_arm_counts"] == {"G0_text": 22}
    assert preview["docker_sandbox_status"]["required"] is False
    assert preview["budget_cap_usd"] == 12.0

    creds = ModelCredentials(base_url="http://localhost:1/v1", api_key="offline", model="ignored")
    with monkeypatch.context() as env:
        for name in (
            "SOCIALRSI_API_KEY", "HARNESS_USAGE_LOG", "HARNESS_BUDGET_USD", "HARNESS_THINKING_HEADROOM",
            "HARNESS_EMPTY_RETRY_TOKENS", "HARNESS_JUDGE_MODEL", "HARNESS_SECOND_RATER",
            "HARNESS_TIEBREAK_RATER", "HARNESS_OPENAI_COMPAT",
        ):
            env.setenv(name, "")
        env.setattr(runner, "_normalize_proxy_env", lambda: None)
        env.setattr(runner, "ensure_ci_on_path", lambda _: ROOT_DIR)
        runner.setup_phase14_ci_env(
            usage_log=tmp_path / "ci_usage.jsonl", creds=creds, manifest=manifest, max_budget_usd=12
        )
        compat = json.loads(runner.os.environ["HARNESS_OPENAI_COMPAT"])
        assert runner.os.environ["HARNESS_BUDGET_USD"] == "12"
        assert {alias: (cfg["model"], cfg["extra"]["reasoning_effort"]) for alias, cfg in compat.items()} == {
            alias: ("deepseek-v4.1-flash-1017", "low")
            for alias in ("deepseek-v4.1-flash-1017", "p14-partner", "p14-judge")
        }


def test_run_budget_reserves_from_prior_spend_and_tracks_request_cost() -> None:
    meter = runner._Stage1RequestBudget(cap=12.0, spent=10.0)
    meter.reserve(1.0)
    meter.settle(1.0, 0.55)
    assert meter.spent == pytest.approx(10.55)
    with pytest.raises(FatalQuotaOrAuthError, match="Stage 1 budget exceeded"):
        meter.reserve(1.5)
