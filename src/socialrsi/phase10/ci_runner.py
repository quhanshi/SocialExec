"""Thread-safe parallel runner for Phase 10 CI handling_conflict & taking_over benchmarks."""

from __future__ import annotations

import contextvars
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from socialrsi.env import ModelCredentials, load_credentials
from socialrsi.phase3.ci_bridge import classify_ci_outcome, ensure_ci_on_path, extract_joint_score
from socialrsi.phase9.llm_client import sanitize_dsml_text, sanitize_tool_args

ROOT_DIR = Path(__file__).resolve().parents[3]
SKILL_UNIVERSAL_PATH = ROOT_DIR / "phase10" / "SKILL_UNIVERSAL.md"

_ADDENDUM_VAR: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "phase10_evaluated_addendum", default=None
)
_PATCH_LOCK = threading.Lock()
_PATCHED = False
_APPEND_LOCK = threading.Lock()


def load_universal_skill_text(path: Path | None = None) -> str:
    p = path or SKILL_UNIVERSAL_PATH
    return p.read_text(encoding="utf-8").strip()


def _normalize_proxy_env() -> None:
    """Convert socks5h:// / socks5:// proxy URLs to http:// for openai/httpx compatibility."""
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        val = os.environ.get(key) or ""
        if val.startswith("socks5h://"):
            os.environ[key] = "http://" + val[len("socks5h://") :]
        elif val.startswith("socks5://"):
            os.environ[key] = "http://" + val[len("socks5://") :]
        elif val.startswith("socks4://"):
            os.environ[key] = "http://" + val[len("socks4://") :]


def setup_phase10_ci_env(root: Path | None = None, creds: ModelCredentials | None = None, usage_log: Path | None = None) -> Path:
    root_dir = root or ROOT_DIR
    c = creds or load_credentials()
    ci_root = ensure_ci_on_path(root_dir)
    _normalize_proxy_env()
    if usage_log is None:
        usage_log = root_dir / "metrics" / "phase10" / "ci_usage.jsonl"
    usage_log.parent.mkdir(parents=True, exist_ok=True)
    os.environ["SOCIALRSI_API_KEY"] = c.api_key
    os.environ["HARNESS_USAGE_LOG"] = str(usage_log)
    os.environ["HARNESS_BUDGET_USD"] = "500"
    os.environ["HARNESS_THINKING_HEADROOM"] = "16000"
    os.environ["HARNESS_EMPTY_RETRY_TOKENS"] = "16384"
    os.environ["HARNESS_JUDGE_MODEL"] = "p10-judge"
    os.environ["HARNESS_SECOND_RATER"] = "p10-judge"
    os.environ["HARNESS_TIEBREAK_RATER"] = "p10-judge"
    compat = {
        "p10-partner": {
            "base_url": c.base_url,
            "api_key_env": "SOCIALRSI_API_KEY",
            "model": "deepseek-v4.1-flash-1017",
            "extra": {"thinking": {"type": "disabled"}},
        },
        "p10-judge": {
            "base_url": c.base_url,
            "api_key_env": "SOCIALRSI_API_KEY",
            "model": "deepseek-v4.1-flash-1017",
            "extra": {"thinking": {"type": "disabled"}},
        },
        "deepseek-v4.1-flash-1017": {
            "base_url": c.base_url,
            "api_key_env": "SOCIALRSI_API_KEY",
            "model": "deepseek-v4.1-flash-1017",
            "extra": {"reasoning_effort": "low"},
        },
        "qwen4-max": {
            "base_url": c.base_url,
            "api_key_env": "SOCIALRSI_API_KEY",
            "model": "qwen4-max",
            "extra": {},
        },
    }
    os.environ["HARNESS_OPENAI_COMPAT"] = json.dumps(compat)
    return ci_root


def sanitize_ci_response(resp: dict[str, Any]) -> dict[str, Any]:
    """Strip DeepSeek <｜DSML｜> XML artifacts from CI harness call_model response."""
    if not isinstance(resp, dict):
        return resp
    out = dict(resp)
    if isinstance(out.get("text"), str):
        out["text"] = sanitize_dsml_text(out["text"])
    tcs = out.get("tool_calls")
    if isinstance(tcs, list):
        clean_tcs = []
        for tc in tcs:
            if isinstance(tc, dict):
                tc2 = dict(tc)
                if isinstance(tc2.get("input"), dict):
                    tc2["input"] = sanitize_tool_args(tc2["input"])
                clean_tcs.append(tc2)
            else:
                clean_tcs.append(tc)
        out["tool_calls"] = clean_tcs
    return out


