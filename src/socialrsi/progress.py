"""Thread-safe real-time progress reporter for concurrent batch runners."""

from __future__ import annotations

import sys
import threading
import time
from typing import Any, Literal, TextIO

try:
    from tqdm import tqdm
except ImportError:  # pragma: no cover
    tqdm = None  # type: ignore[assignment]

EpisodeStatus = Literal["PASS", "FAIL", "ERR"]


def format_duration(seconds: float) -> str:
    """Format a non-negative duration in seconds as MM:SS or H:MM:SS."""
    total_s = max(0, int(round(seconds)))
    hours, rem = divmod(total_s, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


class BatchProgressReporter:
    """Thread-safe progress reporter supporting TTY tqdm bar and clean non-TTY flushed lines."""

    def __init__(
        self,
        *,
        total: int,
        initial_done: int = 0,
        label: str = "",
        stream: TextIO | None = None,
        is_tty: bool | None = None,
        enabled: bool = True,
    ) -> None:
        self.total = max(0, int(total))
        self.initial_done = max(0, min(int(initial_done), self.total))
        self.label = label.strip()
        self.stream: TextIO = stream if stream is not None else sys.stderr
        self.enabled = bool(enabled)
        if is_tty is None:
            isatty_fn = getattr(self.stream, "isatty", None)
            self.is_tty = bool(isatty_fn()) if callable(isatty_fn) else False
        else:
            self.is_tty = bool(is_tty)

        self._lock = threading.Lock()
        self._start_time = time.monotonic()
        self._session_done = 0
        self._total_prompt_tokens = 0
        self._total_completion_tokens = 0
        self._pbar: Any = None
        self._closed = False

        if self.enabled and self.is_tty and tqdm is not None and self.total > 0:
            self._pbar = tqdm(
                total=self.total,
                initial=self.initial_done,
                desc=self.label or None,
                file=self.stream,
                dynamic_ncols=True,
                leave=True,
            )

    def __enter__(self) -> "BatchProgressReporter":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: object) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._pbar is not None:
                self._pbar.close()
                self._pbar = None

    def record_episode(
        self,
        *,
        arm: str,
        condition_id: str,
        seed: int | str,
        status: EpisodeStatus,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
    ) -> str:
        """Record one finished episode and emit a formatted real-time progress line."""
        with self._lock:
            self._session_done += 1
            self._total_prompt_tokens += max(0, int(prompt_tokens or 0))
            self._total_completion_tokens += max(0, int(completion_tokens or 0))

            done = self.initial_done + self._session_done
            pct = (done / self.total * 100.0) if self.total > 0 else 100.0
            elapsed_s = time.monotonic() - self._start_time
            remaining = max(0, self.total - done)
            eta_s = (
                (elapsed_s / self._session_done) * remaining
                if remaining > 0 and self._session_done > 0
                else 0.0
            )
            line = (
                f"[{done}/{self.total} | {pct:5.1f}%] "
                f"{arm} | {condition_id} (seed={seed}) | {status} | "
                f"elapsed {format_duration(elapsed_s)} & ETA {format_duration(eta_s)} | "
                f"tokens {self._total_prompt_tokens:,} in / {self._total_completion_tokens:,} out"
            )

            if self.enabled:
                if self._pbar is not None:
                    self._pbar.write(line, file=self.stream)
                    self._pbar.update(1)
                else:
                    self.stream.write(line + "\n")
                    self.stream.flush()
            return line
