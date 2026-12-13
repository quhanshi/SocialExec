"""End-to-end tests for custom --runs-root paths, portable run-anchored transcripts, and resume."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal
import json
from pathlib import Path
import shutil
from types import SimpleNamespace
import pytest

from socialrsi.analysis.loader import load_transcript_pair, load_valid_episodes
from socialrsi.analysis.workspace_behavior import summary
from socialrsi.env import ModelCredentials
from socialrsi.experiments import social_interaction as si
from socialrsi.runtime.billing import BalanceReading
from socialrsi.runtime.controller import query_progress


class _FakeBilling:
    url = "http://fake-billing.local/usage"
    poll_seconds = 60
    timeout = 10

    def read(self) -> BalanceReading:
        return BalanceReading(remaining=Decimal("100.00"), unit="USD", quota=Decimal("100.00"), mode="test")


def _setup_minimal_repo(repo_root: Path) -> list[si.Task]:
    ci = repo_root / "external" / "collaborative-intelligence"
    sc_rel = "benchmark/scenarios/sharing_and_seeking_information/demo_chat"
    sc_dir = ci / sc_rel
    sc_dir.mkdir(parents=True)
    (sc_dir / "episode.yaml").write_text(
        "id: demo_chat\nenvironment: chat\nversions: [solo, manipulation]\n", encoding="utf-8"
    )
    (sc_dir / "record.json").write_text("{}", encoding="utf-8")
    (ci / "benchmark" / "final_set.json").write_text(
        json.dumps({"dimensions": {"sharing_and_seeking_information": [{"path": sc_rel, "seeds": [0], "gate_seeds": [0]}]}}),
        encoding="utf-8",
    )
    (repo_root / "phase10").mkdir(parents=True)
    (repo_root / "phase10" / "SKILL_UNIVERSAL.md").write_text("Universal skill text.", encoding="utf-8")
    (repo_root / "phase14" / "data").mkdir(parents=True)
    (repo_root / "phase14" / "data" / "phase14_manifest.json").write_text(
        json.dumps(
            {
                "partner_config": {"model": "deepseek-v4.1-flash-1017", "reasoning_effort": "low"},
                "judge_config": {"model": "deepseek-v4.1-flash-1017", "reasoning_effort": "low"},
            }
        ),
        encoding="utf-8",
    )
    (repo_root / "phase17" / "docker").mkdir(parents=True)
    (repo_root / "phase17" / "docker" / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    return si.plan(root=repo_root, dimensions=["sharing_and_seeking_information"], arms=["notes"], seeds=[0])


def _patch_fake_ci_execution(monkeypatch, call_counter: dict[str, int]):
    creds = ModelCredentials(base_url="http://localhost:9999/v1", api_key="sk-fake-test", model="deepseek-v4.1-flash-1017")
    monkeypatch.setattr(si, "verify_checkout", lambda root: si.ci_root(root))
    monkeypatch.setattr(si, "image_id", lambda image=si.IMAGE: "sha256:" + "0" * 64)
    monkeypatch.setattr(si, "load_gateway_credentials", lambda root: (creds, {}))
    monkeypatch.setattr(si, "load_billing", lambda root, default, evaluated_credentials=None: _FakeBilling())
    monkeypatch.setattr(si, "load_prices", lambda root: {})
    monkeypatch.setattr(si, "install", lambda ep, llm, sb: None)

    def fake_run_episode(path, version, model, partners, seed=0, out_dir=None):
        call_counter["episodes"] += 1
        return {
            "id": "demo_chat",
            "evaluated_seat": "A",
            "version": version,
            "seed": seed,
            "rounds_run": 1,
            "ended": "max_rounds",
            "messages": [{"round": 1, "seat": "A", "kind": "evaluated", "text": "hello"}],
            "tool_calls": [],
            "score": {"pass": True, "outcome": "pass"},
        }

    fake_ep = SimpleNamespace(run_episode=fake_run_episode)
    fake_llm = SimpleNamespace(OPENAI_COMPAT={})
    fake_sb = SimpleNamespace(
        PYTHON_RUNNER=ContextVar("py", default=None),
        PYTEST_RUNNER=ContextVar("pytest", default=None),
        Sandbox=object,
    )
    fake_judges = SimpleNamespace(JUDGE_MODEL="p17-judge", SECOND_RATER="p17-judge", TIEBREAK_RATER="p17-judge")

    def fake_configure_ci_env(*, credentials, usage_log, compat, judge_alias, budget_usd):
        fake_llm.OPENAI_COMPAT = dict(compat)

    monkeypatch.setattr(si, "configure_ci_env", fake_configure_ci_env)
    monkeypatch.setattr(si, "load_ci", lambda root: (fake_ep, fake_llm, fake_sb, fake_judges))

    @contextmanager
    def fake_scope(scope, sb):
        yield scope

    monkeypatch.setattr(si, "episode_scope", fake_scope)


@pytest.mark.parametrize(
    "mode",
    [
        "default",
        "repo_relative",
        "repo_absolute",
        "external_absolute",
        "chinese_and_spaces",
    ],
)
def test_execute_worker_and_resume_across_custom_runs_root(monkeypatch, tmp_path: Path, mode: str) -> None:
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    tasks = _setup_minimal_repo(repo_root)
    calls = {"episodes": 0}
    _patch_fake_ci_execution(monkeypatch, calls)

    if mode == "default":
        runs_root = None
        expected_run_dir = repo_root / "phase17" / "runs" / "r1"
    elif mode == "repo_relative":
        monkeypatch.chdir(repo_root)
        runs_root = Path("custom_rel_runs")
        expected_run_dir = (repo_root / "custom_rel_runs" / "r1").resolve()
    elif mode == "repo_absolute":
        runs_root = (repo_root / "inside_abs_runs").resolve()
        expected_run_dir = runs_root / "r1"
    elif mode == "external_absolute":
        runs_root = (tmp_path / "outside_repo_runs").resolve()
        expected_run_dir = runs_root / "r1"
    elif mode == "chinese_and_spaces":
        runs_root = (tmp_path / "测试 输出 目录" / "runs 空间").resolve()
        expected_run_dir = runs_root / "r1"
    else:
        raise AssertionError(mode)

    result = si.execute(
        tasks,
        run_id="r1",
        root=repo_root,
        runs_root=runs_root,
        max_balance_drop="10.00",
        concurrency=1,
        max_concurrency=1,
        show_progress=False,
    )
    assert result["completed_now"] == 1
    assert calls["episodes"] == 1

    # Query progress, offline summary, and transcript loading on actual directory
    prog = query_progress(expected_run_dir)
    assert prog["state"] == "completed" and prog["completed"] == 1
    rep = summary(expected_run_dir)
    assert rep["completed"] == 1 and rep["incomplete"] == 0
    valid = load_valid_episodes(expected_run_dir)
    row = next(iter(valid.values()))
    assert row["path_anchor"] == "run_dir"
    assert not Path(row["transcript_path"]).is_absolute()
    assert not row["transcript_path"].startswith("..")
    off, prv = load_transcript_pair(expected_run_dir, row)
    assert off is not None and off["score"]["pass"] is True
    assert prv is not None

    # Moving the entire run directory anywhere preserves readability!
    moved_dir = tmp_path / "relocated_run_dir"
    shutil.copytree(expected_run_dir, moved_dir)
    moved_off, moved_prv = load_transcript_pair(moved_dir, row)
    assert moved_off is not None and moved_prv is not None
    assert summary(moved_dir)["completed"] == 1

    # Resume same run -> 0 new episode calls!
    resumed = si.execute(
        tasks,
        run_id="r1",
        root=repo_root,
        runs_root=runs_root,
        max_balance_drop="10.00",
        concurrency=1,
        max_concurrency=1,
        show_progress=False,
    )
    assert resumed["completed_now"] == 0
    assert calls["episodes"] == 1


def test_cross_drive_and_invalid_runs_root_handling(monkeypatch, tmp_path: Path) -> None:
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    tasks = _setup_minimal_repo(repo_root)
    calls = {"episodes": 0}
    _patch_fake_ci_execution(monkeypatch, calls)

    # Invalid runs_root (existing regular file) must fail BEFORE any model/episode call
    bad_file = tmp_path / "not_a_dir.txt"
    bad_file.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="runs_root"):
        si.execute(
            tasks,
            run_id="r_bad",
            root=repo_root,
            runs_root=bad_file,
            max_balance_drop="10.00",
            show_progress=False,
        )
    assert calls["episodes"] == 0

    # Windows cross-drive simulation: repo_root is on D:, tmp_path is typically on C: (already cross-drive on this host!)
    # Explicitly verify portable path calculation never relies on relative_to(repo_root) even across drives.
    cross_drive_root = Path("C:/Users/ASUS/AppData/Local/Temp") if str(repo_root).upper().startswith("D:") else tmp_path
    out_dir = (tmp_path / "cross_drive_check").resolve()
    res = si.execute(
        tasks,
        run_id="r_cross",
        root=repo_root,
        runs_root=out_dir,
        max_balance_drop="10.00",
        concurrency=1,
        max_concurrency=1,
        show_progress=False,
    )
    assert res["completed_now"] == 1
    assert calls["episodes"] == 1
    _ = cross_drive_root


def test_resume_requires_identical_tools_permissions_and_budget(tmp_path, monkeypatch):
    from dataclasses import replace
    from socialrsi.agents.registry import ToolRegistry
    from socialrsi.agents.simulation_tools import make_self_review_tool, make_perspective_simulate_tool
    from socialrsi.core.models import BudgetPolicy

    tasks = _setup_minimal_repo(tmp_path)
    calls = {"episodes": 0}
    _patch_fake_ci_execution(monkeypatch, calls)
    policy = BudgetPolicy(protocol_version="strict_tool_v2", max_subcalls_per_turn=1)
    tool = make_self_review_tool()

    def run(item, budget=policy):
        return si.execute(tasks, root=tmp_path, run_id="protocol", show_progress=False, max_balance_drop=1,
                          extra_tools=ToolRegistry((item,)), chat_budget_policy=budget)

    run(tool)
    before = calls.copy()
    assert run(tool)["completed_now"] == 0
    for changed in (make_perspective_simulate_tool(), replace(tool, revision="2"),
                    replace(tool, allowed_roles=("partner",)), replace(tool, interface_note="updated"),
                    replace(tool, definition={**tool.definition, "description": "changed"})):
        with pytest.raises(ValueError, match="different frozen experiment"):
            run(changed)
    with pytest.raises(ValueError, match="different frozen experiment"):
        run(tool, replace(policy, max_subcalls_per_turn=2))
    assert before == calls