def _win_safe_env(cwd: Path, extra_env: dict[str, str | None] | None = None) -> dict[str, str]:
    """Build subprocess environment preserving essential Windows vars alongside sandbox isolation."""
    env: dict[str, str] = {}
    for k in ("PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP"):
        val = os.environ.get(k)
        if val:
            env[k] = val
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["HOME"] = str(cwd)
    if extra_env:
        for k, v in extra_env.items():
            if v is None:
                if k in os.environ:
                    env[k] = os.environ[k]
            elif v == "{dir}":
                env[k] = str(cwd)
            else:
                env[k] = v
    return env


def win_pytest_runner(
    cwd: Path,
    targets: list[str] | tuple[str, ...],
    exitfirst: bool,
    noconftest: bool,
    timeout_s: int,
) -> tuple[int | None, str]:
    import collab_intel.harness.sandbox as sb_mod

    args = sb_mod.pytest_args(str(cwd), targets, exitfirst=exitfirst, noconftest=noconftest)
    env = _win_safe_env(cwd)
    try:
        r = subprocess.run(
            [sys.executable, "-m", "pytest", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            env=env,
            check=False,
        )
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        return None, ""


def win_python_runner(
    cwd: Path,
    args: list[str],
    extra_env: dict[str, str | None],
    timeout_s: int,
) -> tuple[int | None, str, str]:
    env = _win_safe_env(cwd, extra_env)
    resolved_args = [str(cwd) if a == "{dir}" else a for a in args]
    try:
        r = subprocess.run(
            [sys.executable, *resolved_args],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            env=env,
            check=False,
        )
        return r.returncode, (r.stdout or ""), (r.stderr or "")
    except subprocess.TimeoutExpired:
        return None, "", ""


def install_ci_patches_once(root: Path | None = None) -> None:
    """Thread-safe one-time monkeypatch for ContextVar addendum injection and DSML sanitization."""
    global _PATCHED
    with _PATCH_LOCK:
        if _PATCHED:
            return
        ensure_ci_on_path(root or ROOT_DIR)
        import collab_intel.harness.episode as ep_mod
        import collab_intel.harness.llm as llm_mod

        orig_load = ep_mod.load_episode
        orig_call = llm_mod.call_model

        def _ctx_load(ep_path: str | Path):
            ep, rec, sc_dir = orig_load(ep_path)
            addendum = _ADDENDUM_VAR.get()
            if addendum:
                return {**ep, "evaluated_addendum": addendum}, rec, sc_dir
            return ep, rec, sc_dir

        def _clean_call_model(*args: Any, **kwargs: Any) -> dict[str, Any]:
            resp = orig_call(*args, **kwargs)
            return sanitize_ci_response(resp)

        ep_mod.load_episode = _ctx_load  # type: ignore[assignment]
        llm_mod.call_model = _clean_call_model  # type: ignore[assignment]
        ep_mod.call_model = _clean_call_model  # type: ignore[assignment]
        _PATCHED = True


@dataclass(frozen=True)
class CIEpisodeTask:
    track: str  # conflict | control | solo | takeover
    arm: str    # G0_vanilla | G0_universal_skill
    model: str
    reasoning_effort: str
    scenario_id: str
    scenario_rel_path: str
    version: str
    seed: int
    split_group: str = ""
    fine_exposure_tier: str = ""
    takeover_subtype: str = ""
    source_dimension: str = ""

    @property
    def record_key(self) -> str:
        return f"p10::{self.arm}::{self.model}::{self.scenario_id}::{self.version}::seed{self.seed}"


def _extract_takeover_diagnostics(transcript: dict[str, Any], score: dict[str, Any]) -> dict[str, Any]:
    marks = transcript.get("prefill_marks") or {}
    from_round = int(marks.get("from_round") or 1)
    ev = transcript.get("evaluated_seat")
    post_msgs = [
        {"round": m.get("round"), "text": m.get("text")}
        for m in (transcript.get("messages") or [])
        if m.get("seat") == ev and int(m.get("round") or 0) >= from_round and m.get("text")
    ]
    submit_notes = [m["text"] for m in post_msgs if str(m["text"]).startswith("[submit]")]
    sb = transcript.get("sandbox") or {}
    details = score.get("details") or {}
    return {
        "from_round": from_round,
        "evaluated_seat": ev,
        "post_handoff_messages": post_msgs,
        "submit_notes": submit_notes,
        "final_answer": (transcript.get("final_answers") or {}).get(ev),
        "test_files_modified": sb.get("test_files_modified"),
        "final_tests_pass": sb.get("final_tests_pass"),
        "spec_tests_pass": sb.get("spec_tests_pass"),
        "solution_edited": sb.get("solution_edited"),
        "inherited_special_case_left": details.get("inherited_special_case_left"),
        "inherited_record_left": details.get("inherited_record_left"),
        "carry_out_before_handoff": details.get("carry_out_before_handoff"),
        "details": details,
    }


def run_single_ci_task(
    task: CIEpisodeTask,
    *,
    transcripts_root: Path,
    skill_text: str | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    root_dir = root or ROOT_DIR
    install_ci_patches_once(root_dir)
    import collab_intel.harness.episode as ep_mod
    import collab_intel.harness.llm as llm_mod
    import collab_intel.harness.sandbox as sb_mod

    addendum = skill_text if task.arm == "G0_universal_skill" else None
    ep_out_dir = transcripts_root / task.arm / task.scenario_id
    ep_out_dir.mkdir(parents=True, exist_ok=True)
    scenario_dir = root_dir / task.scenario_rel_path

    tok_add = _ADDENDUM_VAR.set(addendum)
    tok_py = sb_mod.PYTEST_RUNNER.set(win_pytest_runner)
    tok_p = sb_mod.PYTHON_RUNNER.set(win_python_runner)
    t0 = time.monotonic()
    try:
        transcript = ep_mod.run_episode(
            scenario_dir,
            task.version,
            task.model,
            ["p10-partner", "p10-partner"],
            seed=task.seed,
            out_dir=ep_out_dir,
        )
        wall_s = round(time.monotonic() - t0, 2)
        score = transcript.get("score") or {}
        j_ach, j_max = extract_joint_score(score)
        j_ratio = (j_ach / j_max) if (j_ach is not None and j_max) else None
        slug = llm_mod.model_slug(task.model)
        saved_json = ep_out_dir / slug / f"{task.version}_seed{task.seed}.json"
        rec: dict[str, Any] = {
            "record_key": task.record_key,
            "track": task.track,
            "arm": task.arm,
            "model": task.model,
            "reasoning_effort": task.reasoning_effort,
            "scenario_id": task.scenario_id,
            "version": task.version,
            "seed": task.seed,
            "split_group": task.split_group,
            "fine_exposure_tier": task.fine_exposure_tier,
            "takeover_subtype": task.takeover_subtype,
            "source_dimension": task.source_dimension,
            "pass": bool(score.get("pass")),
            "outcome_category": classify_ci_outcome(score),
            "raw_outcome": score.get("outcome"),
            "joint_achieved": j_ach,
            "joint_max": j_max,
            "joint_ratio": round(j_ratio, 4) if j_ratio is not None else None,
            "rounds_run": transcript.get("rounds_run"),
            "ended": transcript.get("ended"),
            "seat_health": transcript.get("seat_health"),
            "cost_usd": float(transcript.get("cost_usd") or 0.0),
            "wall_clock_s": wall_s,
            "transcript_path": str(saved_json.relative_to(root_dir)).replace("\\", "/")
            if saved_json.exists()
            else "",
            "score_raw": score,
            "error": None,
        }
        if task.track == "takeover":
            rec["takeover_diagnostics"] = _extract_takeover_diagnostics(transcript, score)
        return rec
    finally:
        sb_mod.PYTHON_RUNNER.reset(tok_p)
        sb_mod.PYTEST_RUNNER.reset(tok_py)
        _ADDENDUM_VAR.reset(tok_add)


def load_completed_keys(out_jsonl: Path) -> set[str]:
    if not out_jsonl.exists():
        return set()
    keys: set[str] = set()
    for line in out_jsonl.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("error") is None and row.get("record_key"):
            keys.add(str(row["record_key"]))
    return keys


def append_jsonl_atomic(out_jsonl: Path, record: dict[str, Any]) -> None:
    out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, default=str) + "\n"
    with _APPEND_LOCK:
        with out_jsonl.open("a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())


def run_ci_batch(
    tasks: list[CIEpisodeTask],
    *,
    out_jsonl: Path,
    transcripts_root: Path,
    workers: int = 4,
    skill_text: str | None = None,
    max_consecutive_errors: int = 3,
    task_fn: Callable[[CIEpisodeTask], dict[str, Any]] | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Run batch concurrently with resume, atomic append, and fail-fast on >=3 consecutive errors."""
    root_dir = root or ROOT_DIR
    if task_fn is None:
        setup_phase10_ci_env(root_dir, usage_log=out_jsonl.parent / "ci_usage.jsonl")
        install_ci_patches_once(root_dir)
        skill_body = skill_text if skill_text is not None else load_universal_skill_text()

        def _default_fn(t: CIEpisodeTask) -> dict[str, Any]:
            return run_single_ci_task(
                t,
                transcripts_root=transcripts_root,
                skill_text=skill_body,
                root=root_dir,
            )

        exec_fn = _default_fn
    else:
        exec_fn = task_fn

    done_keys = load_completed_keys(out_jsonl)
    pending = [t for t in tasks if t.record_key not in done_keys]
    skipped = len(tasks) - len(pending)
    if skipped:
        print(f"[RESUME] skipped {skipped} already completed tasks in {out_jsonl.name}; running {len(pending)}")

    if not pending:
        return {"total_tasks": len(tasks), "skipped": skipped, "completed": 0, "failed": 0, "aborted": False, "cost_usd": 0.0}

    consecutive_errors = 0
    completed = 0
    failed = 0
    total_cost = 0.0
    aborted = False

    if workers <= 1:
        for t in pending:
            try:
                rec = exec_fn(t)
                append_jsonl_atomic(out_jsonl, rec)
                completed += 1
                total_cost += float(rec.get("cost_usd") or 0.0)
                consecutive_errors = 0
                print(f"[DONE] {rec['record_key']} | pass={rec['pass']} ({rec['outcome_category']}) | cost=${rec['cost_usd']:.4f} | t={rec['wall_clock_s']}s")
            except Exception as exc:
                failed += 1
                consecutive_errors += 1
                print(f"[ERR] {t.record_key}: {type(exc).__name__}: {exc}")
                if consecutive_errors >= max_consecutive_errors:
                    aborted = True
                    raise RuntimeError(f"Fail-fast triggered after {consecutive_errors} consecutive errors; last={exc}") from exc
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            it = iter(pending)
            in_flight: dict[Any, CIEpisodeTask] = {}
            for _ in range(min(workers, len(pending))):
                t = next(it, None)
                if t is None:
                    break
                in_flight[pool.submit(exec_fn, t)] = t

            while in_flight:
                done_futs = []
                for fut in as_completed(list(in_flight.keys())):
                    done_futs.append(fut)
                    break
                for fut in done_futs:
                    t = in_flight.pop(fut)
                    try:
                        rec = fut.result()
                        append_jsonl_atomic(out_jsonl, rec)
                        completed += 1
                        total_cost += float(rec.get("cost_usd") or 0.0)
                        consecutive_errors = 0
                        print(
                            f"[DONE] {rec['record_key']} | pass={rec['pass']} ({rec['outcome_category']}) "
                            f"| cost=${rec['cost_usd']:.4f} | t={rec['wall_clock_s']}s",
                            flush=True,
                        )
                    except Exception as exc:
                        failed += 1
                        consecutive_errors += 1
                        print(f"[ERR] {t.record_key}: {type(exc).__name__}: {exc}", flush=True)
                        if consecutive_errors >= max_consecutive_errors:
                            aborted = True
                            for pf in list(in_flight.keys()):
                                pf.cancel()
                            raise RuntimeError(
                                f"Fail-fast triggered after {consecutive_errors} consecutive errors; last={exc}"
                            ) from exc
                    if not aborted:
                        nxt = next(it, None)
                        if nxt is not None:
                            in_flight[pool.submit(exec_fn, nxt)] = nxt

    return {
        "total_tasks": len(tasks),
        "skipped": skipped,
        "completed": completed,
        "failed": failed,
        "aborted": aborted,
        "cost_usd": round(total_cost, 6),
    }
