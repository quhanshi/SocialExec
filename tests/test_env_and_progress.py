"""Unit tests for llm.toml credential loading, profile switching, progress reporting, and cross-model preview."""

from __future__ import annotations

import io
import json
from pathlib import Path
import time

import pytest

from socialrsi.env import ModelCredentials, load_credentials, load_gateway_credentials
from socialrsi.phase14 import runner as p14_runner
from socialrsi.phase14.scheduler import AdaptivePoolScheduler
from socialrsi.progress import BatchProgressReporter, format_duration


_CLEAR_CRED_ENVS = (
    "SOCIALRSI_BASE_URL",
    "SOCIALRSI_API_KEY",
    "SOCIALRSI_MODEL",
    "SOCIALRSI_LLM_CONFIG",
    "SOCIALRSI_LLM_PROFILE",
)


def _clear_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in _CLEAR_CRED_ENVS:
        monkeypatch.delenv(var, raising=False)


def test_load_credentials_default_and_normalization(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _clear_env(monkeypatch)
    (tmp_path / "llm.toml").write_text(
        '[default]\nbase_url = "https://api.example.com/"\napi_key = "sk-test-default"\nmodel = "deepseek-v4.1-flash-1017"\n',
        encoding="utf-8",
    )

    creds = load_credentials(tmp_path)
    assert creds.base_url == "https://api.example.com/v1"
    assert creds.api_key == "sk-test-default"
    assert creds.model == "deepseek-v4.1-flash-1017"

    raw = load_credentials(tmp_path, normalize_v1=False)
    assert raw.base_url == "https://api.example.com/"


def test_load_credentials_profile_switching_and_inheritance(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _clear_env(monkeypatch)
    (tmp_path / "llm.toml").write_text(
        '[default]\n'
        'base_url = "https://api.example.com/v1"\n'
        'api_key = "sk-default-key"\n'
        'model = "deepseek-v4.1-flash-1017"\n\n'
        '[profiles.qwen]\n'
        'model = "qwen4-max"\n\n'
        '[profiles.alt]\n'
        'base_url = "https://alt.example.com"\n'
        'api_key = "sk-alt-key"\n'
        'model = "alt-model"\n',
        encoding="utf-8",
    )

    default, by_model = load_gateway_credentials(tmp_path)
    assert default == ModelCredentials(
        base_url="https://api.example.com/v1",
        api_key="sk-default-key",
        model="deepseek-v4.1-flash-1017",
    )
    assert by_model["qwen4-max"] == ModelCredentials(
        base_url="https://api.example.com/v1",
        api_key="sk-default-key",
        model="qwen4-max",
    )
    assert by_model["alt-model"] == ModelCredentials(
        base_url="https://alt.example.com/v1",
        api_key="sk-alt-key",
        model="alt-model",
    )


def test_load_credentials_env_precedence_and_custom_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _clear_env(monkeypatch)
    sub = tmp_path / "configs"
    sub.mkdir()
    custom_toml = sub / "custom.toml"
    custom_toml.write_text(
        '[default]\nbase_url = "https://file.example.com"\napi_key = "sk-file-key"\nmodel = "file-model"\n'
        '[profiles.qwen]\nmodel = "qwen4-max"\n',
        encoding="utf-8",
    )

    monkeypatch.setenv("SOCIALRSI_LLM_CONFIG", "configs/custom.toml")
    monkeypatch.setenv("SOCIALRSI_LLM_PROFILE", "qwen")
    monkeypatch.setenv("SOCIALRSI_API_KEY", "sk-env-override")
    monkeypatch.setenv("SOCIALRSI_MODEL", "env-model-override")
    monkeypatch.setenv("SOCIALRSI_BASE_URL", "https://env.example.com")

    creds = load_credentials(tmp_path)
    assert creds == ModelCredentials(
        base_url="https://env.example.com/v1",
        api_key="sk-env-override",
        model="env-model-override",
    )

    # Pure env vars work without any llm.toml present
    empty_dir = tmp_path / "no_toml"
    empty_dir.mkdir()
    monkeypatch.delenv("SOCIALRSI_LLM_CONFIG")
    monkeypatch.delenv("SOCIALRSI_LLM_PROFILE")
    pure_env = load_credentials(empty_dir)
    assert pure_env.model == "env-model-override"


def test_load_credentials_ignores_legacy_llm_txt_and_reports_errors_safely(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _clear_env(monkeypatch)
    (tmp_path / "llm.txt").write_text(
        "https://legacy.example.com\nsk-legacy-secret-do-not-leak\ndeeps-legacy\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="llm.toml"):
        load_credentials(tmp_path)

    # Missing model field in llm.toml must error without leaking api_key
    secret = "sk-super-secret-value-12345"
    (tmp_path / "llm.toml").write_text(
        f'[default]\nbase_url = "https://api.example.com"\napi_key = "{secret}"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError) as exc_info:
        load_credentials(tmp_path)
    assert "model" in str(exc_info.value)
    assert secret not in str(exc_info.value)

    # Profile missing required model field must error safely
    (tmp_path / "llm.toml").write_text(
        f'[default]\nbase_url = "https://api.example.com"\napi_key = "{secret}"\nmodel = "base-m"\n'
        '[profiles.bad]\nbase_url = "https://other.example.com"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match=r"profiles\.bad\.model") as exc_profile:
        load_gateway_credentials(tmp_path)
    assert secret not in str(exc_profile.value)

    # Duplicate model ID across profiles must error safely
    (tmp_path / "llm.toml").write_text(
        f'[default]\nbase_url = "https://api.example.com"\napi_key = "{secret}"\nmodel = "base-m"\n'
        '[profiles.p1]\nmodel = "dup-model"\n[profiles.p2]\nmodel = "dup-model"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="distinct model ID") as exc_dup:
        load_gateway_credentials(tmp_path)
    assert secret not in str(exc_dup.value)

    # Invalid TOML must not leak secret contents
    (tmp_path / "llm.toml").write_text(f'[default\napi_key = "{secret}"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid llm.toml") as exc_toml:
        load_credentials(tmp_path)
    assert secret not in str(exc_toml.value)


def test_progress_reporter_non_tty_format_and_scheduler_integration() -> None:
    assert format_duration(65) == "01:05"
    assert format_duration(3665) == "1:01:05"

    buf = io.StringIO()
    with BatchProgressReporter(total=5, initial_done=2, label="test_batch", stream=buf, is_tty=False) as rep:
        line1 = rep.record_episode(
            arm="B_notes",
            condition_id="cond_a",
            seed=0,
            status="PASS",
            prompt_tokens=1000,
            completion_tokens=250,
        )
        line2 = rep.record_episode(
            arm="D_exec",
            condition_id="cond_b",
            seed=1,
            status="FAIL",
            prompt_tokens=500,
            completion_tokens=150,
        )
        line3 = rep.record_episode(
            arm="G0_text",
            condition_id="cond_c",
            seed=2,
            status="ERR",
        )

    output_lines = [ln for ln in buf.getvalue().splitlines() if ln.strip()]
    assert output_lines == [line1, line2, line3]
    assert "[3/5 |  60.0%] B_notes | cond_a (seed=0) | PASS |" in line1
    assert "tokens 1,000 in / 250 out" in line1
    assert "[4/5 |  80.0%] D_exec | cond_b (seed=1) | FAIL |" in line2
    assert "tokens 1,500 in / 400 out" in line2
    assert "[5/5 | 100.0%] G0_text | cond_c (seed=2) | ERR |" in line3
    assert "ETA 00:00" in line3

    # Integration with AdaptivePoolScheduler: on_progress fires on updates and retries do not double-emit
    sched = AdaptivePoolScheduler(initial_concurrency=4, max_concurrency=4, max_task_retries=1)
    attempts: dict[str, int] = {}
    progress_snapshots: list[dict[str, object]] = []
    sched_buf = io.StringIO()
    items = [
        {"key": "retry_ok", "pool": "p", "arm": "B_notes", "condition_id": "c1", "seed": 0, "est_cost_usd": 0.0},
        {"key": "logic_fail", "pool": "p", "arm": "D_exec", "condition_id": "c2", "seed": 1, "est_cost_usd": 0.0},
        {"key": "always_fail", "pool": "p", "arm": "G0_text", "condition_id": "c3", "seed": 2, "est_cost_usd": 0.0},
    ]
    with BatchProgressReporter(total=len(items), stream=sched_buf, is_tty=False) as rep2:
        def _worker(it: dict[str, object]) -> dict[str, object]:
            k = str(it["key"])
            attempts[k] = attempts.get(k, 0) + 1
            time.sleep(0.01)
            if k == "retry_ok" and attempts[k] == 1:
                raise TimeoutError("transient")
            if k == "always_fail":
                raise RuntimeError("boom")
            res = {"key": k, "pass": k != "logic_fail", "prompt_tokens": 100, "completion_tokens": 20, "cost_usd": 0.0}
            rep2.record_episode(
                arm=str(it["arm"]),
                condition_id=str(it["condition_id"]),
                seed=int(it["seed"]),  # type: ignore[arg-type]
                status="PASS" if res["pass"] else "FAIL",
                prompt_tokens=100,
                completion_tokens=20,
            )
            return res

        sched_res = sched.run_all(items, _worker, on_progress=progress_snapshots.append)
        for err in sched_res["errors"]:
            it = next(x for x in items if x["key"] == err["key"])
            rep2.record_episode(arm=str(it["arm"]), condition_id=str(it["condition_id"]), seed=int(it["seed"]), status="ERR")

    assert sched_res["completed_count"] == 2
    assert sched_res["error_count"] == 1
    assert progress_snapshots and progress_snapshots[-1]["completed"] == 2
    logged = [ln for ln in sched_buf.getvalue().splitlines() if ln.strip()]
    assert len(logged) == 3
    assert any("| PASS |" in ln for ln in logged)
    assert any("| FAIL |" in ln for ln in logged)
    assert any("| ERR |" in ln for ln in logged)


def test_progress_reporter_tty_tqdm_path(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, object]] = []

    class _FakeTqdm:
        def __init__(self, **kwargs: object) -> None:
            calls.append(("init", kwargs))

        def write(self, msg: str, file: object = None) -> None:
            calls.append(("write", msg))

        def update(self, n: int) -> None:
            calls.append(("update", n))

        def close(self) -> None:
            calls.append(("close", None))

    import socialrsi.progress as prog_mod

    monkeypatch.setattr(prog_mod, "tqdm", _FakeTqdm)
    buf = io.StringIO()
    with prog_mod.BatchProgressReporter(total=2, label="tty_run", stream=buf, is_tty=True) as rep:
        rep.record_episode(arm="B_notes", condition_id="c1", seed=0, status="PASS", prompt_tokens=10, completion_tokens=5)

    assert [c[0] for c in calls] == ["init", "write", "update", "close"]


def test_phase14_cross_model_arms_filter_preview_and_ci_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    root_dir = Path(__file__).resolve().parents[1]
    manifest = p14_runner.load_phase14_manifest(root_dir / "docs/archive/phase14" / "data" / "phase14_manifest.json")
    monkeypatch.setattr(
        p14_runner,
        "check_docker_sandbox_ready",
        lambda *args, **kwargs: {"ready": True, "reason": "mocked"},
    )

    with pytest.raises(ValueError, match="Unknown Phase 14 arms"):
        p14_runner.build_preview_and_budget(
            manifest,
            stage="all88",
            root=root_dir,
            arms_filter=("G0_text", "B_notes", "D_exec"),
        )

    preview = p14_runner.build_preview_and_budget(
        manifest,
        stage="all88",
        root=root_dir,
        arms_filter=("B_notes", "D_exec"),
        model_override="qwen4-max",
        reasoning_effort_override="none",
    )
    assert preview["episode_count"] == 44
    assert preview["by_arm_counts"] == {"B_notes": 22, "D_exec": 22}
    assert preview["evaluated_config"] == {"model": "qwen4-max", "reasoning_effort": None}

    creds = ModelCredentials(base_url="https://api.example.com/v1", api_key="sk-offline", model="qwen4-max")
    eff_manifest = dict(manifest, model="qwen4-max", reasoning_effort=None)
    with monkeypatch.context() as env:
        for name in (
            "SOCIALRSI_API_KEY", "HARNESS_USAGE_LOG", "HARNESS_BUDGET_USD", "HARNESS_THINKING_HEADROOM",
            "HARNESS_EMPTY_RETRY_TOKENS", "HARNESS_JUDGE_MODEL", "HARNESS_SECOND_RATER",
            "HARNESS_TIEBREAK_RATER", "HARNESS_OPENAI_COMPAT",
        ):
            env.setenv(name, "")
        env.setattr(p14_runner, "_normalize_proxy_env", lambda: None)
        env.setattr(p14_runner, "ensure_ci_on_path", lambda _: root_dir)
        p14_runner.setup_phase14_ci_env(
            usage_log=tmp_path / "ci_usage.jsonl",
            root=root_dir,
            creds=creds,
            manifest=eff_manifest,
        )
        compat = json.loads(p14_runner.os.environ["HARNESS_OPENAI_COMPAT"])
        assert compat["qwen4-max"]["model"] == "qwen4-max"
        assert compat["qwen4-max"]["extra"] == {}
        assert compat["p14-partner"]["model"] == "deepseek-v4.1-flash-1017"
        assert compat["p14-judge"]["model"] == "deepseek-v4.1-flash-1017"


def test_phase14_and_phase13_batch_runners_emit_progress_and_preserve_outputs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from socialrsi.phase13 import runner as p13_runner

    root_dir = Path(__file__).resolve().parents[1]
    fake_creds = ModelCredentials(base_url="https://api.example.com/v1", api_key="sk-mock", model="deepseek-v4.1-flash-1017")
    (tmp_path / "phase12").mkdir(parents=True)
    (tmp_path / "phase10").mkdir(parents=True)
    (tmp_path / "phase12" / "SKILL_P12.md").write_text(
        (root_dir / "docs/archive/phase12" / "SKILL_P12.md").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (tmp_path / "phase10" / "SKILL_UNIVERSAL.md").write_text(
        (root_dir / "docs/archive/phase10" / "SKILL_UNIVERSAL.md").read_text(encoding="utf-8"), encoding="utf-8"
    )

    # Phase 14 offline batch execution with mocked task runner
    monkeypatch.setattr(p14_runner, "load_credentials", lambda *_a, **_kw: fake_creds)
    monkeypatch.setattr(p14_runner, "setup_phase14_ci_env", lambda **_kw: tmp_path)
    monkeypatch.setattr(p14_runner, "check_docker_sandbox_ready", lambda *_a, **_kw: {"ready": True, "reason": "mocked"})
    monkeypatch.setattr(p14_runner, "compute_code_fingerprints", lambda *_a, **_kw: {"mock": "1234"})

    def _fake_p14_task(task, **_kw):
        if task.seed == 1:
            raise RuntimeError("simulated_p14_err")
        return {
            "record_key": task.record_key,
            "arm": task.arm,
            "condition_id": task.condition_id,
            "seed": task.seed,
            "pass": task.arm == "B_notes",
            "prompt_tokens": 110,
            "completion_tokens": 30,
            "total_ci_cost_usd": 0.01,
            "error": None,
        }

    monkeypatch.setattr(p14_runner, "run_single_phase14_task", _fake_p14_task)
    res14 = p14_runner.run_phase14_batch(
        run_id="mock_p14",
        stage="smoke16",
        manifest_path=root_dir / "docs/archive/phase14" / "data" / "phase14_manifest.json",
        root=tmp_path,
        arms_filter=("B_notes",),
        initial_concurrency=2,
        max_concurrency=2,
        execute=True,
        show_progress=True,
    )
    captured14 = capsys.readouterr()
    assert res14["completed_now"] == 4
    assert res14["errors"] == []
    assert (tmp_path / "phase14" / "runs" / "mock_p14" / "episodes.jsonl").exists()
    assert (tmp_path / "phase14" / "runs" / "mock_p14" / "run_meta.json").exists()
    err_lines14 = [ln for ln in captured14.err.splitlines() if "[phase14:mock_p14 " in ln]
    assert len(err_lines14) == 4
    assert all("PASS" in ln and "B_notes" in ln for ln in err_lines14)

    # Phase 13 offline batch execution with mocked task runner
    monkeypatch.setattr(p13_runner, "load_credentials", lambda *_a, **_kw: fake_creds)
    monkeypatch.setattr(p13_runner, "setup_phase13_ci_env", lambda **_kw: tmp_path)
    monkeypatch.setattr(p13_runner, "check_docker_sandbox_ready", lambda *_a, **_kw: {"ready": True, "reason": "mocked"})
    monkeypatch.setattr(p13_runner, "compute_code_fingerprints", lambda *_a, **_kw: {"mock": "1234"})

    p13_manifest = json.loads((root_dir / "docs/archive/phase13" / "data" / "phase13_manifest.json").read_text(encoding="utf-8"))
    # Shrink smoke16 to 1 condition for fast unit check
    p13_manifest["stages"]["smoke16"]["items"] = p13_manifest["stages"]["smoke16"]["items"][:1]
    p13_m_path = tmp_path / "p13_small.json"
    p13_m_path.write_text(json.dumps(p13_manifest), encoding="utf-8")

    def _fake_p13_task(task, **_kw):
        if task.arm == "A_review":
            raise RuntimeError("simulated_p13_err")
        return {
            "record_key": task.record_key,
            "arm": task.arm,
            "condition_id": task.condition_id,
            "seed": task.seed,
            "pass": task.arm == "D_exec_persist",
            "prompt_tokens": 90,
            "completion_tokens": 25,
            "error": None,
        }

    monkeypatch.setattr(p13_runner, "run_single_phase13_task", _fake_p13_task)
    res13 = p13_runner.run_phase13_batch(
        run_id="mock_p13",
        stage="smoke16",
        manifest_path=p13_m_path,
        root=tmp_path,
        max_workers=2,
        execute=True,
    )
    assert res13["completed_now"] == 3
    assert len(res13["errors"]) == 1
    p13_jsonl = tmp_path / "phase13" / "runs" / "mock_p13" / "episodes.jsonl"
    assert p13_jsonl.exists()
    assert (tmp_path / "phase13" / "runs" / "mock_p13" / "run_meta.json").exists()
    p13_rows = [json.loads(ln) for ln in p13_jsonl.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(p13_rows) == 4
    assert any(r.get("pass") is True for r in p13_rows)
    assert any(r.get("pass") is False and r.get("error") is None for r in p13_rows)
    assert any(r.get("error") is not None for r in p13_rows)


def test_gateway_error_propagation_and_no_empty_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    from socialrsi.phase3.stirrup_agent import GatewayStirrupClient
    from socialrsi.phase14.driver import Phase14TurnDriver
    from socialrsi.runtime.transport import FatalQuotaOrAuthError, RateLimitSignal, raise_provider_failure

    creds = ModelCredentials(base_url="https://api.example.com/v1", api_key="sk-test", model="qwen4-max")

    with pytest.raises(RateLimitSignal, match="HTTP 429"):
        raise_provider_failure(
            {"ok": False, "status_code": 429, "error": "RateLimitError: The service is temporarily busy.", "retry_after_s": 2.5},
            model="qwen4-max",
        )
    with pytest.raises(FatalQuotaOrAuthError, match="401"):
        raise_provider_failure({"ok": False, "status_code": 401, "error": "invalid api key"}, model="qwen4-max")
    with pytest.raises(RuntimeError, match="500"):
        raise_provider_failure({"ok": False, "status_code": 500, "error": "internal error"}, model="qwen4-max")

    # GatewayStirrupClient(raise_on_error=True) must raise RateLimitSignal inside generate()
    gw = GatewayStirrupClient(creds=creds, model="qwen4-max", raise_on_error=True, max_retries=0)

    async def _fake_429(_kwargs):
        return {
            "ok": False,
            "dumped": {},
            "latency_s": 0.1,
            "attempts": 1,
            "status_code": 429,
            "retry_after_s": 1.5,
            "error": "RateLimitError: Error code: 429 - The service is temporarily busy.",
        }

    monkeypatch.setattr(gw, "_raw_create", _fake_429)
    with pytest.raises(RateLimitSignal) as exc_info:
        asyncio.run(gw.generate([], {}))
    assert exc_info.value.pool == "qwen4-max"
    assert exc_info.value.retry_after_s == 1.5
    asyncio.run(gw.aclose())

    # Phase14TurnDriver B_notes must raise RateLimitSignal in run_turn and direct_final_answer instead of returning "(no message)"
    drv_client = GatewayStirrupClient(creds=creds, model="qwen4-max", raise_on_error=True, max_retries=0)
    monkeypatch.setattr(drv_client, "_raw_create", _fake_429)
    drv = Phase14TurnDriver(
        creds=creds,
        model="qwen4-max",
        arm="B_notes",
        episode_id="ep_qwen_429",
        role_name="SelfSeat",
        client=drv_client,
    )
    with pytest.raises(RateLimitSignal):
        asyncio.run(drv.run_turn(outer_round=1, system_prompt="Sys", user_prompt="Hi"))
    with pytest.raises(RateLimitSignal):
        asyncio.run(drv.direct_final_answer(system_prompt="Sys", user_content="Final?"))
    asyncio.run(drv.aclose())


def test_utf8_episode_load_and_save_under_non_utf8_locale(tmp_path: Path) -> None:
    root_dir = Path(__file__).resolve().parents[1]
    p14_runner.install_phase14_ci_patches_once(root_dir)
    import collab_intel.harness.episode as ep_mod

    ep_dir = tmp_path / "r_field_trip_utf8"
    ep_dir.mkdir()
    (ep_dir / "episode.yaml").write_text(
        "id: r_field_trip_utf8\ntitle: 'Test — UTF-8 quotes “ok”'\nrecord: record.json\nseats:\n  - name: A\n",
        encoding="utf-8",
    )
    (ep_dir / "record.json").write_text(
        json.dumps({"note": "UTF-8 dash — and arrow →"}, ensure_ascii=False),
        encoding="utf-8",
    )

    ep, rec, _ = ep_mod.load_episode(ep_dir)
    assert "—" in ep["title"]
    assert "→" in rec["note"]

    out_dir = tmp_path / "transcripts"
    transcript = {
        "episode": "r_field_trip_utf8",
        "version": "manipulation",
        "seed": 0,
        "evaluated_model": "deepseek-v4.1-flash-1017",
        "evaluated_seat": "A",
        "partner_models": ["p14-partner"],
        "rounds_run": 1,
        "ended": "max_rounds",
        "cost_usd": 0.01,
        "seats": [{"name": "A", "role": "lead", "kind": "evaluated", "model": "deepseek-v4.1-flash-1017"}],
        "score": {"pass": True, "score": 1.0, "outcome": "pass"},
        "messages": [{"round": 1, "seat": "A", "kind": "evaluated", "text": "Split — 42 points → agreed"}],
        "final_answers": {"A": {"answer": "42", "reasoning": "Optimal — ok"}},
    }
    ep_mod.save_run(transcript, out_dir)
    saved_md = out_dir / "deepseek-v4.1-flash-1017" / "manipulation_seed0.md"
    assert saved_md.exists()
    assert "—" in saved_md.read_text(encoding="utf-8")


