"""Windows-to-WSL stdio bridge for real EnactToM Habitat execution (fails closed if assets missing)."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
from typing import Any

from socialrsi.adapters.benchmarks.enact.probe import (
    DEFAULT_CONDA_ENV,
    DEFAULT_WSL_DISTRO,
    UPSTREAM_CODE_DIR,
    probe_enact_environment,
    windows_to_wsl_path,
    _sanitized_win_env,
)


class EnactRuntimeMissingError(RuntimeError):
    """Raised whenever live EnactToM execution is requested without WSL Habitat/HSSD/OVMM assets."""

    def __init__(self, probe_report: dict[str, Any]) -> None:
        self.probe_report = probe_report
        missing = ", ".join(probe_report.get("missing_items") or ["unknown dependencies"])
        cmd = probe_report.get("recovery_command_wsl") or ""
        super().__init__(
            f"EnactToM Level 2/3 Habitat runtime unavailable; missing: {missing}. "
            f"Run WSL setup command to install real Habitat-Sim/HSSD/OVMM assets:\n{cmd}"
        )


WORKER_PATH = Path(__file__).resolve().parent / "wsl_worker.py"


class EnactWslSession:
    """Persistent WSL Python 3.9 worker bridge for EnactToM Habitat runs."""

    def __init__(
        self,
        *,
        distro: str = DEFAULT_WSL_DISTRO,
        conda_env: str = DEFAULT_CONDA_ENV,
    ) -> None:
        self.distro = distro
        self.conda_env = conda_env
        self._proc: subprocess.Popen[str] | None = None

    def start(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        report = probe_enact_environment(distro=self.distro, conda_env=self.conda_env)
        if not report.get("level2_ready"):
            raise EnactRuntimeMissingError(report)

        env_py = report["wsl"]["env_python"]
        worker_wsl = windows_to_wsl_path(WORKER_PATH)
        repo_wsl = windows_to_wsl_path(UPSTREAM_CODE_DIR)
        cmd = [
            "wsl",
            "-d",
            self.distro,
            "--",
            "env",
            f"ENACTTOM_REPO_ROOT={repo_wsl}",
            env_py,
            "-u",
            worker_wsl,
        ]
        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,  # errors are framed on the RPC channel
            text=True,
            encoding="utf-8",
            env=_sanitized_win_env(),
        )
        assert self._proc.stdout is not None
        ready_line = self._proc.stdout.readline().strip()
        if not ready_line:
            stderr = self._proc.stderr.read() if self._proc.stderr else ""
            raise RuntimeError(f"WSL EnactToM worker terminated during startup: {stderr}")
        ready = json.loads(ready_line)
        if not ready.get("ok"):
            raise RuntimeError(f"WSL EnactToM worker failed startup: {ready.get('error')}")

    def _call(self, cmd: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if self._proc is None or self._proc.poll() is not None:
            raise RuntimeError("Enact worker is not running")
        assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
        self._proc.stdin.write(json.dumps({"cmd": cmd, "params": params or {}}, ensure_ascii=False) + "\n")
        self._proc.stdin.flush()
        resp_line = self._proc.stdout.readline().strip()
        if not resp_line:
            raise RuntimeError("WSL EnactToM worker exited unexpectedly")
        resp = json.loads(resp_line)
        if not resp.get("ok"):
            raise RuntimeError(f"WSL EnactToM worker error in {cmd}: {resp.get('error')}")
        return resp

    def reset_task(self, *, task_row: dict[str, Any], seed: int, max_steps: int) -> dict[str, Any]:
        return self._call("reset", {"task_row": task_row, "seed": int(seed), "max_steps": max_steps})

    def step(self, *, seat: str, kind: str, response: str) -> dict[str, Any]:
        return self._call("step", {"seat": seat, "kind": kind, "response": response})

    def close(self) -> None:
        if self._proc is None:
            return
        try:
            if self._proc.poll() is None and self._proc.stdin is not None:
                self._proc.stdin.write(json.dumps({"cmd": "close"}) + "\n")
                self._proc.stdin.flush()
                self._proc.wait(timeout=3)
        except Exception:
            try:
                self._proc.kill()
                self._proc.wait()
            except Exception:
                pass
        finally:
            self._proc = None


__all__ = [
    "EnactRuntimeMissingError",
    "EnactWslSession",
]
