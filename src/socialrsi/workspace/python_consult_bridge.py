"""Restricted bidirectional host-guest consult channel for isolated Docker Python execution.

Security & isolation invariants:
- Container runs with --network none, --read-only, --cap-drop ALL, --user 1000:1000, zero host mounts,
  zero credentials, and zero Docker socket access.
- Before user code executes, the guest bootstrap duplicates FDs 0/1 to private protocol pipes and
  redirects OS FDs 0/1/2 (user stdin/stdout/stderr) to /dev/null and /tmp capture files. Normal user
  stdout/stderr physically cannot forge or spoof a trusted model receipt.
- Host enforces per-execution nonce, monotonic sequence numbers, message size caps, and separate
  timers for Python execution vs model waiting (waiting for the model never exhausts Python exec timeout).
- Only `private/` files are extracted back; `_social_bridge/` is never persisted.
"""
from __future__ import annotations

import contextvars
import json
import queue
import secrets
import subprocess
import threading
import time
from typing import Any, Callable

from socialrsi.workspace.errors import DockerSandboxUnavailableError, WorkspaceValidationError
from socialrsi.workspace.paths import extract_tar, sanitize_workspace_rel_path, truncate_text
from socialrsi.workspace.sandbox import (
    DEFAULT_WORKSPACE_LIMITS,
    IsolatedDockerSandbox,
    check_docker_sandbox_ready,
    inject_raw_tar,
)

BRIDGE_DIR = "_social_bridge"
MAX_BRIDGE_MSG_BYTES = 32 * 1024
MAX_CONSULT_REQUESTS_PER_RUN = 16


def _guest_social_module_source() -> str:
    return '''"""Host-bridged consultation API available inside isolated Python workspace."""
from __future__ import annotations

import json
import threading

_LOCK = threading.Lock()
_PROTO_IN = None
_PROTO_OUT = None
_NONCE = ""
_SEQ = 0
_MAX_BYTES = 32768


def _configure(proto_in, proto_out, nonce: str, max_bytes: int) -> None:
    global _PROTO_IN, _PROTO_OUT, _NONCE, _MAX_BYTES
    _PROTO_IN = proto_in
    _PROTO_OUT = proto_out
    _NONCE = nonce
    _MAX_BYTES = max_bytes


def consult(target: str, candidate: str, assumptions=None) -> dict:
    """Send one structured consult request to the host and return its verified receipt."""
    global _SEQ
    if _PROTO_IN is None or _PROTO_OUT is None:
        raise RuntimeError("social.consult is unavailable outside a bridged session")
    with _LOCK:
        _SEQ += 1
        seq = _SEQ
        frame = {
            "type": "consult_request",
            "nonce": _NONCE,
            "seq": seq,
            "target": target,
            "candidate": candidate,
            "assumptions": [] if assumptions is None else assumptions,
        }
        wire = json.dumps(frame, ensure_ascii=False)
        if len(wire.encode("utf-8")) > _MAX_BYTES:
            return {
                "ok": False,
                "reason": "message_too_large",
                "error": f"Consult request exceeds {_MAX_BYTES} byte limit.",
            }
        _PROTO_OUT.write(wire + "\\n")
        _PROTO_OUT.flush()
        raw = _PROTO_IN.readline()
        if not raw:
            raise RuntimeError("Host consult channel closed unexpectedly")
        reply = json.loads(raw)
        if reply.get("type") != "consult_response" or reply.get("nonce") != _NONCE or reply.get("seq") != seq:
            raise RuntimeError("Protocol mismatch on host consult response")
        return reply["payload"]
'''


