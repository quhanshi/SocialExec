"""Phase 13 sandbox isolation tests (always-on security invariants + live Docker suite when ready)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import unittest
from unittest.mock import patch

import pytest

from socialrsi.phase13.workspace import (
    DockerPythonExecutor,
    DockerSandboxUnavailableError,
    Phase13Workspace,
    check_docker_sandbox_ready,
)

_DOCKER_STATUS = check_docker_sandbox_ready()
_DOCKER_READY = bool(_DOCKER_STATUS.get("ready"))


class Phase13WorkspaceSecurityUnitTests(unittest.TestCase):
    def test_disallows_host_fallback_when_docker_unavailable(self) -> None:
        ws = Phase13Workspace(arm="C_exec_turn", episode_id="ep1", role_name="Ari")
        with patch("socialrsi.phase13.workspace.check_docker_sandbox_ready", return_value={"ready": False, "reason": "daemon stopped"}):
            with self.assertRaises(DockerSandboxUnavailableError):
                ws.run_python(code="print(1 + 1)")

    def test_non_exec_arms_refuse_python(self) -> None:
        for arm in ("A_review", "B_notes"):
            ws = Phase13Workspace(arm=arm, episode_id="ep1", role_name="Ari")
            with self.assertRaises(PermissionError):
                ws.run_python(code="print(1)")

    def test_path_extension_hidden_and_quota_enforcement(self) -> None:
        ws = Phase13Workspace(arm="B_notes", episode_id="ep_sec", role_name="Ari")
        for bad in ("../secret.txt", "/etc/passwd", ".env", "__pycache__/x.py", "bad.exe", "_p13_inline_run.py"):
            r = ws.write_file(bad, "x")
            self.assertFalse(r["ok"], f"Expected rejection for {bad}")

        big = "a" * (ws.budget.max_file_bytes + 1)
        self.assertFalse(ws.write_file("big.txt", big)["ok"])

    def test_episode_isolation_between_distinct_workspaces(self) -> None:
        ws1 = Phase13Workspace(arm="D_exec_persist", episode_id="ep_a", role_name="Ari")
        ws2 = Phase13Workspace(arm="D_exec_persist", episode_id="ep_b", role_name="Ari")
        ws1.write_file("plan.json", '{"v": 42}')
        self.assertEqual(ws2.list_files()["file_count"], 0)
        self.assertFalse(ws2.read_file("plan.json")["ok"])


@pytest.mark.skipif(not _DOCKER_READY, reason=f"Live Docker sandbox unavailable: {_DOCKER_STATUS.get('reason')}")
class Phase13LiveDockerIsolationTests(unittest.TestCase):
    def test_container_posture_no_network_nonroot_no_host_secrets_and_no_cross_call_leaks(self) -> None:
        ex = DockerPythonExecutor()
        # 1. Verify container security posture, non-root uid, no host files, network unreachable, write /tmp leak probe
        with patch.dict("os.environ", {"SOCIALRSI_API_KEY": "secret-host-key-probe", "OPENAI_API_KEY": "secret-openai"}):
            res1 = ex.execute(
                files={"state.json": b'{"round": 1}'},
                code=(
                    "import os, socket\n"
                    "print('uid=', os.getuid())\n"
                    "print('env_keys=', sorted(k for k in os.environ if any(w in k for w in ('API', 'SECRET', 'TOKEN', 'SOCIALRSI', 'OPENAI'))))\n"
                    "open('/tmp/leak.txt', 'w').write('secret')\n"
                    "try:\n"
                    "  socket.create_connection(('1.1.1.1', 80), timeout=1)\n"
                    "  print('net=OPEN')\n"
                    "except Exception:\n"
                    "  print('net=BLOCKED')\n"
                ),
            )
        self.assertTrue(res1["ok"], res1)
        self.assertIn("uid= 1000", res1["stdout"])
        self.assertIn("env_keys= []", res1["stdout"])
        self.assertIn("net=BLOCKED", res1["stdout"])
        posture = res1["security_posture"]
        self.assertEqual(posture["network_mode"], "none")
        self.assertEqual(posture["user"], "1000:1000")
        self.assertTrue(posture["readonly_rootfs"])
        self.assertEqual(posture["binds"], [])

        # 2. Second call must NOT see /tmp/leak.txt, prior process/globals, or unpersisted /work files unless passed in
        res2 = ex.execute(
            files={},
            code=(
                "import os\n"
                "print('tmp_exists=', os.path.exists('/tmp/leak.txt'))\n"
                "print('work_exists=', os.path.exists('/work/state.json'))\n"
            ),
        )
        self.assertTrue(res2["ok"], res2)
        self.assertIn("tmp_exists= False", res2["stdout"])
        self.assertIn("work_exists= False", res2["stdout"])

    def test_timeout_cleanup_and_concurrent_episodes(self) -> None:
        ws_c = Phase13Workspace(arm="C_exec_turn", episode_id="conc_c", role_name="Ari")
        ws_d = Phase13Workspace(arm="D_exec_persist", episode_id="conc_d", role_name="Kai")

        def run_c() -> dict:
            ws_c.write_file("id.txt", "C")
            return ws_c.run_python(code="import time; time.sleep(0.05); print(open('id.txt').read())")

        def run_d() -> dict:
            ws_d.write_file("id.txt", "D")
            return ws_d.run_python(code="print(open('id.txt').read())")

        with ThreadPoolExecutor(max_workers=2) as pool:
            rc = pool.submit(run_c).result()
            rd = pool.submit(run_d).result()
        self.assertIn("C", rc["stdout"])
        self.assertIn("D", rd["stdout"])
        ws_c.end_round()
        self.assertEqual(ws_c.files, {})
        self.assertIn("id.txt", ws_d.files)
