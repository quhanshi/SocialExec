"""Generalized isolated Docker Python execution and stateful per-turn action bridge.

Security & isolation invariants (matching python_consult_bridge.py):
- Ephemeral per-turn container with --network none, --read-only, --cap-drop ALL,
  --security-opt no-new-privileges:true, --user 1000:1000, zero host mounts,
  and zero API credentials or Docker socket access.
- Before executing user code, the guest REPL worker duplicates FDs 0/1 to
  private protocol pipes and redirects OS FDs 0/1/2 to /dev/null and per-step
  /tmp capture files so user stdout/stderr cannot spoof protocol frames.
- Host enforces per-session cryptographic nonce, monotonic sequence numbers,
  payload size limits, and pauses the Python execution timer during host action
  callbacks.
- When a host docker_semaphore is supplied, it is released while running host
  action callbacks (e.g. NativeDockerRunner tests) and re-acquired afterward so
  nested Docker runs never deadlock even when docker_concurrency == 1.
"""
from __future__ import annotations

from contextlib import nullcontext
import contextvars
from dataclasses import dataclass, field
import json
import queue
import secrets
import subprocess
import threading
import time
from typing import Any, Callable, Sequence

from socialrsi.core.models import WorkspaceLimits
from socialrsi.core.turn_protocol import ActionBridgedPythonExecutor, ActionSpec, TurnCodeSession
from socialrsi.workspace.errors import DockerSandboxUnavailableError, WorkspaceValidationError
from socialrsi.workspace.paths import truncate_text
from socialrsi.workspace.sandbox import (
    DEFAULT_WORKSPACE_LIMITS,
    DockerPythonExecutor,
    IsolatedDockerSandbox,
    check_docker_sandbox_ready,
    inject_raw_tar,
)

ACTION_BRIDGE_DIR = "_action_bridge"
MAX_ACTION_MSG_BYTES = 64 * 1024
MAX_ACTIONS_PER_STEP = 32


def _guest_env_actions_source(action_specs: Sequence[ActionSpec]) -> str:
    """Generate guest-side Python wrapper functions for scenario ActionSpecs."""
    specs_payload = [
        {
            "name": s.name,
            "description": s.description,
            "input_schema": s.input_schema,
            "ends_turn": bool(s.ends_turn),
            "ends_episode": bool(s.ends_episode),
        }
        for s in action_specs
    ]
    inner_json = json.dumps(specs_payload, ensure_ascii=False).replace("'", "\\u0027")
    return f'''"""Host-bridged environment action wrappers inside the isolated Python REPL."""
from __future__ import annotations

import json
import threading

_LOCK = threading.Lock()
_PROTO_IN = None
_PROTO_OUT = None
_NONCE = ""
_SEQ = 0
_MAX_BYTES = {int(MAX_ACTION_MSG_BYTES)}
_SPECS = json.loads({json.dumps(inner_json)})


class _TurnEndedSignal(BaseException):
    """Internal control-flow signal raised when a turn-ending action succeeds."""

    def __init__(self, receipt: dict) -> None:
        super().__init__("turn_ended")
        self.receipt = receipt


def _configure(proto_in, proto_out, nonce: str) -> None:
    global _PROTO_IN, _PROTO_OUT, _NONCE, _SEQ
    _PROTO_IN = proto_in
    _PROTO_OUT = proto_out
    _NONCE = nonce
    _SEQ = 0


def _call_action(name: str, args: dict):
    global _SEQ
    if _PROTO_IN is None or _PROTO_OUT is None:
        raise RuntimeError("Environment actions are unavailable outside an active session")
    with _LOCK:
        _SEQ += 1
        seq = _SEQ
        frame = {{
            "type": "action_call",
            "nonce": _NONCE,
            "seq": seq,
            "name": name,
            "args": args,
        }}
        wire = json.dumps(frame, ensure_ascii=False, default=str)
        if len(wire.encode("utf-8")) > _MAX_BYTES:
            return {{"ok": False, "error": f"Action payload exceeds {{_MAX_BYTES}} byte limit"}}
        _PROTO_OUT.write(wire + "\\n")
        _PROTO_OUT.flush()
        raw = _PROTO_IN.readline()
        if not raw:
            raise RuntimeError("Host action bridge closed unexpectedly")
        reply = json.loads(raw)
        if reply.get("type") != "action_response" or reply.get("nonce") != _NONCE or reply.get("seq") != seq:
            raise RuntimeError("Protocol mismatch on host action response")
        receipt = reply["receipt"]
        if receipt.get("ended_turn"):
            raise _TurnEndedSignal(receipt)
        return receipt.get("output")


def _make_wrapper(spec: dict):
    name = spec["name"]
    schema = spec.get("input_schema") or {{}}
    props = list((schema.get("properties") or {{}}).keys())
    required = list(schema.get("required") or [])

    def _wrapper(*positional, **kwargs):
        if positional:
            if len(positional) > len(props):
                raise TypeError(f"{{name}}() takes at most {{len(props)}} positional argument(s)")
            for idx, val in enumerate(positional):
                key = props[idx]
                if key in kwargs:
                    raise TypeError(f"{{name}}() got multiple values for argument {{key!r}}")
                kwargs[key] = val
        missing = [req for req in required if req not in kwargs]
        if missing:
            raise TypeError(f"{{name}}() missing required argument(s): {{', '.join(missing)}}")
        return _call_action(name, kwargs)

    _wrapper.__name__ = name
    _wrapper.__doc__ = spec.get("description") or f"Invoke scenario action {{name}}."
    return _wrapper


EXPORTED_ACTIONS = {{spec["name"]: _make_wrapper(spec) for spec in _SPECS}}
if "post_message" in EXPORTED_ACTIONS and "final_answer" not in EXPORTED_ACTIONS:
    EXPORTED_ACTIONS["final_answer"] = EXPORTED_ACTIONS["post_message"]
'''


