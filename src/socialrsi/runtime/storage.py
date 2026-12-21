"""Durable result storage and cross-platform run locks."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import threading
import time
from typing import Callable, TypeVar
import uuid

_APPEND_LOCK = threading.RLock()
_SNAPSHOT_LOCK = threading.RLock()
_TRANSIENT_WINERRORS = (5, 32)
_T = TypeVar("_T")


def _is_transient_permission_error(exc: BaseException) -> bool:
    winerror = getattr(exc, "winerror", None)
    if winerror is not None:
        return winerror in _TRANSIENT_WINERRORS
    if os.name == "nt":
        return isinstance(exc, PermissionError)
    return False


def _retry_transient_io(
    fn: Callable[[], _T],
    *,
    attempts: int = 12,
    base_delay_s: float = 0.02,
    max_delay_s: float = 0.5,
) -> _T:
    """Retry transient Windows file-lock errors (WinError 5/32) with capped backoff (~4.1s total)."""
    for attempt in range(max(1, attempts)):
        try:
            return fn()
        except OSError as exc:
            if attempt >= attempts - 1 or not _is_transient_permission_error(exc):
                raise
            delay = min(max_delay_s, base_delay_s * ((attempt + 1) ** 2))
            time.sleep(delay)
    raise RuntimeError("Unreachable")


class ResultWriteError(RuntimeError):
    """A paid worker must not be retried when its result may already be durable."""
    nonretryable = True
    reason = "result_write_failed"


class CheckpointWriteError(ResultWriteError):
    """Interrupted work cannot be saved for reuse."""
    reason = "checkpoint_save_failed"


def append_jsonl_atomic(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, default=str) + "\n"
    with _APPEND_LOCK:
        # Retry only opening the file so a transient lock never duplicates a written line.
        f = _retry_transient_io(lambda: path.open("a", encoding="utf-8"))
        with f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())


def read_jsonl(path: Path):
    """Permit only an unfinished trailing line during a live read."""
    if not path.exists():
        return
    lines = path.read_bytes().splitlines(keepends=True)
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            yield json.loads(line)
        except (json.JSONDecodeError, UnicodeDecodeError):
            if i == len(lines) - 1 and not line.endswith(b"\n"):
                break
            raise


def load_completed_keys(path: Path) -> set[str]:
    return {str(r["record_key"]) for r in read_jsonl(path)
            if r.get("error") is None and r.get("record_key")}


def save_snapshot(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, indent=2, default=str, allow_nan=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        with _SNAPSHOT_LOCK:
            _retry_transient_io(lambda: os.replace(tmp, path))
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


@contextmanager
def run_lock(directory: Path, filename: str = ".runtime.lock"):
    """File remains; OS releases the lock on close/crash. Never delete a live lock."""
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / filename).open("a+b") as lock:
        lock.seek(0, os.SEEK_END)
        if lock.tell() == 0:
            lock.write(b"\0")
            lock.flush()
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError(f"Run directory is locked: {directory}") from exc
        yield


def repair_jsonl_tail(path: Path) -> None:
    """Repair only an interrupted final record, while the caller holds the run lock."""
    if not path.exists():
        return
    with path.open("r+b") as out:
        raw = out.read()
        if not raw or raw.endswith(b"\n"):
            return
        end = raw.rfind(b"\n") + 1
        try:
            json.loads(raw[end:])
        except (ValueError, UnicodeError):
            out.truncate(end)
        else:
            out.seek(0, os.SEEK_END)
            out.write(b"\n")
        out.flush()
        os.fsync(out.fileno())
