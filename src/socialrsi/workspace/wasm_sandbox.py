"""Opt-in WASI Python for the checked policy workflow; no host Python evaluation.

Each seat owns a persistent WASM instance. A narrow RPC runs the existing public
pytest module in a second, fresh WASM instance, with no access to the seat's
state. This backend deliberately does not implement general Bash or action RPC.
"""
from __future__ import annotations

import hashlib
from importlib import metadata
import json
from pathlib import Path
import shutil
import tempfile
import time

from .paths import check_files, safe_path, snapshot
from .sandbox import DEFAULT_WORKSPACE_LIMITS

RUNTIME_PINS = {"wasi-python": "0.1.8", "wasmtime": "51.0.0"}
TEST_PINS = {"pytest": "9.1.1", "pluggy": "1.6.0", "iniconfig": "2.3.0",
             "packaging": "26.3", "pygments": "2.21.0"}
TEST_FILES = ("public_checks.py", "public_cases.py", "loop_edit.py", "loop_events.py",
              "loop_evidence.py", "native_edit.py", "hanabi_faces.py")
REQUIRED = set(TEST_FILES[:5])
MEMORY = 512 * 1024 * 1024
ENV = {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTHONDONTWRITEBYTECODE": "1"}
# This is adapter-only code. The archived guest and all public cases remain byte-identical.
SEAT_BOOT = """
import os, sys, json, _host
os.chdir('/work')
import loop_seat

def _wasm_pytest_report(game, code):
    report = json.loads(_host.call(json.dumps([game, code]).encode()))
    if report.get('status') not in ('invalid', 'failed', 'pass', 'warning', 'uncovered'):
        raise RuntimeError('WASM public pytest unavailable')
    return report

_checked = sys.modules.get('checked_seat', loop_seat)
if not hasattr(_checked, 'pytest_report'):
    raise RuntimeError('WASM requires the checked seat module')
_checked.pytest_report = _wasm_pytest_report
"""
TEST_BOOT = """
import os
os.chdir('/tests')
# No /dev/null or dup(2) in WASI; only the test runner diagnostics differ.
os.devnull = '/scratch/pytest-output'
import public_checks
public_checks.main()
"""


def _runtime():
    for name, version in {**RUNTIME_PINS, **TEST_PINS}.items():
        try:
            actual = metadata.version(name)
        except metadata.PackageNotFoundError:
            actual = None
        if actual != version:
            raise RuntimeError(f"WASM requires {name}=={version}, got {actual}. Run the WASM setup script.")
    import wasi_python
    return wasi_python


def _sha(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _test_sources():
    """Only the pinned pure-Python pytest distributions, never the whole host venv."""
    for name in TEST_PINS:
        dist = metadata.distribution(name)
        for item in dist.files or ():
            rel = item.as_posix()
            if rel.startswith("../") or "__pycache__" in rel or not (
                rel.endswith(".py") or ".dist-info/" in rel
            ):
                continue
            yield safe_path(rel), Path(dist.locate_file(item))


def identity():
    w = _runtime()
    a = w.artifacts()
    parts = {"backend": "wasm", "versions": {**RUNTIME_PINS, **TEST_PINS},
             "worker": _sha(__file__), "manifest": _sha(a.manifest),
             "snapshot": _sha(a.snapshot), "stdlib": _sha(a.stdlib_zip),
             "test_deps": sorted((rel, _sha(path)) for rel, path in _test_sources())}
    return "wasm:" + hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def _stage(root, files):
    check_files(files)
    root.mkdir(mode=0o700)
    for name, blob in files.items():
        dest = root / safe_path(name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("xb") as f:
            f.write(blob)


class WasmCheckedSession:
    """The same run_code/close interface, limited to trusted checked-workflow wrapper calls."""

    def __init__(self, *, files=None, budget=DEFAULT_WORKSPACE_LIMITS, semaphore=None,
                 action_specs=(), action_handler=None):
        if action_specs:
            raise ValueError("WASM checked backend does not support action RPC")
        self.w = _runtime()
        self.budget = budget
        self._temp = tempfile.TemporaryDirectory(prefix="socialexec-wasm-")
        root = Path(self._temp.name)
        self._session = None
        self._closed = False
        self._test_calls = 0
        self._inside_step = False
        self._test_failure = None
        try:
            files = dict(files or {})
            if not REQUIRED <= files.keys():
                raise ValueError("WASM only supports the checked policy workflow with public tests")
            self._src = root / "src"
            self._tests = root / "tests"
            self._work = root / "work"
            self._deps = root / "deps"
            self._scratch = root / "scratch"
            _stage(self._src, files)
            _stage(self._tests, {name: files[name] for name in TEST_FILES if name in files})
            self._work.mkdir(mode=0o700)
            self._scratch.mkdir(mode=0o700)
            self._deps.mkdir(mode=0o700)
            for rel, path in _test_sources():
                target = self._deps / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
        except BaseException:
            self.close()
            raise

    def _start(self):
        if self._session is not None:
            return
        self._session = self.w.Session(
            root=False, grants=[self.w.Grant(self._src, "/src"),
                                self.w.Grant(self._work, "/work", writable=True)],
            import_path=["/src"], env=ENV, host=self._public_test,
            memory_bytes=MEMORY, deadline_s=9, output_bytes=256 * 1024,
            max_file_calls=5000, max_open_files=64, idle_s=1200, lifetime_s=8 * 3600,
        )
        ready = self._session.run(SEAT_BOOT, deadline_s=9)
        if ready.exit_code != 0 or ready.trapped:
            raise RuntimeError(f"WASM seat could not start: {ready.trapped or ready.stderr.decode(errors='replace')[-300:]}")

    def _public_test(self, request):
        """Only one public-testing request per wrapper step. Never execute host code."""
        if not self._inside_step or self._test_calls or len(request) > 8192:
            self._test_failure = "invalid WASM public-test request"
            return b'{"error":"invalid public-test request"}'
        self._test_calls += 1
        try:
            game, code = json.loads(request)
            if game not in ("rhs", "ct", "hanabi") or type(code) is not str or len(code.encode()) > 2400:
                raise ValueError("invalid test input")
            result = self.w.run(
                ["-c", TEST_BOOT], root=False,
                grants=[self.w.Grant(self._tests, "/tests"), self.w.Grant(self._deps, "/deps"),
                        self.w.Grant(self._scratch, "/scratch", writable=True)],
                import_path=["/tests", "/deps"],
                env={**ENV, "PYTEST_ADDOPTS": "-p no:faulthandler -p no:logging"}, stdin=request,
                memory_bytes=MEMORY, deadline_s=6, output_bytes=256 * 1024,
                max_file_calls=12000, max_open_files=128,
            )
            if result.exit_code != 0 or result.trapped or result.truncated:
                raise RuntimeError(f"public pytest failed: {result.trapped or result.stderr.decode(errors='replace')[-250:]}")
            report = json.loads(result.stdout)
            if report.get("status") not in ("invalid", "failed", "pass", "warning", "uncovered"):
                raise ValueError("invalid public report")
            return result.stdout
        except Exception as exc:
            self._test_failure = f"{type(exc).__name__}: {exc}"
            return b'{"error":"public pytest infrastructure failure"}'

    def run_code(self, code, *, timeout_s=None):
        if self._closed:
            raise RuntimeError("WASM session already closed")
        start = time.monotonic()
        self._test_calls = 0
        self._test_failure = None
        timed_out = False
        try:
            if len(code.encode()) > self.budget.max_file_bytes:
                raise ValueError("Code block exceeds workspace limit")
            self._start()
            self._inside_step = True
            r = self._session.run(code, deadline_s=min(float(timeout_s or 9), 9.0))
            timed_out = r.trapped == "deadline"
            ok = r.exit_code == 0 and not r.trapped and not self._test_failure and not r.truncated
            stdout = r.stdout.decode("utf-8", "replace")
            stderr = (self._test_failure or r.trapped or r.stderr.decode("utf-8", "replace"))
            truncated = bool(r.truncated) or len(stdout) > self.budget.max_tool_output_chars or len(stderr) > self.budget.max_tool_output_chars
            failed = bool(r.trapped or self._test_failure)
            snapshot(self._work, max_files=self.budget.max_workspace_files,
                     max_bytes=self.budget.max_workspace_total_bytes, max_file=self.budget.max_file_bytes)
        except Exception as exc:
            ok, failed, truncated = False, True, False
            stdout, stderr = "", f"{type(exc).__name__}: {exc}"
        finally:
            self._inside_step = False
        if failed:
            self.close()
        elapsed = time.monotonic() - start
        return dict(ok=ok and not truncated, stdout=stdout[:self.budget.max_tool_output_chars],
                    stderr=stderr[:self.budget.max_tool_output_chars], timed_out=timed_out,
                    sandbox_error=failed, truncated=truncated, ended_turn=False, ended_episode=False,
                    actions=[], python_exec_s=elapsed, elapsed_s=elapsed)

    def close(self):
        if not self._closed:
            self._closed = True
            try:
                if self._session is not None:
                    self._session.close()
            finally:
                self._temp.cleanup()


def check_python(*, checked=True):
    if not checked:
        raise RuntimeError("WASM currently supports only the checked policy workflow")
    # Check the actual seat and its independent pytest guest before model traffic.
    from socialrsi.experiments.socialexec_skill.shadow import panel, runtime
    from socialrsi.experiments.socialexec_skill.checked.dry import GOOD
    task = panel.panel(1)[0][1].data
    worker = WasmCheckedSession(files=runtime.checkout(task))
    try:
        result = worker.run_code(f"print(json.dumps(_wasm_pytest_report('rhs', {GOOD!r})))")
        if not result["ok"]:
            raise RuntimeError(f"WASM workspace startup failed: {result['stderr'][-500:]}")
        report = json.loads(result["stdout"])
        if report.get("status") != "pass" or report.get("total", 0) < 1:
            raise RuntimeError("WASM public pytest preflight did not pass")
    finally:
        worker.close()
