"""Durable result storage and cross-platform run locks."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import threading
import uuid

_APPEND_LOCK = threading.RLock()


def append_jsonl_atomic(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, default=str) + "\n"
    with _APPEND_LOCK, path.open("a", encoding="utf-8") as f:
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
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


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
