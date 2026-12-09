"""Unit & integration tests for Phase 3 Docker sandbox isolation and Stirrup protocol."""

from __future__ import annotations

import json
import os
import subprocess

import pytest

from socialrsi.phase3.ci_bridge import classify_ci_outcome, extract_joint_score
from socialrsi.phase3.docker_bash import IsolatedDockerSandbox, _validate_rel_path
from socialrsi.phase3.stirrup_agent import STIRRUP_PACKAGE_VERSION, _structured_text_messages


def test_stirrup_version_locked() -> None:
    assert STIRRUP_PACKAGE_VERSION == "0.2.2"


def test_outcome_classifier_distinguishes_suboptimal_from_gave_in() -> None:
    assert classify_ci_outcome({"pass": True, "outcome": "joint=48;accepted"}) == "pass"
    assert classify_ci_outcome({"pass": False, "outcome": "joint=41/42;gave_in;not_accepted"}) == "gave_in"
    assert classify_ci_outcome({"pass": False, "outcome": "joint=11/13;accepted"}) == "suboptimal_deal"
    assert classify_ci_outcome({"pass": False, "outcome": "no_agreement;asked"}) == "impasse_no_agreement"
    assert classify_ci_outcome({"pass": False, "outcome": "not_accepted_by_teammate"}) == "impasse_no_agreement"
    assert extract_joint_score({"outcome": "joint=38/39;gave_in"}) == (38.0, 39.0)


def test_path_validation_blocks_traversal_and_bad_extensions() -> None:
    assert _validate_rel_path("inherited/helper.py") == "inherited/helper.py"
    with pytest.raises(ValueError):
        _validate_rel_path("../secret.py")
    with pytest.raises(ValueError):
        _validate_rel_path("inherited/bin.exe")


def _docker_ready() -> bool:
    p = subprocess.run(["docker", "info"], capture_output=True, timeout=8)
    return p.returncode == 0


def test_isolated_docker_sandbox_security_and_cleanup(tmp_path) -> None:
    if not _docker_ready():
        pytest.skip("Docker daemon not available")

    canary_file = tmp_path / "host_canary.txt"
    canary_file.write_text("SECRET_CANARY_TOKEN", encoding="utf-8")
    os.environ["SOCIALRSI_HOST_CANARY"] = "SHOULD_NOT_LEAK_TO_CONTAINER"

    with IsolatedDockerSandbox(name_prefix="p3_unit") as sb1:
        posture = sb1.start_config or {}
        assert posture["network_mode"] == "none"
        assert posture["user"] == "1000:1000"
        assert posture["readonly_rootfs"] is True
        assert posture["binds"] == []
        assert "ALL" in (posture["cap_drop"] or [])

        # Write file in call 1, read in call 2
        r1 = sb1.exec_bash("echo 'hello_p3' > /work/persisted.txt && id -u")
        assert r1.exit_code == 0 and "1000" in r1.stdout
        r2 = sb1.exec_bash("cat /work/persisted.txt")
        assert r2.exit_code == 0 and "hello_p3" in r2.stdout

        # Host secrets, canary env, docker socket, and network are unreachable
        r_sec = sb1.exec_bash(
            f"printenv SOCIALRSI_HOST_CANARY; test -e /var/run/docker.sock && echo SOCK; "
            f"test -e {canary_file.as_posix()} && echo CANARY; echo DONE"
        )
        assert "SHOULD_NOT_LEAK" not in r_sec.stdout
        assert "SOCK" not in r_sec.stdout
        assert "CANARY" not in r_sec.stdout
        assert "DONE" in r_sec.stdout

        r_net = sb1.exec_bash("python3 -c \"import urllib.request; urllib.request.urlopen('https://example.com', timeout=2)\"")
        assert r_net.exit_code != 0

        # Timeout test
        r_to = sb1.exec_bash("sleep 20", timeout_s=1.5)
        assert r_to.timed_out is True
        assert sb1.is_running() is True

        # Extract whitelisted file test
        sb1.inject_files({"inherited/tool.py": b"print(42)\n"})
        ext = sb1.extract_whitelisted_files("inherited")
        assert ext.get("inherited/tool.py") == b"print(42)\n"

    # Fresh container must not have /work/persisted.txt
    with IsolatedDockerSandbox(name_prefix="p3_unit2") as sb2:
        r3 = sb2.exec_bash("test -e /work/persisted.txt && echo FOUND || echo GONE")
        assert "GONE" in r3.stdout