def _guest_runner_source(nonce: str, max_output_chars: int) -> str:
    return f'''"""Guest bootstrap isolating user stdout/stderr from the host consult protocol pipe."""
from __future__ import annotations

import json
import os
import runpy
import sys
import traceback

_NONCE = {nonce!r}
_MAX_OUT = {int(max_output_chars)}
_MAX_MSG = {int(MAX_BRIDGE_MSG_BYTES)}


def main() -> None:
    proto_in_fd = os.dup(0)
    proto_out_fd = os.dup(1)
    proto_in = os.fdopen(proto_in_fd, "r", encoding="utf-8", errors="replace")
    proto_out = os.fdopen(proto_out_fd, "w", encoding="utf-8", buffering=1)

    # Redirect OS FDs 0, 1, 2 BEFORE loading user code so print()/C-stdout cannot touch protocol FDs.
    devnull_fd = os.open("/dev/null", os.O_RDONLY)
    out_fd = os.open("/tmp/_user_stdout.txt", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    err_fd = os.open("/tmp/_user_stderr.txt", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.dup2(devnull_fd, 0)
    os.dup2(out_fd, 1)
    os.dup2(err_fd, 2)
    os.close(devnull_fd)
    os.close(out_fd)
    os.close(err_fd)
    sys.stdin = os.fdopen(0, "r", encoding="utf-8", errors="replace")
    sys.stdout = os.fdopen(1, "w", encoding="utf-8", buffering=1)
    sys.stderr = os.fdopen(2, "w", encoding="utf-8", buffering=1)

    sys.path.extend(["/work/_social_bridge", "/work/task", "/work/private", "/work"])
    import social
    social._configure(proto_in, proto_out, _NONCE, _MAX_MSG)

    target = sys.argv[1]
    sys.argv = [target]
    rc = 0
    try:
        runpy.run_path(target, run_name="__main__")
    except SystemExit as exc:
        code = exc.code
        if code is None:
            rc = 0
        elif isinstance(code, int):
            rc = code
        else:
            sys.stderr.write(str(code) + "\\n")
            rc = 1
    except BaseException:
        traceback.print_exc(file=sys.stderr)
        rc = 1
    finally:
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass
        try:
            with open("/tmp/_user_stdout.txt", "r", encoding="utf-8", errors="replace") as f:
                u_out = f.read(_MAX_OUT + 1024)
        except Exception:
            u_out = ""
        try:
            with open("/tmp/_user_stderr.txt", "r", encoding="utf-8", errors="replace") as f:
                u_err = f.read(_MAX_OUT + 1024)
        except Exception:
            u_err = ""
        done = {{
            "type": "done",
            "nonce": _NONCE,
            "exit_code": rc,
            "stdout": u_out,
            "stderr": u_err,
        }}
        proto_out.write(json.dumps(done, ensure_ascii=False) + "\\n")
        proto_out.flush()
        proto_out.close()
        proto_in.close()


if __name__ == "__main__":
    main()
'''


def _run_consult_with_timeout(
    consult_handler: Callable[[dict[str, Any]], dict[str, Any]],
    req: dict[str, Any],
    timeout_s: float,
) -> dict[str, Any]:
    """Run host consult handler with a separate model-wait timeout (distinct from Python exec timeout)."""
    box: dict[str, Any] = {}
    done = threading.Event()

    def _target() -> None:
        try:
            box["result"] = consult_handler(req)
        except BaseException as exc:  # noqa: BLE001
            box["exc"] = exc
        finally:
            done.set()

    # Host consults must retain the episode/request scope used by accounting,
    # transport selection, and budget admission in the calling thread.
    ctx = contextvars.copy_context()
    t = threading.Thread(target=ctx.run, args=(_target,), daemon=True)
    t.start()
    if not done.wait(timeout=max(0.05, float(timeout_s))):
        return {
            "ok": False,
            "reason": "consult_timeout",
            "error": f"Model consult timed out after {timeout_s:.1f}s.",
        }
    if "exc" in box:
        exc = box["exc"]
        return {
            "ok": False,
            "reason": "consult_error",
            "error": f"{type(exc).__name__}: {exc}"[:1000],
        }
    return box["result"]