def _guest_repl_worker_source(nonce: str, max_output_chars: int, *,
                              work: str = "/work", tmp: str = "/tmp") -> str:
    return f'''"""Persistent isolated Python REPL worker communicating over private protocol FDs."""
from __future__ import annotations

import ast
import json
import os
import sys
import traceback

_NONCE = {nonce!r}
_MAX_OUT = {int(max_output_chars)}
_WORK = {work!r}
_TMP = {tmp!r}


def _read_bounded(path: str, limit: int) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read(limit + 1024)
    except Exception:
        return ""


def _exec_step(code: str, ns: dict) -> tuple[bool, bool, bool]:
    """Execute one REPL step in ns; returns (ok, ended_turn, ended_episode)."""
    from env_actions import _TurnEndedSignal

    try:
        tree = ast.parse(code, filename="<codeact>", mode="exec")
    except SyntaxError:
        traceback.print_exc(file=sys.stderr)
        return False, False, False

    try:
        if tree.body and isinstance(tree.body[-1], ast.Expr):
            prefix = ast.Module(body=tree.body[:-1], type_ignores=[])
            if prefix.body:
                exec(compile(prefix, "<codeact>", "exec"), ns, ns)
            val = eval(compile(ast.Expression(tree.body[-1].value), "<codeact>", "eval"), ns, ns)
            if val is not None:
                ns["_"] = val
                print(repr(val))
        else:
            exec(compile(tree, "<codeact>", "exec"), ns, ns)
        return True, False, False
    except _TurnEndedSignal as sig:
        return True, bool(sig.receipt.get("ended_turn", True)), bool(sig.receipt.get("ended_episode", False))
    except SystemExit as exc:
        rc = exc.code
        if rc not in (None, 0):
            sys.stderr.write(f"SystemExit: {{rc}}\\n")
            return False, False, False
        return True, False, False
    except BaseException:
        traceback.print_exc(file=sys.stderr)
        return False, False, False


def main() -> None:
    proto_in_fd = os.dup(0)
    proto_out_fd = os.dup(1)
    proto_in = os.fdopen(proto_in_fd, "r", encoding="utf-8", errors="replace")
    proto_out = os.fdopen(proto_out_fd, "w", encoding="utf-8", buffering=1)

    devnull_fd = os.open("/dev/null", os.O_RDONLY)
    out_fd = os.open(_TMP + "/_step_stdout.txt", os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
    err_fd = os.open(_TMP + "/_step_stderr.txt", os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
    os.dup2(devnull_fd, 0)
    os.dup2(out_fd, 1)
    os.dup2(err_fd, 2)
    os.close(devnull_fd)
    os.close(out_fd)
    os.close(err_fd)
    sys.stdin = os.fdopen(0, "r", encoding="utf-8", errors="replace")
    sys.stdout = os.fdopen(1, "w", encoding="utf-8", buffering=1)
    sys.stderr = os.fdopen(2, "w", encoding="utf-8", buffering=1)

    sys.path.extend([_WORK + "/_action_bridge", _WORK])
    import env_actions
    env_actions._configure(proto_in, proto_out, _NONCE)

    repl_ns = {{"__name__": "__main__", **env_actions.EXPORTED_ACTIONS}}

    while True:
        raw = proto_in.readline()
        if not raw:
            break
        req = json.loads(raw)
        if req.get("nonce") != _NONCE:
            break
        rtype = req.get("type")
        if rtype == "shutdown":
            break
        if rtype != "exec":
            continue
        step_seq = req.get("seq")
        code = str(req.get("code") or "")

        # Reset per-step capture buffers before running user code.
        for fd in (1, 2):
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)

        ok, ended_turn, ended_episode = _exec_step(code, repl_ns)
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass

        u_out = _read_bounded(_TMP + "/_step_stdout.txt", _MAX_OUT)
        u_err = _read_bounded(_TMP + "/_step_stderr.txt", _MAX_OUT)
        done = {{
            "type": "step_done",
            "nonce": _NONCE,
            "seq": step_seq,
            "ok": ok,
            "ended_turn": ended_turn,
            "ended_episode": ended_episode,
            "stdout": u_out,
            "stderr": u_err,
        }}
        proto_out.write(json.dumps(done, ensure_ascii=False) + "\\n")
        proto_out.flush()


if __name__ == "__main__":
    main()
'''


