"""Subprocess stdio JSON-RPC bridge to isolated tomsup==1.4.1 venv."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
from typing import Any

from socialrsi.experiments.resources import ROOT
from socialrsi.workspace import linux_sandbox

_VENV = ROOT / ".cache" / "rhs_tomsup_141"
TOMSUP_PYTHON = _VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
TOMSUP_WORKER = Path(__file__).with_name("tomsup_worker.py")


def tomsup_python() -> Path:
    """Resolve both the preflight and the actual worker to the same virtual environment."""
    selected = os.environ.get("SOCIALRSI_TOMSUP_PYTHON")
    if selected and linux_sandbox.enabled():
        path = Path(selected)
        if not path.is_absolute():
            raise ValueError("SOCIALRSI_TOMSUP_PYTHON needs an absolute interpreter path")
        return path  # Preserve the virtualenv path, even when bin/python is a symlink.
    return TOMSUP_PYTHON


def _worker_environment() -> dict[str, str]:
    # Each game already gets its own process. Per-core BLAS pools in every
    # opponent can exhaust host commit space even with ample physical RAM.
    env = os.environ
    if linux_sandbox.enabled():
        env = {"PATH": os.defpath, "LANG": "C.UTF-8",
               **{key: os.environ[key] for key in ("HOME", "MPLCONFIGDIR", "XDG_CACHE_HOME") if key in os.environ}}
    return {**env, "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"}


def linux_identity() -> str:
    """Bind a local batch to the actual upstream interpreter and numerical dependencies."""
    if not linux_sandbox.enabled():
        raise RuntimeError("Linux backend not selected")
    interpreter = tomsup_python()
    if not interpreter.is_file():
        raise RuntimeError(f"Missing tomsup interpreter at {interpreter}. Set SOCIALRSI_TOMSUP_PYTHON.")
    versions = subprocess.check_output(
        [str(interpreter), "-I", "-B", "-c",
         "import sys,importlib.metadata as m; print(sys.version.split()[0],"
         "*(m.version(n) for n in ['tomsup','numpy','scipy','pandas']))"],
        env=_worker_environment(), timeout=30, text=True,
    ).strip()
    if len(versions.split()) != 5 or versions.split()[1] != "1.4.1":
        raise RuntimeError("Expected tomsup==1.4.1")
    return "linux-tomsup:" + versions.replace(" ", "/")


def tomsup_env_ready() -> tuple[bool, str]:
    interpreter = tomsup_python()
    if not interpreter.is_file():
        return False, f"Missing isolated tomsup venv python at {interpreter}"
    try:
        res = subprocess.run(
            [str(interpreter), "-I", "-X", "utf8", "-c", "import tomsup; print(tomsup.__version__)"],
            env=_worker_environment(),
            capture_output=True,
            text=True,
            # A cold isolated NumPy/SciPy import may exceed 10 s alongside
            # live workers. This bounds preflight only, never a game round.
            timeout=60,
        )
        ver = res.stdout.strip()
        if res.returncode == 0 and ver == "1.4.1":
            return True, ver
        return False, f"Expected tomsup==1.4.1, got rc={res.returncode} out={ver!r} err={res.stderr[:200]}"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


class TomSupSession:
    """Isolated per-episode subprocess hosting upstream tomsup==1.4.1 opponents."""

    def __init__(self, python_path: Path | None = None) -> None:
        self.python_path = tomsup_python() if python_path is None else python_path
        self._proc: subprocess.Popen[str] | None = None
        self._req_id = 0

    def start(self) -> None:
        if self._proc is not None:
            return
        if not self.python_path.is_file():
            raise RuntimeError(f"Missing isolated tomsup venv python at {self.python_path}")
        self._proc = subprocess.Popen(
            [str(self.python_path), "-I", "-X", "utf8", "-u", str(TOMSUP_WORKER)],
            env=_worker_environment(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )

    def call(self, cmd: str, **payload: Any) -> dict[str, Any]:
        if self._proc is None:
            self.start()
        assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
        self._req_id += 1
        req = {"id": self._req_id, "cmd": cmd, **payload}
        self._proc.stdin.write(json.dumps(req) + "\n")
        self._proc.stdin.flush()
        line = self._proc.stdout.readline()
        if not line:
            err = self._proc.stderr.read() if self._proc.stderr else ""
            raise RuntimeError(f"tomsup worker exited unexpectedly: {err[:400]}")
        resp = json.loads(line)
        if not resp.get("ok"):
            raise RuntimeError(f"tomsup worker error on {cmd}: {resp.get('error')}")
        return dict(resp["result"])

    def reset(self, *, opponent_name: str, opp_agent_index: int, seed: int) -> dict[str, Any]:
        return self.call("reset", opponent_name=opponent_name, opp_agent_index=opp_agent_index, seed=seed)

    def step_round(self, eval_choice: int) -> dict[str, Any]:
        return self.call("step_round", eval_choice=eval_choice)

    def close(self) -> None:
        if self._proc is None:
            return
        try:
            if self._proc.stdin and not self._proc.stdin.closed:
                self._proc.stdin.write(json.dumps({"id": 0, "cmd": "quit"}) + "\n")
                self._proc.stdin.flush()
            self._proc.wait(timeout=5)
        except Exception:
            try:
                self._proc.kill()
                self._proc.wait(timeout=3)
            except Exception:
                pass
        finally:
            self._proc = None
