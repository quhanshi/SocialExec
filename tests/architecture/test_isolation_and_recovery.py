"""Desensitized isolation, fail-closed execution, and fake-client runtime recovery tests."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import json
from pathlib import Path
import threading
import pytest

from socialrsi.adapters.benchmarks.ci.dual_workspace import DualWorkspace
from socialrsi.runtime.accounting import record_request
from socialrsi.runtime.billing import BalanceReading
from socialrsi.runtime.controller import execute_batch, query_progress
from socialrsi.runtime.storage import read_jsonl
from socialrsi.runtime.transport import RateLimitSignal
from socialrsi.workspace.errors import DockerSandboxUnavailableError
from socialrsi.workspace.paths import copy_back, safe_path, sanitize_workspace_rel_path
from socialrsi.workspace.sandbox import DockerPythonExecutor


def test_parallel_episodes_and_seats_remain_strictly_isolated() -> None:
    seat_a = DualWorkspace("chat_notes", image="unused")
    seat_b = DualWorkspace("chat_notes", image="unused")
    errors: list[Exception] = []

    def worker(ws: DualWorkspace, label: str) -> None:
        try:
            for r in range(1, 6):
                ws.round_no = r
                res = json.loads(ws.dispatch(None, None, "private_write", {"path": f"note_{r}.md", "content": f"{label}:{r}"}))
                assert res["ok"]
                read = json.loads(ws.dispatch(None, None, "private_read", {"path": f"private/note_{r}.md"}))
                assert read["ok"] and read["content"] == f"{label}:{r}"
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    t1 = threading.Thread(target=worker, args=(seat_a, "SEAT_A"))
    t2 = threading.Thread(target=worker, args=(seat_b, "SEAT_B"))
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    assert not errors
    assert all(v.startswith(b"SEAT_A:") for v in seat_a.private.values())
    assert all(v.startswith(b"SEAT_B:") for v in seat_b.private.values())
    assert seat_a.events is not seat_b.events


@pytest.mark.parametrize("bad_path", ["../escape.txt", "/etc/passwd", "a/../../b", "C:/secret.txt", "__pycache__/x.py"])
def test_workspace_rejects_traversal_and_unsafe_paths(bad_path: str) -> None:
    with pytest.raises(ValueError):
        safe_path(bad_path)
    with pytest.raises(ValueError):
        sanitize_workspace_rel_path(bad_path, (".py", ".txt"))


def test_copy_back_rejects_directory_replacement_and_escape(tmp_path: Path) -> None:
    (tmp_path / "subdir").mkdir()
    with pytest.raises(ValueError, match="replacement"):
        copy_back(tmp_path, {}, {"subdir": b"file_over_dir"})
    with pytest.raises(ValueError):
        copy_back(tmp_path, {}, {"../outside.txt": b"escape"})


def test_executor_fails_closed_when_docker_unavailable_never_runs_on_host(monkeypatch) -> None:
    import socialrsi.workspace.sandbox as sb_mod

    monkeypatch.setattr(
        sb_mod,
        "check_docker_sandbox_ready",
        lambda _image="": {"ready": False, "reason": "daemon offline"},
    )
    executor = DockerPythonExecutor()
    host_marker = Path("should_never_be_created_by_host_fallback.txt")
    with pytest.raises(DockerSandboxUnavailableError, match="Refusing host execution"):
        executor.execute(
            files={},
            code=f"from pathlib import Path; Path({str(host_marker)!r}).write_text('pwned')",
        )
    assert not host_marker.exists()


@dataclass(frozen=True)
class _FakeTask:
    record_key: str
    model: str = "fake-model"
    arm: str = "notes"
    reasoning_effort: str = "low"


class _FakeBilling:
    url = "http://fake-billing.local/usage"
    poll_seconds = 60
    timeout = 10

    def __init__(self, balances: list[str]) -> None:
        self._balances = list(balances)
        self._idx = 0

    def read(self) -> BalanceReading:
        val = self._balances[min(self._idx, len(self._balances) - 1)]
        self._idx += 1
        return BalanceReading(remaining=Decimal(val), unit="USD", quota=Decimal("100"), mode="test")


def test_runtime_recovery_handles_rate_limit_pause_balance_stop_and_resume_without_duplicates(tmp_path: Path) -> None:
    tasks = [_FakeTask(record_key=f"fake::task::{i}") for i in range(4)]
    frozen = {"tasks": [{"record_key": t.record_key, "model": t.model, "arm": t.arm, "reasoning_effort": t.reasoning_effort} for t in tasks]}
    run_dir = tmp_path / "recovery_run"

    # Phase 1: task 0 hits one transient RateLimitSignal then succeeds; task 1 succeeds;
    # then operator requests pause so tasks 2 and 3 remain pending.
    executions: list[str] = []
    seen_rl = {"done": False}

    def worker_phase1(task: _FakeTask, _scheduler):
        executions.append(task.record_key)
        record_request(model=task.model, alias=task.model, role="evaluated", usage={"input_tokens": 10, "output_tokens": 5})
        if task.record_key == "fake::task::0" and not seen_rl["done"]:
            seen_rl["done"] = True
            raise RateLimitSignal("429 simulated", retry_after_s=0.01)
        if task.record_key == "fake::task::1":
            (run_dir / ".pause.request").touch()
        return {"record_key": task.record_key, "model": task.model, "arm": task.arm, "pass": True, "error": None}

    res1 = execute_batch(
        tasks=tasks,
        run_dir=run_dir,
        frozen=frozen,
        prepare=lambda _d: None,
        worker=worker_phase1,
        prices={},
        billing_provider=_FakeBilling(["100.00"]),
        max_balance_drop="10.00",
        initial_concurrency=1,
        max_concurrency=1,
        show_progress=False,
    )
    assert res1["completed_now"] == 2
    assert query_progress(run_dir)["remaining"] == 2
    assert len(list(read_jsonl(run_dir / "attempt_errors.jsonl"))) >= 1

    # Phase 2: balance drops beyond cap before completing remaining tasks -> stops cleanly
    res2 = execute_batch(
        tasks=tasks,
        run_dir=run_dir,
        frozen=frozen,
        prepare=lambda _d: None,
        worker=worker_phase1,
        prices={},
        billing_provider=_FakeBilling(["85.00"]),
        max_balance_drop="10.00",
        initial_concurrency=1,
        max_concurrency=1,
        show_progress=False,
    )
    assert res2["completed_now"] == 0
    assert query_progress(run_dir)["completed"] == 2

    # Phase 3: raise cap and resume -> completes ONLY tasks 2 and 3; tasks 0 and 1 never re-run!
    resumed_keys: list[str] = []

    def worker_phase3(task: _FakeTask, _scheduler):
        resumed_keys.append(task.record_key)
        record_request(model=task.model, alias=task.model, role="evaluated", usage={"input_tokens": 12, "output_tokens": 6})
        return {"record_key": task.record_key, "model": task.model, "arm": task.arm, "pass": True, "error": None}

    res3 = execute_batch(
        tasks=tasks,
        run_dir=run_dir,
        frozen=frozen,
        prepare=lambda _d: None,
        worker=worker_phase3,
        prices={},
        billing_provider=_FakeBilling(["85.00"]),
        max_balance_drop="25.00",
        initial_concurrency=2,
        max_concurrency=2,
        show_progress=False,
    )
    assert res3["completed_now"] == 2
    assert set(resumed_keys) == {"fake::task::2", "fake::task::3"}
    prog = query_progress(run_dir)
    assert prog["state"] == "completed"
    assert prog["completed"] == 4
    assert len(list(read_jsonl(run_dir / "requests.jsonl"))) >= 5