def _run_action_with_timeout(
    action_handler: Callable[[str, dict[str, Any]], dict[str, Any]],
    name: str,
    arguments: dict[str, Any],
    timeout_s: float,
) -> dict[str, Any]:
    """Run host action handler on a contextvars-preserving helper thread."""
    box: dict[str, Any] = {}
    done = threading.Event()

    def _target() -> None:
        try:
            box["result"] = action_handler(name, arguments)
        except BaseException as exc:  # noqa: BLE001
            box["exc"] = exc
        finally:
            done.set()

    ctx = contextvars.copy_context()
    thread = threading.Thread(target=ctx.run, args=(_target,), daemon=True)
    thread.start()
    if not done.wait(timeout=max(0.05, float(timeout_s))):
        return {
            "ok": False,
            "ended_turn": False,
            "ended_episode": False,
            "output": f"ERROR: Host action {name!r} timed out after {timeout_s:.1f}s.",
        }
    if "exc" in box:
        exc = box["exc"]
        return {
            "ok": False,
            "ended_turn": False,
            "ended_episode": False,
            "output": f"ERROR: {type(exc).__name__}: {exc}"[:1000],
        }
    return dict(box["result"])


class _LockedSemaphoreContext:
    """Acquire a semaphore on enter, temporarily release around host callbacks, and clean up on exit."""

    def __init__(self, semaphore: Any) -> None:
        self._sem = semaphore
        self._held = False

    def __enter__(self) -> "_LockedSemaphoreContext":
        if self._sem is not None:
            self._sem.acquire()
            self._held = True
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._sem is not None and self._held:
            self._sem.release()
            self._held = False

    def release_temporarily(self) -> None:
        if self._sem is not None and self._held:
            self._sem.release()
            self._held = False

    def reacquire(self) -> None:
        if self._sem is not None and not self._held:
            self._sem.acquire()
            self._held = True


