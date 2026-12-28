"""Host capabilities for a single seat. Only trusted workspace code sees this object."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import json
import threading
import time
from typing import Any, Protocol

from .errors import DockerSandboxUnavailableError
from .paths import digest


def _dump(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, sort_keys=True, allow_nan=False)


class Session(Protocol):
    turn: int
    limit: int
    attempts: list[dict]
    kind: str
    result: Any

    def render(self) -> list[dict]: ...
    def accept(self, raw: str) -> bool: ...


@dataclass(frozen=True, eq=False, slots=True)
class Version:
    """Identity is per binding. Identical source can have independent isolated guests."""
    digest: str


class ProgramFailure(ValueError):
    """An isolated program failed. Transport and infrastructure errors propagate separately."""


class Harness:
    def __init__(self, ask=None):
        self._ask = ask
        self._versions = {}

    def invoke(self, session: Session):
        """Run one bounded exchange. All sessions for this turn share the attempt ledger."""
        if self._ask is None:
            raise RuntimeError("No model driver bound")
        attempts = session.attempts
        start = len(attempts)
        for i in range(start, min(5, start + session.limit)):
            messages = session.render()
            prompt = digest(_dump(messages).encode())
            raw = self._ask(session.turn, i, messages)
            attempts.append(dict(kind=session.kind, prompt=prompt, reply=digest(raw.encode())))
            if session.accept(raw):
                return session.result
        raise ValueError("Model session exhausted its reply budget")

    def bind(self, version: str, entries: Mapping[str, str], guest_factory: Callable,
             *, imports: str = "import json\n") -> Version:
        """Freeze trusted guest expressions at load time. Only the inputs vary at run time."""
        handle = Version(version)
        self._versions[handle] = _Guest(entries, guest_factory, imports)
        return handle

    def unbind(self, version: Version):
        guest = self._versions.pop(version, None)
        if guest is not None:
            guest.close()

    def run(self, version: Version, entry: str, inputs):
        if type(version) is not Version or version not in self._versions:
            raise ValueError("Unbound program version")
        return self._versions[version].run(entry, inputs)


# Limit simultaneous container launches without serializing running guests or model calls.
_LAUNCH = threading.BoundedSemaphore(2)


class _Guest:
    """One isolated Python interpreter per binding. No model access."""

    def __init__(self, entries, guest_factory, imports):
        self.entries = dict(entries)
        self.imports = imports
        self._guest_factory = guest_factory
        self.guest = guest_factory()
        self.started = False

    def close(self):
        self.guest.close()

    def run(self, entry, inputs):
        if type(entry) is not str or entry not in self.entries:
            raise ValueError("Unavailable program entry")
        src = (self.imports + "a = json.loads(" + repr(_dump(inputs)) + ")\n"
               "print(json.dumps(" + self.entries[entry] + ", allow_nan=False))")
        if self.started:
            report = self.guest.run_code(src, timeout_s=9)
        else:
            for attempt in range(3):
                try:
                    with _LAUNCH:
                        report = self.guest.run_code(src, timeout_s=9)
                    self.started = True
                    break
                except DockerSandboxUnavailableError as exc:
                    # Retry readiness only, before any generated code has run.
                    detail = str(exc)
                    if attempt == 2 or "Docker sandbox is not ready" not in detail or not any(
                            hint in detail for hint in ("docker info timed out", "TimeoutExpired")):
                        raise
                    time.sleep(2 * (attempt + 1))
        if report.get("timed_out"):
            self.guest.close()
            self.guest = self._guest_factory()
            self.started = False
            raise ProgramFailure("program timed out; guest reset")
        if report.get("sandbox_error"):
            raise RuntimeError("isolated guest unavailable")
        if not report.get("ok") or report.get("truncated"):
            raise ProgramFailure("guest: " + str(report.get("stderr", ""))[-280:])
        try:
            return json.loads(report["stdout"])
        except (TypeError, ValueError) as exc:
            raise ProgramFailure("invalid guest output") from exc
