"""Stdio JSON-RPC bridge to Google DeepMind HLE@54e7959. Docker is the default."""
from __future__ import annotations

import json
import subprocess
from typing import Any

from socialrsi.workspace import linux_sandbox

HLE_DOCKER_IMAGE = "socialexec-hle:54e7959"


def hle_image_id(image: str = HLE_DOCKER_IMAGE) -> str | None:
    if linux_sandbox.enabled():
        from . import linux_hle
        return linux_hle.identity()
    try:
        res = subprocess.run(
            ["docker", "image", "inspect", image, "--format", "{{.Id}}"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    except Exception:
        pass
    return None


class HLEDockerSession:
    """Keep the original session API for both backends. Only the launch command differs."""

    def __init__(self, image: str = HLE_DOCKER_IMAGE) -> None:
        self.image = image
        self._req_id = 0
        self._proc: subprocess.Popen[str] | None = None

    def start(self) -> None:
        if self._proc is not None:
            return
        if linux_sandbox.enabled():
            from . import linux_hle
            self._proc = linux_hle.launch()
            return
        img_id = hle_image_id(self.image)
        if img_id is None:
            raise RuntimeError(
                f"HLE Docker image {self.image!r} not found. Build it from resources/docker/hle_54e7959."
            )
        cmd = [
            "docker", "run", "-i", "--rm",
            "--network", "none",
            "--user", "1000:1000",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges:true",
            "--cpus", "1.0",
            "--memory", "512m",
            "--pids-limit", "32",
            "--read-only",
            "--tmpfs", "/tmp:rw,noexec,nosuid,size=16m",
            img_id,
        ]
        self._proc = subprocess.Popen(
            cmd,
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
            stderr = self._proc.stderr.read() if self._proc.stderr else ""
            raise RuntimeError(f"HLE worker exited unexpectedly: {stderr[:500]}")
        resp = json.loads(line)
        if not resp.get("ok"):
            raise RuntimeError(f"HLE worker error on {cmd}: {resp.get('error')}")
        return dict(resp["result"])

    def reset(self, config: dict[str, Any]) -> dict[str, Any]:
        return self.call("reset", config=config)

    def step(self, action: dict[str, Any] | int) -> dict[str, Any]:
        return self.call("step", action=action)

    def simple_agent_act(self, player: int) -> dict[str, Any]:
        res = self.call("simple_agent_act", player=player)
        return dict(res["action"])

    def get_state(self) -> dict[str, Any]:
        return self.call("get_state")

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
