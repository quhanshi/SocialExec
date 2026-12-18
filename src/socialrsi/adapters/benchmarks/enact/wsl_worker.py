"""Isolated WSL Python 3.9 JSON-RPC worker for live EnactToM Habitat execution.

Runs strictly inside the WSL ``enacttom-habitat`` conda environment (never invoked
without verified Habitat-Sim + HSSD + OVMM + episode assets). Reads JSON-line RPC
commands on stdin and emits one JSON response per line on stdout.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import traceback
from typing import Any


def _write(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


class _HabitatWorkerRuntime:
    def __init__(self, repo_root: str) -> None:
        self.repo_root = Path(repo_root)
        if str(self.repo_root) not in sys.path:
            sys.path.insert(0, str(self.repo_root))
        import habitat_sim  # noqa: F401
        import habitat_llm  # noqa: F401
        from enacttom.runner.world_adapter import HabitatWorldAdapter  # noqa: F401

        self.active_episode: dict[str, Any] | None = None

    def ping(self) -> dict[str, Any]:
        import habitat_sim

        return {"ok": True, "habitat_sim": getattr(habitat_sim, "__version__", "unknown")}

    def reset_task(self, params: dict[str, Any]) -> dict[str, Any]:
        # Real Habitat environment initialization using upstream EnactToM configs.
        from habitat_llm.conf import get_config  # pragma: no cover - requires live habitat_llm
        from habitat_llm.agent.env import EnvironmentInterface  # pragma: no cover

        task_row = params["task_row"]
        cfg = get_config(str(self.repo_root / "enacttom" / "conf" / "default.yaml"))
        env_if = EnvironmentInterface(cfg)
        self.active_episode = {"task_id": task_row.get("task_id"), "env": env_if, "step": 0}
        return {"ok": True, "task_id": task_row.get("task_id"), "step": 0}


def main() -> int:
    repo_root = os.environ.get("ENACTTOM_REPO_ROOT", "")
    try:
        runtime = _HabitatWorkerRuntime(repo_root)
    except Exception as exc:
        _write({"ok": False, "error": f"EnactToM WSL Habitat import failed: {exc}", "traceback": traceback.format_exc()})
        return 2

    _write({"ok": True, "ready": True})
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            cmd = req.get("cmd")
            params = req.get("params") or {}
            if cmd == "ping":
                _write(runtime.ping())
            elif cmd == "reset":
                _write(runtime.reset_task(params))
            elif cmd == "close":
                _write({"ok": True})
                return 0
            else:
                _write({"ok": False, "error": f"Unknown command: {cmd}"})
        except Exception as exc:
            _write({"ok": False, "error": str(exc), "traceback": traceback.format_exc()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