class DockerCodeActSession(TurnCodeSession):
    """Stateful per-turn isolated Docker Python REPL session with host action RPC."""

    def __init__(
        self,
        *,
        action_specs: Sequence[ActionSpec],
        action_handler: Callable[[str, dict[str, Any]], dict[str, Any]],
        budget: WorkspaceLimits = DEFAULT_WORKSPACE_LIMITS,
        files: dict[str, bytes] | None = None,
        semaphore: Any = None,
        action_timeout_s: float = 120.0,
        on_activity: Callable[[str], Any] | None = None,
        infrastructure_errors: list[str] | None = None,
    ) -> None:
        self.action_specs = tuple(action_specs)
        self.action_handler = action_handler
        self.budget = budget
        self.initial_files = dict(files or {})
        self.semaphore = semaphore
        self.action_timeout_s = float(action_timeout_s)
        self.on_activity = on_activity
        self.infrastructure_errors = infrastructure_errors if infrastructure_errors is not None else []

        self._nonce = secrets.token_hex(16)
        self._sandbox: IsolatedDockerSandbox | None = None
        self._proc: subprocess.Popen[str] | None = None
        self._line_queue: queue.Queue[str | None] | None = None
        self._reader_thread: threading.Thread | None = None
        self._step_seq = 0
        self._action_seq = 0
        self._closed = False
        self._broken = False

    def _activity(self, kind: str):
        if self.on_activity is not None:
            return self.on_activity(kind)
        return nullcontext()

    def _ensure_started(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        if self._closed:
            raise RuntimeError("DockerCodeActSession is already closed")
        if self._proc is not None:
            raise RuntimeError("Guest exited between steps, refusing to reset private state")
        sandbox, proc = self._launch()
        self._attach(sandbox, proc)

    def _payload(self, **paths):
        payload = dict(self.initial_files)
        payload[f"{ACTION_BRIDGE_DIR}/env_actions.py"] = _guest_env_actions_source(self.action_specs).encode("utf-8")
        payload[f"{ACTION_BRIDGE_DIR}/_worker.py"] = _guest_repl_worker_source(
            self._nonce, self.budget.max_tool_output_chars, **paths
        ).encode("utf-8")
        return payload

    def _launch(self):
        status = check_docker_sandbox_ready(self.budget.docker_image)
        if not status.get("ready"):
            reason = str(status.get("reason") or "Docker sandbox unavailable")
            self.infrastructure_errors.append(reason)
            raise DockerSandboxUnavailableError(f"Refusing host execution because Docker sandbox is not ready: {reason}")

        payload = self._payload()
        sandbox = IsolatedDockerSandbox(
            image=self.budget.docker_image,
            name_prefix="socialexec_codeact",
            cpus="1.0",
            memory="512m",
            pids_limit=64,
            work_tmpfs_mb=64,
            tmp_tmpfs_mb=32,
            default_timeout_s=self.budget.python_timeout_s,
            max_output_chars=self.budget.max_tool_output_chars,
        )
        try:
            sandbox.start()
            inject_raw_tar(sandbox, payload, directories=(ACTION_BRIDGE_DIR,))
            cmd = [
                "docker",
                "exec",
                "-i",
                "-u",
                "1000:1000",
                "-w",
                "/work",
                sandbox.container_name,
                "python3",
                "-I",
                "-B",
                f"/work/{ACTION_BRIDGE_DIR}/_worker.py",
            ]
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            assert proc.stdin is not None and proc.stdout is not None
        except Exception as exc:
            self.infrastructure_errors.append(f"{type(exc).__name__}: {exc}")
            sandbox.cleanup()
            raise

        return sandbox, proc

    def _attach(self, sandbox, proc) -> None:
        line_q: queue.Queue[str | None] = queue.Queue()

        def _reader() -> None:
            try:
                assert proc.stdout is not None
                for raw in proc.stdout:
                    line_q.put(raw)
            finally:
                line_q.put(None)

        reader_thread = threading.Thread(target=_reader, daemon=True)
        reader_thread.start()

        self._sandbox = sandbox
        self._proc = proc
        self._line_queue = line_q
        self._reader_thread = reader_thread

    def run_code(self, code: str, *, timeout_s: float | None = None) -> dict[str, Any]:
        if self._closed or self._broken:
            return {
                "ok": False,
                "stdout": "",
                "stderr": "CodeAct session is closed or broken.",
                "timed_out": False,
                "sandbox_error": True,
                "ended_turn": False,
                "ended_episode": False,
                "actions": [],
            }
        raw_bytes = code.encode("utf-8")
        if len(raw_bytes) > self.budget.max_file_bytes:
            return {
                "ok": False,
                "stdout": "",
                "stderr": f"Code block exceeds max_file_bytes ({self.budget.max_file_bytes}).",
                "timed_out": False,
                "sandbox_error": False,
                "ended_turn": False,
                "ended_episode": False,
                "actions": [],
            }

        exec_timeout_s = min(float(timeout_s or self.budget.python_timeout_s), float(self.budget.python_timeout_s))
        t_start = time.perf_counter()

        with self._activity("docker_wait"):
            with _LockedSemaphoreContext(self.semaphore) as sem_ctx:
                self._ensure_started()
                assert self._proc is not None and self._proc.stdin is not None and self._line_queue is not None
                return self._run_step_locked(code, exec_timeout_s=exec_timeout_s, sem_ctx=sem_ctx, t_start=t_start)

    def _run_step_locked(
        self,
        code: str,
        *,
        exec_timeout_s: float,
        sem_ctx: _LockedSemaphoreContext,
        t_start: float,
    ) -> dict[str, Any]:
        assert self._proc is not None and self._proc.stdin is not None and self._line_queue is not None
        self._step_seq += 1
        step_seq = self._step_seq
        step_actions: list[dict[str, Any]] = []
        python_exec_s = 0.0
        action_wait_s = 0.0
        timed_out = False
        protocol_error: str | None = None
        done_frame: dict[str, Any] | None = None

        with self._activity("python"):
            req = {"type": "exec", "nonce": self._nonce, "seq": step_seq, "code": code}
            try:
                self._proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
                self._proc.stdin.flush()
            except OSError as exc:
                self._broken = True
                msg = f"Failed writing to CodeAct worker: {exc}"
                self.infrastructure_errors.append(msg)
                return {
                    "ok": False,
                    "stdout": "",
                    "stderr": msg,
                    "timed_out": False,
                    "sandbox_error": True,
                    "ended_turn": False,
                    "ended_episode": False,
                    "actions": step_actions,
                    "elapsed_s": round(time.perf_counter() - t_start, 4),
                }

            while True:
                remaining = exec_timeout_s - python_exec_s
                if remaining <= 0:
                    timed_out = True
                    break
                wait_t0 = time.perf_counter()
                try:
                    line = self._line_queue.get(timeout=remaining)
                except queue.Empty:
                    python_exec_s += time.perf_counter() - wait_t0
                    timed_out = True
                    break
                python_exec_s += time.perf_counter() - wait_t0

                if line is None:
                    break
                if len(line.encode("utf-8")) > MAX_ACTION_MSG_BYTES + 2 * self.budget.max_tool_output_chars + 4096:
                    protocol_error = "Bridge frame exceeded maximum allowed size"
                    break
                try:
                    frame = json.loads(line)
                except json.JSONDecodeError:
                    protocol_error = "Malformed non-JSON frame on CodeAct action bridge"
                    break
                if not isinstance(frame, dict) or frame.get("nonce") != self._nonce:
                    protocol_error = "Invalid bridge frame nonce"
                    break
                ftype = frame.get("type")
                if ftype == "step_done":
                    if frame.get("seq") != step_seq:
                        protocol_error = f"Mismatched step_done seq={frame.get('seq')!r} (expected {step_seq})"
                        break
                    done_frame = frame
                    break
                if ftype == "action_call":
                    seq = frame.get("seq")
                    if type(seq) is not int or seq != self._action_seq + 1:
                        protocol_error = f"Out-of-order action seq={seq!r} (expected {self._action_seq + 1})"
                        break
                    self._action_seq = seq
                    action_name = str(frame.get("name") or "")
                    action_args = frame.get("args") if isinstance(frame.get("args"), dict) else {}
                    if len(step_actions) >= MAX_ACTIONS_PER_STEP:
                        receipt = {
                            "ok": False,
                            "ended_turn": False,
                            "ended_episode": False,
                            "output": f"ERROR: Exceeded maximum {MAX_ACTIONS_PER_STEP} actions in one code step.",
                        }
                    else:
                        a_t0 = time.perf_counter()
                        # CRITICAL: release docker_semaphore while running host action callbacks
                        # (e.g. NativeDockerRunner tests) so docker_concurrency=1 cannot deadlock.
                        sem_ctx.release_temporarily()
                        try:
                            receipt = _run_action_with_timeout(
                                self.action_handler,
                                action_name,
                                action_args,
                                self.action_timeout_s,
                            )
                        finally:
                            sem_ctx.reacquire()
                        action_wait_s += time.perf_counter() - a_t0
                    step_actions.append({"name": action_name, "args": action_args, "receipt": receipt})
                    resp_frame = {
                        "type": "action_response",
                        "nonce": self._nonce,
                        "seq": seq,
                        "receipt": receipt,
                    }
                    try:
                        self._proc.stdin.write(json.dumps(resp_frame, ensure_ascii=False, default=str) + "\n")
                        self._proc.stdin.flush()
                    except OSError:
                        protocol_error = "Broken pipe writing action response"
                        break
                else:
                    protocol_error = f"Unknown bridge frame type: {ftype!r}"
                    break

        if timed_out or protocol_error or done_frame is None:
            self._broken = True
            try:
                self._proc.kill()
            except OSError:
                pass
            if protocol_error:
                self.infrastructure_errors.append(protocol_error)
            elif done_frame is None and not timed_out:
                err_txt = ""
                try:
                    err_txt = (self._proc.stderr.read() or "")[:1000] if self._proc.stderr else ""
                except Exception:
                    pass
                self.infrastructure_errors.append(err_txt or "CodeAct worker exited without step_done")
            err_msg = (
                f"Code step exceeded {exec_timeout_s:.1f}s timeout."
                if timed_out
                else f"Bridge protocol violation: {protocol_error}"
                if protocol_error
                else "CodeAct worker exited unexpectedly."
            )
            return {
                "ok": False,
                "stdout": "",
                "stderr": err_msg,
                "timed_out": timed_out,
                "sandbox_error": not timed_out,
                "error_message": None if timed_out else err_msg,
                "ended_turn": False,
                "ended_episode": False,
                "actions": step_actions,
                "elapsed_s": round(time.perf_counter() - t_start, 4),
                "python_exec_s": round(python_exec_s, 4),
                "action_wait_s": round(action_wait_s, 4),
            }

        stdout, tr1 = truncate_text(str(done_frame.get("stdout") or ""), self.budget.max_tool_output_chars)
        stderr, tr2 = truncate_text(str(done_frame.get("stderr") or ""), self.budget.max_tool_output_chars // 2)
        return {
            "ok": bool(done_frame.get("ok")),
            "stdout": stdout,
            "stderr": stderr,
            "truncated": tr1 or tr2,
            "timed_out": False,
            "sandbox_error": False,
            "ended_turn": bool(done_frame.get("ended_turn")),
            "ended_episode": bool(done_frame.get("ended_episode")),
            "actions": step_actions,
            "elapsed_s": round(time.perf_counter() - t_start, 4),
            "python_exec_s": round(python_exec_s, 4),
            "action_wait_s": round(action_wait_s, 4),
        }

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._proc is not None:
            try:
                if self._proc.poll() is None and self._proc.stdin is not None:
                    self._proc.stdin.write(json.dumps({"type": "shutdown", "nonce": self._nonce}) + "\n")
                    self._proc.stdin.flush()
                    self._proc.stdin.close()
            except OSError:
                pass
            try:
                self._proc.wait(timeout=3)
            except Exception:
                try:
                    self._proc.kill()
                    self._proc.wait(timeout=3)
                except Exception:
                    pass
            self._proc = None
        if self._sandbox is not None:
            cleaned = self._sandbox.cleanup()
            self._sandbox = None
            if not cleaned:
                self.infrastructure_errors.append("Failed to remove CodeAct Docker container")
                raise DockerSandboxUnavailableError("Failed to verify removal of CodeAct container")


@dataclass
class DockerActionPythonExecutor(ActionBridgedPythonExecutor):
    """Isolated Docker executor implementing ActionBridgedPythonExecutor."""

    limits: WorkspaceLimits = field(default_factory=lambda: DEFAULT_WORKSPACE_LIMITS)
    semaphore: Any = None
    on_activity: Callable[[str], Any] | None = None
    infrastructure_errors: list[str] = field(default_factory=list)

    def _activity(self, kind: str):
        if self.on_activity is not None:
            return self.on_activity(kind)
        return nullcontext()

    def execute_oneshot(
        self,
        *,
        code: str,
        files: dict[str, bytes] | None = None,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        executor = DockerPythonExecutor(self.limits)
        try:
            with self._activity("docker_wait"):
                with self.semaphore if self.semaphore is not None else nullcontext():
                    with self._activity("python"):
                        result = executor.execute(files=dict(files or {}), code=code, timeout_s=timeout_s)
        except WorkspaceValidationError:
            raise
        except Exception as exc:
            self.infrastructure_errors.append(f"{type(exc).__name__}: {exc}")
            raise
        if result.get("sandbox_error"):
            detail = str(result.get("error_message") or result.get("stderr") or "sandbox error")[:2000]
            self.infrastructure_errors.append(detail)
        return result

    def open_session(
        self,
        *,
        action_specs: Sequence[ActionSpec],
        action_handler: Callable[[str, dict[str, Any]], dict[str, Any]],
        files: dict[str, bytes] | None = None,
        action_timeout_s: float = 120.0,
    ) -> DockerCodeActSession:
        return DockerCodeActSession(
            action_specs=action_specs,
            action_handler=action_handler,
            budget=self.limits,
            files=files,
            semaphore=self.semaphore,
            action_timeout_s=action_timeout_s,
            on_activity=self.on_activity,
            infrastructure_errors=self.infrastructure_errors,
        )


__all__ = [
    "ACTION_BRIDGE_DIR",
    "DockerActionPythonExecutor",
    "DockerCodeActSession",
    "MAX_ACTION_MSG_BYTES",
    "MAX_ACTIONS_PER_STEP",
]