def execute_bridged_python(
    *,
    files: dict[str, bytes],
    consult_handler: Callable[[dict[str, Any]], dict[str, Any]],
    budget: Any = DEFAULT_WORKSPACE_LIMITS,
    code: str | None = None,
    script_path: str | None = None,
    timeout_s: float | None = None,
    consult_timeout_s: float = 120.0,
    cancel_event: threading.Event | None = None,
    extra_readonly_files: dict[str, bytes] | None = None,
) -> dict[str, Any]:
    """Execute Python in an ephemeral --network none Docker container with bridged host consult."""
    status = check_docker_sandbox_ready(budget.docker_image)
    if not status.get("ready"):
        raise DockerSandboxUnavailableError(
            f"Refusing host execution because Docker sandbox is not ready: {status.get('reason')}"
        )

    if (code is None and not script_path) or (code is not None and script_path):
        raise WorkspaceValidationError("Provide exactly one of `code` or `script_path`.")

    exec_timeout_s = min(float(timeout_s or budget.python_timeout_s), float(budget.python_timeout_s))
    inject_payload = dict(files)
    if extra_readonly_files:
        for k, v in extra_readonly_files.items():
            inject_payload[k] = v

    if code is not None:
        raw_code = code.encode("utf-8")
        if len(raw_code) > budget.max_file_bytes:
            raise WorkspaceValidationError(f"Inline code exceeds max_file_bytes ({budget.max_file_bytes})")
        target_rel = "_p13_inline_run.py"
        inject_payload[target_rel] = raw_code
    else:
        target_rel = sanitize_workspace_rel_path(str(script_path), (".py",))
        if target_rel not in inject_payload:
            raise FileNotFoundError(f"Script not found in workspace: {target_rel}")

    nonce = secrets.token_hex(16)
    inject_payload[f"{BRIDGE_DIR}/social.py"] = _guest_social_module_source().encode("utf-8")
    inject_payload[f"{BRIDGE_DIR}/_runner.py"] = _guest_runner_source(nonce, budget.max_tool_output_chars).encode("utf-8")

    sandbox = IsolatedDockerSandbox(
        image=budget.docker_image,
        name_prefix="socialexec_pyb",
        cpus="1.0",
        memory="512m",
        pids_limit=64,
        work_tmpfs_mb=64,
        tmp_tmpfs_mb=32,
        default_timeout_s=exec_timeout_s,
        max_output_chars=budget.max_tool_output_chars,
    )
    posture: dict[str, Any] | None = None
    proc: subprocess.Popen[str] | None = None
    consult_calls = 0
    consult_wait_s = 0.0
    python_exec_s = 0.0
    t_total_start = time.perf_counter()

    try:
        posture = sandbox.start()
        inject_raw_tar(sandbox, inject_payload, directories=("task", "private", BRIDGE_DIR))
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
            f"/work/{BRIDGE_DIR}/_runner.py",
            f"./{target_rel}",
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
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None

        line_queue: queue.Queue[str | None] = queue.Queue()

        def _reader() -> None:
            try:
                assert proc is not None and proc.stdout is not None
                for raw in proc.stdout:
                    line_queue.put(raw)
            finally:
                line_queue.put(None)

        reader_thread = threading.Thread(target=_reader, daemon=True)
        reader_thread.start()

        expected_seq = 0
        done_frame: dict[str, Any] | None = None
        timed_out = False
        cancelled = False
        protocol_error: str | None = None

        while True:
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break
            remaining = exec_timeout_s - python_exec_s
            if remaining <= 0:
                timed_out = True
                break
            poll_slice = min(remaining, 0.2) if cancel_event is not None else remaining
            wait_t0 = time.perf_counter()
            try:
                line = line_queue.get(timeout=poll_slice)
            except queue.Empty:
                python_exec_s += time.perf_counter() - wait_t0
                continue
            python_exec_s += time.perf_counter() - wait_t0

            if line is None:
                break
            if len(line.encode("utf-8")) > MAX_BRIDGE_MSG_BYTES + 2 * budget.max_tool_output_chars + 4096:
                protocol_error = "Bridge frame exceeded maximum allowed size"
                break
            try:
                frame = json.loads(line)
            except json.JSONDecodeError:
                protocol_error = "Malformed non-JSON frame on bridge protocol pipe"
                break
            if not isinstance(frame, dict) or frame.get("nonce") != nonce:
                protocol_error = "Invalid bridge frame nonce"
                break
            ftype = frame.get("type")
            if ftype == "done":
                done_frame = frame
                break
            if ftype == "consult_request":
                seq = frame.get("seq")
                if type(seq) is not int or seq != expected_seq + 1:
                    protocol_error = f"Out-of-order or duplicate consult seq={seq!r} (expected {expected_seq + 1})"
                    break
                expected_seq = seq
                if len(line.encode("utf-8")) > MAX_BRIDGE_MSG_BYTES:
                    reply_payload = {
                        "ok": False,
                        "reason": "message_too_large",
                        "error": f"Consult request exceeds {MAX_BRIDGE_MSG_BYTES} byte limit.",
                    }
                elif consult_calls >= MAX_CONSULT_REQUESTS_PER_RUN:
                    reply_payload = {
                        "ok": False,
                        "reason": "consult_call_limit_exceeded",
                        "error": f"Exceeded maximum {MAX_CONSULT_REQUESTS_PER_RUN} consult attempts in one execution.",
                    }
                else:
                    consult_calls += 1
                    # Python exec timer is PAUSED while waiting for the host consult handler!
                    c_t0 = time.perf_counter()
                    reply_payload = _run_consult_with_timeout(
                        consult_handler,
                        {
                            "seq": seq,
                            "target": frame.get("target"),
                            "candidate": frame.get("candidate"),
                            "assumptions": frame.get("assumptions"),
                        },
                        consult_timeout_s,
                    )
                    consult_wait_s += time.perf_counter() - c_t0
                response_frame = {
                    "type": "consult_response",
                    "nonce": nonce,
                    "seq": seq,
                    "payload": reply_payload,
                }
                try:
                    proc.stdin.write(json.dumps(response_frame, ensure_ascii=False) + "\n")
                    proc.stdin.flush()
                except OSError:
                    break
            else:
                protocol_error = f"Unknown bridge frame type: {ftype!r}"
                break

        if timed_out or cancelled or protocol_error:
            try:
                proc.kill()
            except OSError:
                pass
            proc.wait(timeout=5)
            reason = (
                "Execution cancelled by host."
                if cancelled
                else f"Python execution exceeded {exec_timeout_s:.1f}s timeout (excluding {consult_wait_s:.2f}s model wait)."
                if timed_out
                else f"Bridge protocol violation: {protocol_error}"
            )
            return {
                "ok": False,
                "exit_code": None,
                "timed_out": timed_out,
                "cancelled": cancelled,
                "truncated": False,
                "elapsed_s": round(time.perf_counter() - t_total_start, 4),
                "python_exec_s": round(python_exec_s, 4),
                "consult_wait_s": round(consult_wait_s, 4),
                "consult_calls": consult_calls,
                "stdout": "",
                "stderr": reason,
                "sandbox_error": False if (timed_out or cancelled) else True,
                "error_message": None if (timed_out or cancelled) else protocol_error,
                "security_posture": posture,
                "updated_files": {},
            }

        try:
            proc.stdin.close()
        except OSError:
            pass
        proc_rc = proc.wait(timeout=5)
        raw_host_stderr = proc.stderr.read() or ""

        if done_frame is None:
            return {
                "ok": False,
                "exit_code": proc_rc,
                "timed_out": False,
                "cancelled": False,
                "truncated": False,
                "elapsed_s": round(time.perf_counter() - t_total_start, 4),
                "python_exec_s": round(python_exec_s, 4),
                "consult_wait_s": round(consult_wait_s, 4),
                "consult_calls": consult_calls,
                "stdout": "",
                "stderr": raw_host_stderr[: budget.max_tool_output_chars // 2],
                "sandbox_error": True,
                "error_message": "Bridged Python process exited without completion frame",
                "security_posture": posture,
                "updated_files": {},
            }

        exit_code = int(done_frame.get("exit_code", proc_rc))
        stdout, tr1 = truncate_text(str(done_frame.get("stdout") or ""), budget.max_tool_output_chars)
        stderr, tr2 = truncate_text(str(done_frame.get("stderr") or ""), budget.max_tool_output_chars // 2)

        # Extract ONLY private/ (and task/ if present), never _social_bridge/
        tar_proc = subprocess.run(
            ["docker", "exec", "-u", "1000:1000", "-w", "/work", sandbox.container_name, "tar", "-cf", "-", "."],
            capture_output=True,
            timeout=15,
            check=True,
        )
        try:
            extracted_all = extract_tar(tar_proc.stdout)
        except ValueError as exc:
            raise WorkspaceValidationError(str(exc)) from exc
        extracted = {k: v for k, v in extracted_all.items() if k.startswith(("private/", "task/"))}

        return {
            "ok": exit_code == 0,
            "exit_code": exit_code,
            "timed_out": False,
            "cancelled": False,
            "truncated": tr1 or tr2,
            "elapsed_s": round(time.perf_counter() - t_total_start, 4),
            "python_exec_s": round(python_exec_s, 4),
            "consult_wait_s": round(consult_wait_s, 4),
            "consult_calls": consult_calls,
            "stdout": stdout,
            "stderr": stderr,
            "sandbox_error": False,
            "error_message": None,
            "security_posture": posture,
            "updated_files": extracted,
        }
    finally:
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
                proc.wait(timeout=3)
            except Exception:
                pass
        cleaned = sandbox.cleanup()
        if not cleaned:
            raise DockerSandboxUnavailableError(
                f"Failed to verify removal of ephemeral container {sandbox.container_name}"
            )
