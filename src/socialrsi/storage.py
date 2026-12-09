"""Checkpoint-resumable JSONL result store."""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def make_record_key(
    *,
    benchmark: str,
    prompt_mode: str,
    condition_name: str,
    task: str,
    sample_id: str,
    repeat_idx: int = 0,
) -> str:
    """Create a deterministic unique key for a single evaluation call."""
    return f"{benchmark}::{prompt_mode}::{condition_name}::{task}::{sample_id}::{repeat_idx}"


@dataclass
class ResultStore:
    """Append-only JSONL store supporting idempotent resume and full traceability."""

    path: Path

    def __post_init__(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._records_by_key: dict[str, dict[str, Any]] = {}
        self.load()

    def load(self) -> None:
        """Load existing records from disk; latest record wins per key."""
        self._records_by_key.clear()
        if not self.path.exists():
            return
        with self.path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                key = rec.get("record_key")
                if key:
                    self._records_by_key[key] = rec

    def get(self, record_key: str) -> dict[str, Any] | None:
        return self._records_by_key.get(record_key)

    def should_skip(self, record_key: str, *, retry_errors: bool = True) -> bool:
        """Return True if a valid completed record already exists for this key."""
        rec = self._records_by_key.get(record_key)
        if rec is None:
            return False
        llm = rec.get("llm") or {}
        if llm.get("ok"):
            return True
        return not retry_errors

    def append_sync(self, record: dict[str, Any]) -> None:
        """Atomically append one record line synchronously and update in-memory index."""
        key = record.get("record_key")
        if not key:
            raise ValueError("Record must include 'record_key'")
        line = json.dumps(record, ensure_ascii=False) + "\n"
        with self._lock:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line)
                f.flush()
            self._records_by_key[key] = record

    async def append(self, record: dict[str, Any]) -> None:
        """Append one record line and update in-memory index."""
        self.append_sync(record)

    def all_records(self) -> list[dict[str, Any]]:
        """Return latest record per key in insertion order."""
        return list(self._records_by_key.values())
